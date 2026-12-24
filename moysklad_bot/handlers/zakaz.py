"""
handlers/zakaz.py — AVTOMATIK BUYURTMA OQIMI (botning yuragi).

Bu modul:
  1. Matn / rasm / forward ko'rinishidagi buyurtmani qabul qiladi
  2. AI (Claude / Gemini / OpenAI-mos, ai.py) orqali tahlil qiladi
  3. Kontragent va mahsulotlarni MoySklad bilan moslashtiradi
  4. Aniqlanmaganlarini foydalanuvchidan tasdiqlatadi
  5. Qoralamani ko'rsatadi -> tasdiqlangach MoySklad'da hujjat yaratadi
"""
import base64
import logging
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from ai import AIError
from database import log, save_document
from draft_store import (
    add_resolved_item, apply_defaults, create_draft, delete_draft, get_draft,
    resolve_counterparty, resolve_items,
)
from moysklad_api import (
    MoySkladError, create_counterparty, create_document, entity_id, payment_attribute,
)
from order_parser import parse_image_order, parse_text_order
from .common import (
    IsAdmin, choice_kb, confirm_kb, draft_message, esc, safe_edit,
)
from . import feedup_chat, viloyat_chat

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin(), F.chat.type == "private")   # guruhlardagi xabarlar bu yerga tushmaydi (ular — handlers/guruh.py)
router.callback_query.filter(IsAdmin())


# ----------------------------------------------------------------------
# 1) BUYURTMANI QABUL QILISH (matn / rasm / forward)
# ----------------------------------------------------------------------
_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}   # barcha AI provayderlari qabul qiladi
_MAX_DOC_BYTES = 4_500_000                                               # Claude: bitta rasm 5 MB gacha


_SEEN_GROUPS: dict[str, float] = {}


def _quiet(message: Message) -> bool:
    """«O'qilmoqda» xabari albomda faqat birinchi rasm uchun, Feed Up rasmlari yig'ilayotganda esa umuman yozilmaydi."""
    if feedup_chat.is_collecting(message.from_user.id):
        return True
    g = getattr(message, "media_group_id", None)
    if not g:
        return False
    now = time.time()
    for k in [k for k, t in _SEEN_GROUPS.items() if now - t > 600]:
        del _SEEN_GROUPS[k]
    seen = g in _SEEN_GROUPS
    _SEEN_GROUPS[g] = now
    return seen


async def _order_from_image(message: Message, bot: Bot, file_id: str, media_type: str) -> None:
    """Rasmni yuklab oladi, AI bilan o'qiydi (rasm izohi ham hisobga olinadi) va qoralama yasaydi."""
    if not _quiet(message):
        await message.answer("🔎 Rasmdagi buyurtma o'qilmoqda...")
    try:
        file = await bot.get_file(file_id)
        buf = await bot.download_file(file.file_path)
        image_b64 = base64.b64encode(buf.read()).decode()
        if await feedup_chat.try_handle(message, image_b64, media_type):    # Feed Up «Заказ» xati skrinshoti — otgruzka
            return
        if await viloyat_chat.try_handle(message, image_b64, media_type):   # viloyat yuk xati — lug'at bo'yicha, alohida oqim
            return
        parsed = await parse_image_order(image_b64, media_type=media_type, caption=message.caption or "")
    except AIError as e:  # kalit, limit, model — foydalanuvchiga tushunarli xabar
        logger.warning("Rasm tahlili: AI xatosi: %s", e)
        await message.answer(f"⚠️ Rasmni tahlil qilib bo'lmadi: {esc(e)}")
        return
    except Exception as e:  # tarmoq, Telegram yoki tahlil xatosi
        logger.exception("Rasm tahlilida xato")
        await message.answer(f"⚠️ Rasmni tahlil qilib bo'lmadi: {esc(e)}")
        return
    await _process_parsed(message, parsed)


@router.message(F.photo)
async def on_photo_order(message: Message, bot: Bot):
    """Rasm yoki skrinshot ko'rinishidagi buyurtma (forward bo'lsa ham shu yerga tushadi)."""
    await _order_from_image(message, bot, message.photo[-1].file_id, "image/jpeg")  # eng katta o'lchamdagi rasm


