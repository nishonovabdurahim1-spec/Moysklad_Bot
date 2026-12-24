"""
handlers/guruh.py — Telegram guruhidagi buyurtmalar.

Guruhni bot emas, sizning shaxsiy profilingiz (yoki 2-3 ta profil) o'qiydi (user_reader.py). Bu modul:
  - o'qilgan xabarni AI bilan tekshiradi (group_orders.py),
  - buyurtma bo'lsa sizga BOT orqali xabar beradi,
  - GROUP_ORDER_MODE ga qarab: test — faqat xabar, confirm — «✅ Tasdiqlash» tugmasi,
    auto — hammasi aniq bo'lsa zakaz o'zi yaratiladi.
Guruhga hech qachon hech narsa yozilmaydi.

Bot bilan shaxsiy chatda (faqat admin):
  /guruhlar       — kuzatilayotgan guruhlar, rejim va profil ulanishi holati
  /guruh_tanlash  — profilingizdagi guruhlar ro'yxati, tugma bilan yoqish/o'chirish
  /guruh_lugat    — o'rgatilgan nomlar (guruhdagi nom -> MoySklad mahsuloti); /guruh_lugat_ochir nom
  /xulosa         — bugungi kun yakuni (har kuni GROUP_SUMMARY_AT da o'zi keladi)
  /oqish          — o'qish holati: profillar, guruhlarda oxirgi xabar, AI oxirgi natijasi va AI sinovi
"""
import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import group_learn
import group_orders as go
from ai import AIError
from database import order_group_add, order_group_remove, order_groups_all
from draft_store import delete_draft
from moysklad_api import MoySkladError
from .common import IsAdmin, confirm_kb, draft_message, esc, format_draft

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin(), F.chat.type == "private")
router.callback_query.filter(IsAdmin())

_seen: "OrderedDict[tuple[int, int], None]" = OrderedDict()
_SEEN_MAX = 2000
_last_ai_warning = {"t": 0.0}
_alerts: dict[str, float] = {}           # reader_alert: kalit -> oxirgi yuborilgan vaqt
# Oxirgi AI natijasi (holat uchun): "group" / "kirim" -> {"t", "ok", "error"}
ai_state: dict[str, dict] = {}


def note_ai(kind: str, ok: bool, error: str = "") -> None:
    ai_state[kind] = {"t": time.time(), "ok": ok, "error": error}
_group_titles: dict[int, str] = {}       # /guruh_tanlash ro'yxatidan: id -> nom

MODE_NAMES = {
    "test": "🧪 sinov (faqat xabar beradi, MoySklad'da hech narsa yaratilmaydi)",
    "confirm": "✋ tasdiqlash bilan (siz «✅ Tasdiqlash» bosganda zakaz yaratiladi)",
    "auto": "⚡ avtomatik (hammasi aniq topilsa zakaz o'zi yaratiladi)",
}
READER_STATE = {
    "off": "o'chiq (TG_API_ID / TG_API_HASH / TG_SESSION berilmagan)",
    "connecting": "ulanmoqda...",
    "ok": "✅ ulangan",
    "unauthorized": "❌ seans ishlamayapti (telegram_login.py ni qayta ishga tushiring)",
    "error": "⚠️ xato",
}


@dataclass
class GroupMsg:
    """Guruhdan o'qilgan bitta xabar (qayerdan o'qilganidan qat'i nazar)."""
    chat_id: int
    chat_title: str
    message_id: int
    sender_id: int | None
    sender_name: str
    text: str = ""
    chat_username: str | None = None


def _first_time(chat_id: int, message_id: int) -> bool:
    key = (chat_id, message_id)
    if key in _seen:
        return False
    _seen[key] = None
    while len(_seen) > _SEEN_MAX:
        _seen.popitem(last=False)
    return True


def message_link(gm: GroupMsg) -> str | None:
    if gm.chat_username:
        return f"https://t.me/{gm.chat_username}/{gm.message_id}"
    cid = str(gm.chat_id)
    if cid.startswith("-100"):
        return f"https://t.me/c/{cid[4:]}/{gm.message_id}"
    return None


def _owner_id() -> int | None:
    """Tasdiqlash tugmalari boradigan admin (tugmalar faqat adminlarda ishlaydi)."""
    for uid in sorted(config.GROUP_NOTIFY_IDS):
        if uid in config.ADMIN_IDS:
            return uid
    return next(iter(sorted(config.ADMIN_IDS)), None)


def _header(gm: GroupMsg, title: str) -> str:
    link = message_link(gm)
    open_line = f'\n<a href="{link}">Guruhdagi xabarni ochish</a>' if link else ""
    return f"{title}\n👥 {esc(gm.chat_title)} · ✍️ {esc(gm.sender_name)}{open_line}\n\n"


async def _notify(bot: Bot, text: str, kb=None, only: int | None = None):
    """Bot orqali sizga (va GROUP_NOTIFY_IDS dagilarga) yuboradi. Birinchi yuborilgan xabarni qaytaradi."""
    first = None
    for uid in ([only] if only else sorted(config.GROUP_NOTIFY_IDS)):
        try:
            sent = await bot.send_message(uid, text, reply_markup=kb, disable_web_page_preview=True)
            first = first or sent
        except Exception as e:
            logger.warning("Guruh buyurtmasi haqida %s ga xabar yuborib bo'lmadi: %s", uid, e)
    return first


def _alert_ids() -> list[int]:
    ids = set(config.GROUP_NOTIFY_IDS) | set(getattr(config, "KIRIM_NOTIFY_IDS", set()) or set())
    return sorted(i for i in ids if i in config.ADMIN_IDS) or sorted(config.ADMIN_IDS)


async def reader_alert(bot: Bot, text: str, key: str = "", gm=None, throttle: float = 1800) -> None:
    """O'quvchi (user_reader.py) muammolari haqida adminlarga BOT orqali xabar. Bir xil kalit throttle soniyada
    ko'pi bilan bir marta. Guruhga hech narsa yozilmaydi."""
    now = time.time()
    if key and throttle and now - _alerts.get(key, 0.0) < throttle:
        return
    if key:
        _alerts[key] = now
    if gm is not None:
        link = message_link(gm)
        if link:
            text += f'\n<a href="{link}">Xabarni ochish</a>'
    for uid in _alert_ids():
        try:
            await bot.send_message(uid, text, disable_web_page_preview=True)
        except Exception as e:
            logger.warning("O'quvchi ogohlantirishini %s ga yuborib bo'lmadi: %s", uid, e)


# ----------------------------------------------------------------------
# O'qilgan xabarni qayta ishlash (user_reader.py chaqiradi)
# ----------------------------------------------------------------------
async def process_text(bot: Bot, gm: GroupMsg) -> None:
    if not _first_time(gm.chat_id, gm.message_id):
        return
    if not config.GROUP_MERGE_SEC and not go.worth_checking(gm.text):
        return
    await _enqueue(bot, gm)


async def process_image(bot: Bot, gm: GroupMsg, image_b64: str, media_type: str) -> None:
    if not _first_time(gm.chat_id, gm.message_id):
        return
    await _enqueue(bot, gm, (image_b64, media_type))


# ----------------------------------------------------------------------
# Bir odamning ketma-ket xabarlari -> bitta zakaz
# ----------------------------------------------------------------------
_buffers: dict[tuple, dict] = {}          # (guruh, yozgan) -> {"gms", "images", "task"}
_records: "OrderedDict[tuple[int, int], dict]" = OrderedDict()   # (guruh, xabar) -> o'qilgan zakaz yozuvi
_REC_MAX = 60
_updates: "OrderedDict[str, dict]" = OrderedDict()               # «Zakazni yangilash» tugmalari