@router.message(F.document.mime_type.startswith("image/"))
async def on_image_document(message: Message, bot: Bot):
    """Rasm «fayl» sifatida yuborilsa (siqilmagan, Telegram'da «Файл» tugmasi bilan) ham o'qiladi."""
    doc = message.document
    if doc.mime_type not in _IMAGE_TYPES:
        await message.answer("⚠️ Bu rasm formati qo'llanmaydi. JPG yoki PNG yuboring.")
        return
    if (doc.file_size or 0) > _MAX_DOC_BYTES:
        await message.answer("⚠️ Rasm juda katta. Uni oddiy rasm sifatida (siqilgan holda) yuboring.")
        return
    await _order_from_image(message, bot, doc.file_id, doc.mime_type)


@router.message(F.text & ~F.text.startswith("/"))
async def on_text_order(message: Message):
    """Matnli buyurtma (forward qilingan matn ham shu yerga tushadi)."""
    await message.answer("🔎 Buyurtma tahlil qilinmoqda...")
    try:
        parsed = await parse_text_order(message.text)
    except Exception as e:
        logger.exception("Matn tahlilida xato")
        await message.answer(f"⚠️ Buyurtmani tahlil qilib bo'lmadi: {esc(e)}")
        return
    await _process_parsed(message, parsed)


# ----------------------------------------------------------------------
# 2) TAHLIL NATIJASINI QAYTA ISHLASH
# ----------------------------------------------------------------------
async def _process_parsed(message: Message, parsed: dict):
    """Parser natijasidan qoralama yasaydi va keyingi qadamga o'tadi."""
    log(message.from_user.id, "parsed_order", parsed)

    direction = parsed.get("direction")
    if direction not in ("supply", "demand"):
        direction = "demand"

    draft_id, draft = create_draft(direction)
    draft["comment"] = parsed.get("comment") or ""
    await apply_defaults(draft, message.from_user.id)
    await resolve_counterparty(draft, (parsed.get("counterparty") or "").strip())
    await resolve_items(draft, parsed.get("items") or [])

    # avval aniqlanmagan mahsulotlar bo'lsa — ularni hal qilamiz
    if draft["unresolved"]:
        await _ask_next_unresolved(message, draft_id)
        return
    await _show_draft(message, draft_id)


# ----------------------------------------------------------------------
# 3) ANIQLANMAGAN MAHSULOTLARNI TASDIQLATISH
# ----------------------------------------------------------------------
async def _ask_next_unresolved(message: Message, draft_id: str):
    """Navbatdagi aniqlanmagan mahsulot uchun variantlarni so'raydi."""
    draft = get_draft(draft_id)
    if not draft or not draft["unresolved"]:
        await _show_draft(message, draft_id)
        return

    item = draft["unresolved"][0]
    query = esc(item["query"])
    if not item["options"]:
        kb = choice_kb([
            ("⏭ O'tkazib yuborish", f"skip:{draft_id}"),
            ("❌ Bekor qilish", f"cancel:{draft_id}"),
        ])
        await message.answer(
            f"❓ <b>«{query}»</b> mahsuloti bazadan topilmadi.\nUni o'tkazib yuborasizmi?",
            reply_markup=kb,
        )
        return

    opts = []
    for idx, opt in enumerate(item["options"]):
        price = opt.get("price", 0)
        label = opt["name"] + (f" — {price:,.0f} so'm" if price else "")
        opts.append((label, f"pick:{draft_id}:{idx}"))
    opts.append(("⏭ O'tkazib yuborish", f"skip:{draft_id}"))
    await message.answer(
        f"❓ <b>«{query}»</b> ({item['quantity']} {esc(item['unit'])}) uchun "
        f"qaysi mahsulot to'g'ri keladi?",
        reply_markup=choice_kb(opts),
    )