async def _enqueue(bot: Bot, gm: GroupMsg, image: tuple[str, str] | None = None) -> None:
    if config.GROUP_MERGE_SEC <= 0:
        await _process_batch(bot, [gm], [image] if image else [])
        return
    key = (gm.chat_id, gm.sender_id)
    buf = _buffers.setdefault(key, {"gms": [], "images": [], "task": None})
    buf["gms"].append(gm)
    if image:
        buf["images"].append((gm.message_id, *image))
    if buf["task"]:
        buf["task"].cancel()
    buf["task"] = asyncio.create_task(_flush_later(bot, key))


async def _flush_later(bot: Bot, key: tuple) -> None:
    try:
        await asyncio.sleep(config.GROUP_MERGE_SEC)
    except asyncio.CancelledError:
        return
    await flush(bot, key)


async def flush(bot: Bot, key: tuple) -> None:
    buf = _buffers.pop(key, None)
    if not buf:
        return
    try:
        await _process_batch(bot, buf["gms"], [(b, m) for _, b, m in buf["images"]])
    except Exception:
        logger.exception("Guruh xabarlarini qayta ishlashda xato")


def _combined(gms: list[GroupMsg]) -> str:
    return "\n".join(g.text for g in gms if (g.text or "").strip())


async def _detect(gms: list[GroupMsg], images: list[tuple[str, str]]) -> dict:
    text, who = _combined(gms), gms[0].sender_name
    if images:
        return await go.detect_images(images, text, who)
    return await go.detect_text(text, who)


async def _process_batch(bot: Bot, gms: list[GroupMsg], images: list[tuple[str, str]],
                         title: str | None = None) -> None:
    text = _combined(gms)
    if not images and not go.worth_checking(text):
        return
    try:
        parsed = await _detect(gms, images)
    except AIError as e:
        logger.warning("Guruh xabari: AI xatosi: %s", e)
        note_ai("group", False, str(e))
        await _ai_failed(bot, gms[0], e)
        return
    note_ai("group", True)
    stat("checked")
    rec = {"gms": gms, "images": images, "texts": {g.message_id: g.text for g in gms}, "t": time.time(),
           "draft_id": None, "order": None}
    if parsed.get("is_order"):
        for g in gms:
            _records[(g.chat_id, g.message_id)] = rec
        while len(_records) > _REC_MAX:
            _records.popitem(last=False)
    await handle_parsed(bot, gms[0], parsed, text or "[rasm]", gms=gms, rec=rec, title=title)


async def _ai_failed(bot: Bot, gm: GroupMsg, err: Exception) -> None:
    """AI ishlamasa sizga ko'pi bilan 30 daqiqada bir marta aytiladi (har xabarga emas)."""
    now = time.time()
    if now - _last_ai_warning["t"] < 1800:
        return
    _last_ai_warning["t"] = now
    await _notify(bot, _header(gm, "⚠️ <b>Guruh xabarini tekshirib bo'lmadi</b>") + f"AI xatosi: {esc(err)}")


def stat(kind: str, n: int = 1) -> None:
    """Kunlik xulosa uchun hisoblagich (5-imkoniyat, daily_summary)."""
    try:
        import daily_summary
        daily_summary.bump(kind, n)
    except Exception:
        logger.debug("Hisoblagichga yozib bo'lmadi", exc_info=True)


async def handle_parsed(bot: Bot, gm: GroupMsg, parsed: dict, original: str, gms: list[GroupMsg] | None = None,
                        rec: dict | None = None, title: str | None = None) -> None:
    """AI natijasi bo'yicha: buyurtma bo'lmasa — jim; bo'lsa — rejimga qarab xabar / tasdiqlash / zakaz."""
    if not parsed.get("is_order"):
        return
    stat("orders")
    gms = gms or [gm]
    source = f"{gm.chat_title}, {gm.sender_name}"
    draft_id, draft = await go.build_draft(parsed, sender_id=gm.sender_id, sender_name=gm.sender_name,
                                           source=source, original=original)
    draft["group_chat_id"], draft["group_message_id"] = gm.chat_id, gm.message_id
    if rec is not None:
        rec["draft_id"] = draft_id
    if draft.get("unresolved"):
        stat("unresolved", len(draft["unresolved"]))
        stat("unresolved_names:" + "|".join(u["query"] for u in draft["unresolved"]))
    problems = go.auto_problems(draft)
    mode = config.GROUP_ORDER_MODE
    many = f" ({len(gms)} ta xabar)" if len(gms) > 1 else ""

    if mode == "test":
        warn = ("\n\n⚠️ " + "; ".join(esc(p) for p in problems)) if problems \
            else "\n\n✅ Hammasi aniq topildi — «auto» rejimda zakaz o'zi yaratilardi."
        head = title or "🧪 <b>Guruhda buyurtma aniqlandi</b> (sinov rejimi, MoySklad'da yaratilmadi)"
        await _notify(bot, _header(gm, head + many) + format_draft(draft) + _learned_line(draft)
                      + _unresolved_lines(draft) + warn)
        await offer_teach(bot, draft)
        delete_draft(draft_id)
        return

    if mode == "auto" and not problems:
        try:
            result = await go.create_order(draft)
        except MoySkladError as e:
            problems = [f"MoySklad zakazni qabul qilmadi: {e}"]
        else:
            delete_draft(draft_id)
            stat("created")
            if rec is not None:
                rec["order"] = {"id": result.get("id"), "name": result.get("name")}
            await _notify(bot, _header(gm, f"✅ <b>Zakaz yaratildi: №{esc(result.get('name', '?'))}</b>{many}")
                          + format_draft(draft))
            return

    await ask_owner(bot, gm, draft_id, draft, problems if mode == "auto" else [], title=title, many=many)


# ----------------------------------------------------------------------
# Tahrirlangan xabar
# ----------------------------------------------------------------------
async def process_edit(bot: Bot, gm: GroupMsg) -> None:
    """Guruhdagi xabar tahrirlandi (user_reader.py). Zakaz hali yaratilmagan bo'lsa — yangilangan qoralama;
    yaratilgan bo'lsa — yangi tarkib va «🔄 Zakazni yangilash» tugmasi (MoySklad faqat siz bossangiz o'zgaradi)."""
    key = (gm.chat_id, gm.sender_id)
    buf = _buffers.get(key)
    if buf:
        for i, g in enumerate(buf["gms"]):
            if g.message_id == gm.message_id:
                buf["gms"][i] = gm
                return
    rec = _records.get((gm.chat_id, gm.message_id))
    if rec is None:
        await _process_batch(bot, [gm], [])               # avval buyurtma emas edi — endi bo'lishi mumkin
        return
    if rec["texts"].get(gm.message_id, "") == (gm.text or ""):
        return
    if time.time() - rec["t"] > config.GROUP_EDIT_HOURS * 3600:
        return
    rec["texts"][gm.message_id] = gm.text
    rec["gms"] = [gm if g.message_id == gm.message_id else g for g in rec["gms"]]
    if not rec.get("order"):
        if rec.get("draft_id"):
            delete_draft(rec["draft_id"])
        for g in rec["gms"]:
            _records.pop((g.chat_id, g.message_id), None)
        await _process_batch(bot, rec["gms"], rec["images"], title="✏️ <b>Xabar tahrirlandi — yangilangan buyurtma</b>")
        return
    try:
        parsed = await _detect(rec["gms"], rec["images"])
    except AIError as e:
        await _ai_failed(bot, gm, e)
        return
    order = rec["order"]
    head = _header(gm, f"✏️ <b>Zakaz №{esc(order.get('name') or '?')} uchun xabar tahrirlandi</b>")
    if not parsed.get("is_order"):
        await _notify(bot, head + "Yangi matnda buyurtma topilmadi. Zakaz o'zgartirilmadi.", only=_owner_id())
        return
    first = rec["gms"][0]
    draft_id, draft = await go.build_draft(parsed, sender_id=first.sender_id, sender_name=first.sender_name,
                                           source=f"{first.chat_title}, {first.sender_name}", original=_combined(rec["gms"]))
    import uuid
    tok = uuid.uuid4().hex[:8]
    _updates[tok] = {"draft_id": draft_id, "order": order, "rec": rec}
    while len(_updates) > 50:
        _updates.popitem(last=False)
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Zakazni yangilash", callback_data=f"gu:{tok}")
    kb.button(text="Qoldirish", callback_data=f"gx:{tok}")
    kb.adjust(2)
    note = "\n\nMoySklad'dagi zakaz siz «🔄 Zakazni yangilash» bosgandagina o'zgaradi."
    if draft.get("unresolved"):
        note = "\n\n⚠️ Topilmagan mahsulotlar yangilashga qo'shilmaydi." + note
    await _notify(bot, head + "Yangi tarkib:\n\n" + format_draft(draft) + _unresolved_lines(draft) + note,
                  kb=kb.as_markup(), only=_owner_id())