async def _delete_quietly(message: Message) -> None:
    """Xabarni o'chiradi; eski/o'chirilgan xabar xatosini e'tiborsiz qoldiradi."""
    try:
        await message.delete()
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("pick:"))
async def cb_pick(callback: CallbackQuery):
    """Foydalanuvchi variantlardan birini tanladi."""
    _, draft_id, idx = callback.data.split(":")
    draft = get_draft(draft_id)
    if not draft or not draft["unresolved"]:
        await callback.answer("Qoralama topilmadi.", show_alert=True)
        return
    try:
        option = draft["unresolved"][0]["options"][int(idx)]
    except (IndexError, ValueError):
        await callback.answer("Variant topilmadi.", show_alert=True)
        return
    item = draft["unresolved"].pop(0)
    add_resolved_item(draft, option, item["quantity"], item["unit"])
    learned = ""
    if draft.get("group_source"):                       # guruh zakazi: keyingi safar o'zi topadi
        try:
            import group_learn
            group_learn.learn(item["query"], option["product_id"], option["name"])
            learned = " · eslab qolindi 🧠"
        except Exception:
            logger.exception("Guruh lug'atiga yozib bo'lmadi")
    await callback.answer("Qo'shildi ✅" + learned)
    await _delete_quietly(callback.message)
    await _ask_next_unresolved(callback.message, draft_id)


@router.callback_query(F.data.startswith("skip:"))
async def cb_skip(callback: CallbackQuery):
    """Mahsulotni o'tkazib yuborish."""
    draft_id = callback.data.split(":", 1)[1]
    draft = get_draft(draft_id)
    if draft and draft["unresolved"]:
        draft["unresolved"].pop(0)
    await callback.answer("O'tkazib yuborildi")
    await _delete_quietly(callback.message)
    await _ask_next_unresolved(callback.message, draft_id)


# ----------------------------------------------------------------------
# 4) QORALAMANI KO'RSATISH
# ----------------------------------------------------------------------
async def _show_draft(message: Message, draft_id: str):
    draft = get_draft(draft_id)
    if not draft:
        await message.answer("Qoralama topilmadi yoki muddati o'tdi.")
        return
    if not draft["items"]:
        await message.answer("⚠️ Hech qanday mahsulot aniqlanmadi. Buyurtmani qayta yuboring.")
        delete_draft(draft_id)
        return
    await message.answer(draft_message(draft), reply_markup=confirm_kb(draft))


@router.callback_query(F.data.startswith("mkcp:"))
async def cb_make_counterparty(callback: CallbackQuery):
    """Bazada topilmagan kontragentni MoySklad'da yaratadi."""
    draft = get_draft(callback.data.split(":", 1)[1])
    if not draft or not draft.get("counterparty_name"):
        await callback.answer("Qoralama topilmadi.", show_alert=True)
        return
    if draft.get("counterparty_id"):
        await callback.answer("Kontragent allaqachon bor.")
        return
    try:
        cp = await create_counterparty(draft["counterparty_name"])
    except MoySkladError as e:
        await callback.answer(f"Yaratilmadi: {e}", show_alert=True)
        return
    draft["counterparty_id"] = entity_id(cp)
    draft["counterparty_name"] = cp.get("name", draft["counterparty_name"])
    await callback.answer("Kontragent yaratildi ✅")
    await safe_edit(callback.message, draft_message(draft), confirm_kb(draft))


# ----------------------------------------------------------------------
# 5) TASDIQLASH / BEKOR QILISH
# ----------------------------------------------------------------------
def _confirm_problem(draft: dict) -> str | None:
    """Hujjat yaratishdan oldin yetishmayotgan narsani (bo'lsa) qaytaradi."""
    if not draft.get("organization_id") or not draft.get("store_id"):
        return "Avval tashkilot va omborni tanlang 👇"
    if draft["direction"] in ("supply", "demand", "customerorder") and not draft.get("counterparty_id"):
        return "Avval kontragentni tanlang/yarating 👇"
    if draft.get("payment_attr") and draft.get("payment_required") and not draft.get("payment_meta"):
        return "Avval «Тип оплаты» ni tanlang 👇"
    return None