@router.callback_query(F.data.startswith("gu:") | F.data.startswith("gx:"))
async def cb_update_order(callback: CallbackQuery):
    from draft_store import get_draft
    from moysklad_api import replace_positions
    act, tok = callback.data.split(":", 1)
    u = _updates.pop(tok, None)
    if not u:
        await callback.answer("Eskirgan.", show_alert=True)
        return
    draft = get_draft(u["draft_id"])
    if act == "gx" or not draft:
        if draft:
            delete_draft(u["draft_id"])
        await callback.answer("Zakaz o'zgartirilmadi")
        await callback.message.edit_reply_markup(reply_markup=None)
        return
    items = [{"product_id": it["product_id"], "quantity": it["quantity"], "price": it.get("price")} for it in draft["items"]]
    if not items:
        await callback.answer("Yangi tarkibda mahsulot yo'q.", show_alert=True)
        return
    try:
        await replace_positions("customerorder", u["order"]["id"], items)
    except MoySkladError as e:
        await callback.answer()
        await callback.message.answer(f"❌ Zakazni yangilab bo'lmadi: {esc(e)}")
        return
    delete_draft(u["draft_id"])
    await callback.answer("Yangilandi ✅")
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(f"✅ Zakaz №{esc(u['order'].get('name') or '?')} yangilandi ({len(items)} ta qator).")


def _learned_line(draft: dict) -> str:
    n = draft.get("learned") or 0
    return f"\n🧠 {n} ta mahsulot o'rgatilgan nomlardan topildi" if n else ""


# Sinov rejimida ham o'rgatish: topilmagan nom uchun variant tugmasi bosilsa — faqat lug'atga yoziladi
_teach: "OrderedDict[str, dict]" = OrderedDict()


async def offer_teach(bot: Bot, draft: dict) -> None:
    import uuid
    owner = _owner_id()
    if owner is None:
        return
    for u in draft.get("unresolved") or []:
        if not u.get("options"):
            continue
        tok = uuid.uuid4().hex[:8]
        _teach[tok] = {"query": u["query"], "options": u["options"][:5]}
        while len(_teach) > 200:
            _teach.popitem(last=False)
        kb = InlineKeyboardBuilder()
        for i, o in enumerate(u["options"][:5]):
            kb.button(text=o["name"][:60], callback_data=f"gl:{tok}:{i}")
        kb.button(text="✖️ Hech biri", callback_data=f"gl:{tok}:x")
        kb.adjust(1)
        await _notify(bot, f"🧠 Guruhda «<b>{esc(u['query'])}</b>» deb yozildi. Qaysi mahsulot? Bir marta tanlasangiz, "
                           "keyingi safar o'zi topadi.", kb=kb.as_markup(), only=owner)


@router.callback_query(F.data.startswith("gl:"))
async def cb_teach(callback: CallbackQuery):
    _, tok, idx = callback.data.split(":")
    t = _teach.pop(tok, None)
    if not t:
        await callback.answer("Eskirgan.", show_alert=True)
        return
    if idx == "x":
        await callback.answer("O'tkazib yuborildi")
        await callback.message.edit_text(f"«{esc(t['query'])}» — o'rgatilmadi.")
        return
    try:
        o = t["options"][int(idx)]
    except (IndexError, ValueError):
        await callback.answer("Variant topilmadi.", show_alert=True)
        return
    group_learn.learn(t["query"], o["product_id"], o["name"])
    await callback.answer("Eslab qolindi 🧠")
    await callback.message.edit_text(f"🧠 «{esc(t['query'])}» → <b>{esc(o['name'])}</b> eslab qolindi.")


@router.message(Command("guruh_lugat"))
async def cmd_aliases(message: Message):
    rows = group_learn.aliases()
    if not rows:
        await message.answer("🧠 Hali o'rgatilgan nom yo'q. Guruh zakazida topilmagan mahsulotni tugma bilan tanlasangiz, "
                             "bot shu yerga yozib qo'yadi.")
        return
    lines = [f"🧠 <b>O'rgatilgan nomlar</b> ({len(rows)} ta):"]
    lines += [f"• {esc(r['query'])} → {esc(r['name'])}" for r in rows[:80]]
    if len(rows) > 80:
        lines.append(f"... yana {len(rows) - 80} ta")
    lines.append("\nO'chirish: /guruh_lugat_ochir guruhdagi nom")
    await message.answer("\n".join(lines))


@router.message(Command("guruh_lugat_ochir"))
async def cmd_alias_delete(message: Message, command: CommandObject | None = None):
    q = (command.args if command else "") or ""
    if not q.strip():
        await message.answer("Masalan: /guruh_lugat_ochir plombir shok")
        return
    ok = group_learn.forget(q)
    await message.answer("🗑 O'chirildi." if ok else "Bunday nom lug'atda yo'q (/guruh_lugat).")


def _unresolved_lines(draft: dict) -> str:
    if not draft["unresolved"]:
        return ""
    lines = ["", "", "❓ <b>Aniq topilmadi:</b>"]
    for u in draft["unresolved"]:
        opts = ", ".join(o["name"] for o in u["options"][:3]) or "bazada yo'q"
        lines.append(f"  • {esc(u['query'])} — {u['quantity']} {esc(u['unit'])} (variantlar: {esc(opts)})")
    return "\n".join(lines)


async def ask_owner(bot: Bot, gm: GroupMsg, draft_id: str, draft: dict, problems: list[str],
                    title: str | None = None, many: str = "") -> None:
    """Qoralamani adminga tasdiqlash uchun yuboradi (mavjud zakaz tugmalari ishlatiladi)."""
    from . import zakaz
    owner = _owner_id()
    why = ("\n⚠️ Avtomatik yaratilmadi: " + "; ".join(esc(p) for p in problems)) if problems else ""
    head = _header(gm, (title or "🛒 <b>Guruhda yangi buyurtma</b>") + many) + why + _learned_line(draft)
    for uid in sorted(config.GROUP_NOTIFY_IDS - {owner}):          # qolganlarga — faqat ma'lumot (tugmasiz)
        await _notify(bot, head + "\n\n" + format_draft(draft) + _unresolved_lines(draft), only=uid)
    if owner is None:
        return
    if draft["unresolved"]:
        intro = await _notify(bot, head + "\n\nAvval aniq topilmagan mahsulotlarni tanlang 👇", only=owner)
        if intro:
            await zakaz._ask_next_unresolved(intro, draft_id)
        return
    if not draft["items"]:
        await _notify(bot, head + "\n\n⚠️ Mahsulotlar bazadan topilmadi.", only=owner)
        return
    await _notify(bot, head + "\n\n" + draft_message(draft), kb=confirm_kb(draft), only=owner)


async def after_confirm(bot: Bot, draft: dict, result: dict | None = None) -> None:
    """Admin «✅ Tasdiqlash» bosib guruh zakazini yaratgach (zakaz.py chaqiradi). Guruhga hech narsa yozilmaydi."""
    go.remember_sender(draft)
    stat("created")
    rec = _records.get((draft.get("group_chat_id"), draft.get("group_message_id")))
    if rec is not None and result:
        rec["order"] = {"id": result.get("id"), "name": result.get("name")}