def _record_history(callback: CallbackQuery, draft: dict, ms_id: str, ms_name: str) -> None:
    """Yaratilgan hujjatni tarixga yozadi. Hujjat MoySklad'da allaqachon yaratilgan,
    shuning uchun tarixga yozishdagi xato foydalanuvchiga ko'rinmasligi kerak."""
    user = callback.from_user
    try:
        save_document(
            user.id, draft["direction"], ms_id, ms_name,
            user_name=getattr(user, "full_name", None) or str(user.id), source="chat",
            counterparty=draft.get("counterparty_name") or "",
            total=sum((it.get("price") or 0) * it["quantity"] for it in draft["items"]),
            org_name=draft.get("organization_name") or "", store_name=draft.get("store_name") or "",
        )
        log(user.id, "doc_created", {"type": draft["direction"], "name": ms_name})
    except Exception:
        logger.exception("Tarixga yozib bo'lmadi (hujjat MoySklad'da yaratilgan: %s)", ms_name)


@router.callback_query(F.data.startswith("confirm:"))
async def cb_confirm(callback: CallbackQuery):
    """Hujjatni MoySklad'da yaratadi (ikki marta bosishdan himoyalangan)."""
    draft_id = callback.data.split(":", 1)[1]
    draft = get_draft(draft_id)
    if not draft:
        await callback.answer("Qoralama topilmadi.", show_alert=True)
        return
    if draft["busy"]:
        await callback.answer("⏳ Hujjat yaratilmoqda, kuting...")
        return
    problem = _confirm_problem(draft)
    if problem:
        await callback.answer(problem, show_alert=True)
        return

    draft["busy"] = True  # await dan OLDIN — ikkinchi bosish o'tib ketmasin
    await callback.answer("⏳ Yaratilmoqda...")
    items = [
        {"product_id": it["product_id"], "quantity": it["quantity"], "price": it.get("price")}
        for it in draft["items"]
    ]
    attributes = None
    if draft.get("payment_attr") and draft.get("payment_meta"):
        attributes = [payment_attribute(draft["payment_attr"], draft["payment_meta"])]
    try:
        if draft.get("group_chat_id"):          # Telegram guruhidan kelgan zakaz: holat, tarix va kontragent eslab qolish shu yerda
            import group_orders
            result = await group_orders.create_order(draft)
        else:
            result = await create_document(
                doc_type=draft["direction"],
                organization_id=draft["organization_id"],
                store_id=draft["store_id"],
                items=items,
                agent_id=draft.get("counterparty_id"),
                description=draft.get("comment", ""),
                attributes=attributes,
            )
    except MoySkladError as e:
        draft["busy"] = False
        await callback.message.answer(f"❌ Hujjat yaratilmadi:\n{esc(e)}")
        return
    except Exception as e:
        draft["busy"] = False
        logger.exception("Hujjat yaratishda kutilmagan xato")
        await callback.message.answer(f"❌ Kutilmagan xato: {esc(e)}")
        return

    ms_id = result.get("id", "")
    ms_name = result.get("name", "?")
    if draft.get("group_chat_id"):
        from . import guruh
        try:
            await guruh.after_confirm(callback.bot, draft, result)
        except Exception:
            logger.exception("Guruh zakazidan keyingi amalda xato (zakaz yaratilgan: %s)", ms_name)
    else:
        _record_history(callback, draft, ms_id, ms_name)
    delete_draft(draft_id)

    pay_line = f"💳 {esc(draft['payment_name'])}\n" if draft.get("payment_name") else ""
    await safe_edit(
        callback.message,
        f"✅ <b>Hujjat yaratildi!</b>\n\nRaqami: <b>{esc(ms_name)}</b>\n"
        f"Turi: {draft['direction']}\n"
        f"🏢 {esc(draft.get('organization_name'))}\n🏬 {esc(draft.get('store_name'))}\n"
        f"{pay_line}\nMoySklad'da ko'rishingiz mumkin.",
    )


@router.callback_query(F.data.startswith("cancel:"))
async def cb_cancel(callback: CallbackQuery):
    delete_draft(callback.data.split(":", 1)[1])
    await safe_edit(callback.message, "❌ Bekor qilindi.")
    await callback.answer()


@router.callback_query(F.data.startswith("edit:"))
async def cb_edit(callback: CallbackQuery):
    """Tahrirlash — hozircha oddiy: qayta yuborishni so'raydi."""
    await callback.answer()
    await callback.message.answer(
        "✏️ Tahrirlash uchun buyurtmani aniqroq qilib qayta yuboring.\n"
        "Masalan miqdor yoki nomni to'g'rilab yozing."
    )