# ----------------------------------------------------------------------
# Guruhlarni tanlash (bot bilan shaxsiy chatda)
# ----------------------------------------------------------------------
@router.message(Command("guruhlar"))
async def cmd_list(message: Message):
    import user_reader
    rows = order_groups_all()
    lines = ["<b>Guruh buyurtmalari</b>", f"Rejim: {MODE_NAMES[config.GROUP_ORDER_MODE]}"]
    sts = user_reader.statuses()
    if not sts:
        lines.append(f"Shaxsiy profil: {READER_STATE['off']}")
    for st in sts:
        who = f" ({esc(st['name'])})" if st.get("name") else ""
        lines.append(f"{st['n']}-profil{who}: {READER_STATE.get(st['state'], st['state'])}"
                     + (f" — {esc(st['error'])}" if st.get("error") else ""))
    lines.append("Batafsil holat va AI sinovi: /oqish")
    lines.append("")
    for g in rows:
        lines.append(f"• {esc(g['title'] or '—')} (<code>{g['chat_id']}</code>)")
    for cid in sorted(config.GROUP_ORDER_CHATS - {g["chat_id"] for g in rows}):
        lines.append(f"• <code>{cid}</code> (.env)")
    if not rows and not config.GROUP_ORDER_CHATS:
        lines.append("Hali birorta guruh tanlanmagan. /guruh_tanlash")
    await message.answer("\n".join(lines))


def _groups_kb(groups: list[dict]):
    chosen = go.watched_chats()
    kb = InlineKeyboardBuilder()
    for g in groups[:40]:
        mark = "✅" if g["id"] in chosen else "➕"
        kb.button(text=f"{mark} {g['title'][:50]}", callback_data=f"gsel:{g['id']}")
    kb.adjust(1)
    return kb.as_markup()


@router.message(Command("guruh_tanlash"))
async def cmd_choose(message: Message, command: CommandObject | None = None):
    import user_reader
    query = ((command.args if command else None) or "").strip().casefold()
    try:
        groups = await user_reader.list_groups()
    except Exception as e:
        await message.answer(f"⚠️ Profilingizdagi guruhlarni o'qib bo'lmadi: {esc(e)}\n"
                             "Avval TG_API_ID, TG_API_HASH va TG_SESSION ni sozlang (qo'llanmaga qarang).")
        return
    if not groups:
        await message.answer("Profilingizda guruh topilmadi.")
        return
    _group_titles.update({g["id"]: g["title"] for g in groups})
    if query:
        groups = [g for g in groups if query in (g["title"] or "").casefold()]
        if not groups:
            await message.answer("Bu nomli guruh topilmadi. Nomning boshqa qismini yozib ko'ring.")
            return
    text = ("Qaysi guruhdagi buyurtmalar o'qilsin? Bosib yoqing yoki o'chiring "
            "(✅ — o'qilmoqda):")
    if len(groups) > 40:
        text += (f"\n\nJami {len(groups)} ta guruh, faqat birinchi 40 tasi ko'rsatildi. "
                 "Kerakligini nomi bilan qidiring: /guruh_tanlash nomi")
    await message.answer(text, reply_markup=_groups_kb(groups))


@router.callback_query(F.data.startswith("gsel:"))
async def cb_toggle(callback: CallbackQuery):
    try:
        chat_id = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer()
        return
    if chat_id in config.GROUP_ORDER_CHATS:
        await callback.answer("Bu guruh .env dagi GROUP_ORDER_CHATS da yozilgan.", show_alert=True)
        return
    if chat_id in go.watched_chats():
        order_group_remove(chat_id)
        await callback.answer("O'chirildi")
    else:
        order_group_add(chat_id, _group_titles.get(chat_id, ""), callback.from_user.id)
        await callback.answer("Yoqildi ✅")
    shown = []
    markup = getattr(callback.message, "reply_markup", None)
    for row in (markup.inline_keyboard if markup else []):
        for b in row:
            if (b.callback_data or "").startswith("gsel:"):
                try:
                    shown.append(int(b.callback_data.split(":", 1)[1]))
                except ValueError:
                    pass
    ids = shown or list(_group_titles)
    groups = [{"id": k, "title": _group_titles.get(k, str(k))} for k in ids]
    try:
        await callback.message.edit_reply_markup(reply_markup=_groups_kb(groups))
    except Exception:
        pass


# ----------------------------------------------------------------------
# /oqish — o'qish holati (nega zakaz / nakladnoy kelmayapti?)
# ----------------------------------------------------------------------
def _ago(t: float | None) -> str:
    if not t:
        return "hali yo'q"
    sec = int(time.time() - t)
    if sec < 90:
        return f"{sec} soniya oldin"
    if sec < 5400:
        return f"{sec // 60} daqiqa oldin"
    if sec < 172800:
        return f"{sec // 3600} soat oldin"
    return f"{sec // 86400} kun oldin"


@router.message(Command("oqish"))
async def cmd_status(message: Message):
    import ai
    import kirim
    import user_reader
    lines = ["<b>📡 Guruhlarni o'qish holati</b>", ""]
    sts = user_reader.statuses()
    if not sts:
        lines.append(f"👤 Shaxsiy profil: {READER_STATE['off']}")
    for st in sts:
        who = f" ({esc(st['name'])})" if st.get("name") else ""
        lines.append(f"👤 {st['n']}-profil{who}: {READER_STATE.get(st['state'], st['state'])}"
                     + (f" — {esc(st['error'])}" if st.get("error") else ""))
        if st["state"] == "ok":
            lines.append(f"    oxirgi tekshiruv: {_ago(st.get('last_check'))}, oxirgi yangilanish: {_ago(st.get('last_event'))}")
    titles = {g["chat_id"]: g.get("title") for g in order_groups_all()}
    try:
        import database
        titles.update({g["chat_id"]: g.get("title") for g in database.kirim_groups_all()})
    except Exception:
        pass
    zak, kir = go.watched_chats(), kirim.watched_chats()
    lines.append("")
    for name, chats in (("🛒 Zakaz guruhlari", zak), ("📥 Snabjeniya", kir)):
        lines.append(f"{name}:" if chats else f"{name}: tanlanmagan")
        for cid in sorted(chats):
            lines.append(f"  • {esc(titles.get(cid) or cid)} — oxirgi xabar {_ago(user_reader._chat_seen_at.get(cid))}")
    lines.append("")
    for kind, name in (("group", "Zakaz AI"), ("kirim", "Snabjeniya AI")):
        st = ai_state.get(kind)
        if not st:
            lines.append(f"🧠 {name}: hali ishlamagan (bot ishga tushgandan beri)")
        elif st["ok"]:
            lines.append(f"🧠 {name}: ✅ oxirgi marta {_ago(st['t'])} ishladi")
        else:
            lines.append(f"🧠 {name}: ❌ {_ago(st['t'])}: {esc(st['error'])}")
    vb = ai.voice_backend()
    lines.append("🎤 Ovozli xabarlar: " + ({"whisper": "✅ Whisper (VOICE_API_KEY)", "gemini": "✅ Gemini",
                                           "openai": "✅ OpenAI Whisper"}.get(vb) if vb else
                                          "❌ kalit yo'q (GEMINI_API_KEY yoki VOICE_API_KEY kerak)"))
    lines.append(f"⚙️ Rejim: {MODE_NAMES[config.GROUP_ORDER_MODE]}")
    try:
        lines.append(f"🧪 AI sinovi: ✅ {esc(await ai.ping())}")
    except ai.AIError as e:
        lines.append(f"🧪 AI sinovi: ❌ {esc(ai.label())}: {esc(e)}")
    except Exception as e:
        lines.append(f"🧪 AI sinovi: ❌ {esc(e)}")
    await message.answer("\n".join(lines), disable_web_page_preview=True)


@router.message(Command("xulosa"))
async def cmd_summary(message: Message):
    import daily_summary
    text = daily_summary.format_report(daily_summary.collect())
    await message.answer(text or "Kuzatilayotgan guruh yo'q (/guruh_tanlash, /kirim_guruh).", disable_web_page_preview=True)
