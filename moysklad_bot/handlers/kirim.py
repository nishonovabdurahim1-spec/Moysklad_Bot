"""
handlers/kirim.py — Snabjeniya guruhidagi postavshik nakladnoylari -> «Оприходование» (tasdiq bilan).

Guruhni shaxsiy profilingiz o'qiydi (user_reader.py), bot guruhga hech narsa yozmaydi. Rasm kelganda:
  - AI nakladnoyni o'qiydi (kirim.py), tovarlar MoySklad'ga moslanadi;
  - sizga kartochka keladi: tayyor qatorlar, tushunilmaganlari tugma bilan so'raladi (bir marta o'rgatilsa eslab qolinadi);
  - «💬 Izoh» — nakladnoyni qanday tushunish kerakligini yozasiz, AI shu izoh bilan qayta o'qiydi;
    xohlasangiz izoh doimiy qoida bo'lib saqlanadi va keyingi hamma nakladnoyda ishlatiladi;
  - «✅ Tasdiqlash» bosilgandagina MoySklad'da Оприходование yaratiladi (omborga qo'shiladi).

Buyruqlar (faqat admin, botning shaxsiy chatida):
  /kirim            — holat va qisqa yo'riqnoma
  /kirim_guruh      — nakladnoylar tashlanadigan guruhni tanlash
  /kirim_izoh matn  — doimiy izoh (qoida) qo'shish;  /kirim_izohlar — ro'yxat va o'chirish
  /kirim_tarix      — nazorat: oxirgi nakladnoylar va holati
  /kirim_lugat      — o'rgatilgan nomlar;  /kirim_unut nom — bittasini unutish
"""
import base64
import logging
import time
import uuid
from collections import OrderedDict

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, Message

import config
import database
import kirim
import kirim_check
import moysklad_api as api
from .common import IsAdmin, choice_kb, esc

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin(), F.chat.type == "private")
router.callback_query.filter(IsAdmin())

_SESS: dict[str, dict] = {}
_AWAIT: dict[int, dict] = {}
_seen: "OrderedDict[tuple[int, int], None]" = OrderedDict()
_TTL = 3 * 24 * 3600
_AWAIT_TTL = 30 * 60
_PER_CHOICES = (1, 2, 3, 5, 6, 10, 12, 20, 24)
_last_ai_warning = {"t": 0.0}
_group_titles: dict[int, str] = {}


def _purge() -> None:
    now = time.time()
    for k in [k for k, s in _SESS.items() if now - s["created"] > _TTL]:
        del _SESS[k]
    for u in [u for u, a in _AWAIT.items() if now - a["t"] > _AWAIT_TTL]:
        del _AWAIT[u]


def _first_time(chat_id: int, message_id: int) -> bool:
    key = (chat_id, message_id)
    if key in _seen:
        return False
    _seen[key] = None
    while len(_seen) > 2000:
        _seen.popitem(last=False)
    return True


def _notify_ids() -> list[int]:
    return sorted(i for i in config.KIRIM_NOTIFY_IDS if i in config.ADMIN_IDS) or sorted(config.ADMIN_IDS)


# ----------------------------------------------------------------------
# Kirish: user_reader.py guruhdagi rasmni shu yerga beradi
# ----------------------------------------------------------------------
async def process_image(bot: Bot, gm, image_b64: str, media_type: str) -> str | None:
    """Kartochka yuborilsa seans ID sini, aks holda None qaytaradi."""
    from . import guruh as guruh_h
    from .guruh import message_link
    if not _first_time(gm.chat_id, gm.message_id):
        return None
    link = message_link(gm)
    try:
        inv = await kirim.read(image_b64, media_type, gm.text)
    except kirim.InvoiceError as e:
        logger.warning("Nakladnoy o'qilmadi: %s", e)
        guruh_h.note_ai("kirim", False, str(e))
        if time.time() - _last_ai_warning["t"] > 1800:
            _last_ai_warning["t"] = time.time()
            for uid in _notify_ids():
                await _safe_send(bot, uid, f"⚠️ <b>Snabjeniya: rasmni o'qib bo'lmadi</b>\n👥 {esc(gm.chat_title)} · "
                                           f"✍️ {esc(gm.sender_name)}\n{esc(e)}" + (f'\n<a href="{link}">Xabarni ochish</a>' if link else ""))
        return
    guruh_h.note_ai("kirim", True)
    if not inv["is_invoice"]:
        logger.info("Snabjeniya: rasm nakladnoy emas (%s, %s)", gm.chat_title, gm.message_id)
        return
    _purge()
    owner = _notify_ids()[0] if _notify_ids() else 0
    org, store = await kirim.place(owner)
    sid = uuid.uuid4().hex[:8]
    s = {"sid": sid, "created": time.time(), "chat_title": gm.chat_title, "sender": gm.sender_name, "link": link,
         "chat_id": gm.chat_id, "message_id": gm.message_id, "image": image_b64, "media_type": media_type,
         "caption": gm.text, "comment": "", "inv": inv, "picks": {}, "skipped": set(), "org": org, "store": store,
         "done": None, "busy": False, "msgs": [], "pending": None, "note_offer": False}
    s["matched"] = await kirim.match(inv["rows"])
    try:
        s["dups"] = kirim_check.duplicates(inv, image_b64, sid)
        kirim_check.remember_image(image_b64, sid)
    except Exception:
        logger.exception("Dublikat tekshiruvi ishlamadi")
        s["dups"] = []
    _SESS[sid] = s
    database.kirim_log_save(sid, chat_id=gm.chat_id, message_id=gm.message_id, link=link, sender=gm.sender_name,
                            supplier=inv["supplier"], number=inv["number"], inv_date=inv["date"],
                            total=inv["sum"], status="kutilmoqda")
    text, kb = _view(s)
    photo = base64.b64decode(image_b64)
    for uid in _notify_ids():
        try:
            await bot.send_photo(uid, BufferedInputFile(photo, "nakladnoy.jpg"))
        except Exception as e:
            logger.warning("Nakladnoy rasmini %s ga yuborib bo'lmadi: %s", uid, e)
        sent = await _safe_send(bot, uid, text, kb)
        if sent:
            s["msgs"].append((uid, sent.message_id))
    return sid


async def _safe_send(bot: Bot, uid: int, text: str, kb=None):
    try:
        return await bot.send_message(uid, text, reply_markup=kb, disable_web_page_preview=True)
    except Exception as e:
        logger.warning("Snabjeniya xabarini %s ga yuborib bo'lmadi: %s", uid, e)
        return None


# ----------------------------------------------------------------------
# Kartochka
# ----------------------------------------------------------------------
def _ready(s: dict) -> list[dict]:
    return kirim.positions(s["inv"]["rows"], s["matched"], s["skipped"])


def _problems(s: dict) -> list[int]:
    return [i for i, m in enumerate(s["matched"]) if i not in s["skipped"] and m["status"] != "ok"]


def _view(s: dict) -> tuple[str, object]:
    sid, inv = s["sid"], s["inv"]
    head = ["📥 <b>Snabjeniya: yangi nakladnoy → Оприходование</b>",
            f"👥 {esc(s['chat_title'])} · ✍️ {esc(s['sender'])}"
            + (f' · <a href="{s["link"]}">xabar</a>' if s.get("link") else "")]
    sub = []
    if inv["supplier"]:
        sub.append(f"🏭 {esc(inv['supplier'])}")
    if inv["number"]:
        sub.append(f"№ {esc(inv['number'])}")
    if inv["date"]:
        sub.append(f"📅 {esc(inv['date'])}")
    if sub:
        head.append(" · ".join(sub))
    head.append(f"🏢 {esc((s['org'] or {}).get('name', '⚠️ tashkilot tanlanmagan'))} · "
                f"📦 {esc((s['store'] or {}).get('name', '⚠️ ombor tanlanmagan'))}")
    if s["comment"]:
        head.append(f"💬 Izoh: <i>{esc(s['comment'])}</i>")
    if s.get("dups"):
        head.append("🔁 <b>Diqqat, takror bo'lishi mumkin:</b>\n" + "\n".join(f"• {esc(d)}" for d in s["dups"]))

    body = []
    for i, (r, m) in enumerate(zip(inv["rows"], s["matched"], strict=False)):
        qty = f"{kirim.fmt(r['qty'])} {esc(r['unit'])}".strip()
        line = f"{qty} × {kirim.fmt(r['price'])} = {kirim.fmt(r['total'])}"
        if i in s["skipped"]:
            body.append(f"⏭ <s>{esc(r['name'])}</s>")
        elif m["status"] == "ok":
            per = f" (×{kirim.fmt(m['per'])})" if float(m["per"] or 1) != 1 else ""
            body.append(f"✅ {esc(m['product']['name'])}{per} — {line}")
        else:
            body.append(f"❓ {esc(r['name'])} — {line}")
    ready = _ready(s)
    total = sum(it["quantity"] * it["price"] for it in ready)
    parts = ["\n".join(head), "\n".join(body) or "Qator topilmadi.",
             f"💰 Tayyor: <b>{len(ready)}</b> qator, <b>{kirim.fmt(total)}</b> so'm"
             + (f" (nakladnoyda jami {kirim.fmt(inv['grand_total'])})" if inv.get("grand_total") else "")]
    if inv["warnings"]:
        parts.append("⚠️ <b>Tekshiring:</b>\n" + "\n".join(f"• {esc(w)}" for w in inv["warnings"][:5]))
    try:
        changes = kirim_check.price_changes(ready, inv.get("supplier", ""))
    except Exception:
        logger.exception("Narx tekshiruvi ishlamadi")
        changes = []
    if changes:
        parts.append("💲 <b>Narx o'zgargan:</b>\n" + "\n".join(f"• {esc(c)}" for c in changes[:8]))

    if s["done"]:
        parts.append(s["done"])
        return "\n\n".join(parts), None

    opts: list[tuple[str, str]] = []
    pend = s.get("pending")
    probs = _problems(s)
    if pend is not None:
        r = inv["rows"][pend["i"]]
        parts.append(f"📦 «{esc(r['name'])}» → <b>{esc(pend['product']['name'])}</b>\n"
                     f"Nakladnoydagi 1 {esc(r['unit'] or 'birlik')} MoySklad'da nechta? (odatda 1)")
        opts += [(f"{n}", f"kn:{sid}:{n}") for n in _PER_CHOICES]
        opts.append(("↩️ Orqaga", f"kb:{sid}"))
        return "\n\n".join(parts), _grid(opts, 5)
    if probs:
        i = probs[0]
        r, m = inv["rows"][i], s["matched"][i]
        more = f" (yana {len(probs) - 1} ta)" if len(probs) > 1 else ""
        if m["candidates"]:
            parts.append(f"❓ <b>«{esc(r['name'])}»</b> — MoySklad'dagi qaysi tovar?{more}")
            opts += [(f"{c['name']} ({c['score'] * 100:.0f}%)", f"kp:{sid}:{i}:{k}") for k, c in enumerate(m["candidates"][:5])]
        else:
            parts.append(f"❓ <b>«{esc(r['name'])}»</b> — MoySklad'da o'xshashi topilmadi.{more}")
        opts.append(("🔎 Boshqa tovar (nomini yozaman)", f"kt:{sid}:{i}"))
        opts.append(("⏭ Bu qatorni tashlab ketish", f"ks:{sid}:{i}"))
    elif ready:
        opts.append((f"✅ Tasdiqlash — omborga qo'shish ({len(ready)} qator)", f"ky:{sid}"))
    if s.get("note_offer") and s["comment"]:
        opts.append(("📌 Izohni doimiy qoida qilib saqlash", f"kk:{sid}"))
    opts.append(("💬 Izoh yozish / tushuntirish", f"kc:{sid}"))
    opts.append(("📦 Omborni almashtirish", f"kw:{sid}"))
    opts.append(("❌ Bekor qilish", f"kx:{sid}"))
    return "\n\n".join(parts), choice_kb(opts)


def _grid(opts: list[tuple[str, str]], width: int):
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    kb = InlineKeyboardBuilder()
    for t, d in opts:
        kb.button(text=t, callback_data=d)
    nums = len(opts) - 1
    kb.adjust(*([width] * (nums // width) + ([nums % width] if nums % width else []) + [1]))
    return kb.as_markup()


async def _refresh(bot: Bot, s: dict) -> None:
    """Barcha adminlardagi kartochkani yangilaydi."""
    text, kb = _view(s)
    for uid, mid in s["msgs"]:
        try:
            await bot.edit_message_text(text, chat_id=uid, message_id=mid, reply_markup=kb, disable_web_page_preview=True)
        except Exception as e:
            if "not modified" not in str(e):
                logger.info("Kartochkani yangilab bo'lmadi (%s): %s", uid, e)


def _get(callback: CallbackQuery, sid: str) -> dict | None:
    return _SESS.get(sid)


async def _expired(callback: CallbackQuery) -> None:
    await callback.answer("Bu nakladnoy muddati o'tgan yoki bot qayta ishga tushgan. Rasmni botga «kirim» izohi bilan "
                          "qayta yuboring.", show_alert=True)


# ----------------------------------------------------------------------
# Tugmalar
# ----------------------------------------------------------------------
@router.callback_query(F.data.startswith("kp:"))
async def cb_pick(callback: CallbackQuery):
    _, sid, i, k = callback.data.split(":")
    s = _get(callback, sid)
    try:
        prod = s["matched"][int(i)]["candidates"][int(k)]
    except (TypeError, KeyError, IndexError, ValueError):
        await _expired(callback)
        return
    s["pending"] = {"i": int(i), "product": {"id": prod["id"], "name": prod["name"]}}
    await callback.answer()
    await _refresh(callback.bot, s)


@router.callback_query(F.data.startswith("kn:"))
async def cb_per(callback: CallbackQuery):
    _, sid, n = callback.data.split(":")
    s = _get(callback, sid)
    if not s or not s.get("pending"):
        await _expired(callback)
        return
    await _set_pick(s, float(n))
    await callback.answer("Eslab qoldim ✅")
    await _refresh(callback.bot, s)


async def _set_pick(s: dict, per: float) -> None:
    pend = s.pop("pending")
    s["pending"] = None
    i, prod = pend["i"], pend["product"]
    kirim.learn(s["inv"]["rows"][i]["name"], prod, per)
    s["picks"][i] = {"product": prod, "per": per}
    s["matched"] = await kirim.match(s["inv"]["rows"], s["picks"])


@router.callback_query(F.data.startswith("kb:"))
async def cb_back(callback: CallbackQuery):
    s = _get(callback, callback.data.split(":")[1])
    if not s:
        await _expired(callback)
        return
    s["pending"] = None
    await callback.answer()
    await _refresh(callback.bot, s)


@router.callback_query(F.data.startswith("ks:"))
async def cb_skip(callback: CallbackQuery):
    _, sid, i = callback.data.split(":")
    s = _get(callback, sid)
    if not s or not i.isdigit():
        await _expired(callback)
        return
    s["skipped"].add(int(i))
    await callback.answer("Tashlab ketildi")
    await _refresh(callback.bot, s)


@router.callback_query(F.data.startswith("kt:"))
async def cb_type(callback: CallbackQuery):
    _, sid, i = callback.data.split(":")
    s = _get(callback, sid)
    if not s or not i.isdigit():
        await _expired(callback)
        return
    _AWAIT[callback.from_user.id] = {"sid": sid, "stage": "product", "i": int(i), "t": time.time()}
    await callback.answer()
    await callback.message.answer(f"✍️ «{esc(s['inv']['rows'][int(i)]['name'])}» uchun MoySklad'dagi tovar nomini yozing "
                                  "(to'liq bo'lmasa ham bo'ladi).")


@router.callback_query(F.data.startswith("kq:"))
async def cb_found(callback: CallbackQuery):
    _, sid, k = callback.data.split(":")
    s = _get(callback, sid)
    aw = _AWAIT.get(callback.from_user.id)
    if not s or not aw or aw.get("sid") != sid or aw.get("stage") != "choose" or not k.isdigit() or int(k) >= len(aw["options"]):
        await _expired(callback)
        return
    prod = aw["options"][int(k)]
    _AWAIT.pop(callback.from_user.id, None)
    s["pending"] = {"i": aw["i"], "product": {"id": prod["id"], "name": prod["name"]}}
    await callback.answer("Tanlandi")
    await callback.message.delete()
    await _refresh(callback.bot, s)


@router.callback_query(F.data.startswith("kc:"))
async def cb_comment(callback: CallbackQuery):
    sid = callback.data.split(":")[1]
    if not _get(callback, sid):
        await _expired(callback)
        return
    _AWAIT[callback.from_user.id] = {"sid": sid, "stage": "comment", "t": time.time()}
    await callback.answer()
    await callback.message.answer(
        "💬 Nakladnoyni qanday tushunish kerakligini yozing. Masalan:\n"
        "• «2-qatorning soni 25, 20 emas»\n"
        "• «Ice Lab'dagi Лёд пищевой 3кг — bizda Лёд 3 кг»\n"
        "• «narxlar QQS bilan, oxirgi qator yetkazib berish — tovar emas»\n"
        "Men nakladnoyni shu izoh bilan qayta o'qiyman.")


@router.callback_query(F.data.startswith("kk:"))
async def cb_keep_note(callback: CallbackQuery):
    s = _get(callback, callback.data.split(":")[1])
    if not s or not s["comment"]:
        await _expired(callback)
        return
    database.kirim_note_add(s["comment"], callback.from_user.id)
    s["note_offer"] = False
    await callback.answer("📌 Saqlandi: endi hamma nakladnoyda hisobga olinadi", show_alert=True)
    await _refresh(callback.bot, s)


@router.callback_query(F.data.startswith("kw:"))
async def cb_store(callback: CallbackQuery):
    import draft_store
    parts = callback.data.split(":")
    s = _get(callback, parts[1])
    if not s:
        await _expired(callback)
        return
    stores = await draft_store.get_catalog("store")
    if len(parts) == 3 and parts[2].isdigit() and int(parts[2]) < len(stores):
        s["store"] = stores[int(parts[2])]
        await callback.answer("Ombor tanlandi")
        await callback.message.delete()
        await _refresh(callback.bot, s)
        return
    await callback.answer()
    await callback.message.answer("📦 Qaysi omborga kirim qilinsin?",
                                  reply_markup=choice_kb([(st["name"], f"kw:{s['sid']}:{k}") for k, st in enumerate(stores[:30])]))


@router.callback_query(F.data.startswith("kx:"))
async def cb_cancel(callback: CallbackQuery):
    s = _get(callback, callback.data.split(":")[1])
    if not s:
        await _expired(callback)
        return
    if s["done"]:
        await callback.answer("Allaqachon yakunlangan.")
        return
    s["done"] = f"❌ Bekor qilindi ({esc(callback.from_user.full_name)}). MoySklad'ga hech narsa yozilmadi."
    database.kirim_log_save(s["sid"], status="bekor", user_name=callback.from_user.full_name, comment=s["comment"])
    await callback.answer("Bekor qilindi")
    await _refresh(callback.bot, s)


@router.callback_query(F.data.startswith("ky:"))
async def cb_confirm(callback: CallbackQuery):
    s = _get(callback, callback.data.split(":")[1])
    if not s:
        await _expired(callback)
        return
    if s["done"] or s["busy"]:
        await callback.answer("Allaqachon bajarilgan yoki bajarilmoqda.")
        return
    if _problems(s):
        await callback.answer("Avval tushunilmagan qatorlarni hal qiling.", show_alert=True)
        return
    if not s["org"] or not s["store"]:
        await callback.answer("Tashkilot yoki ombor tanlanmagan. /setup da tanlang yoki «📦 Omborni almashtirish».", show_alert=True)
        return
    s["busy"] = True
    await callback.answer("⏳ Yaratilmoqda…")
    items = _ready(s)
    try:
        doc = await kirim.create_enter(s["org"]["id"], s["store"]["id"], items,
                                       kirim.description(s["inv"], s.get("link"), s["sender"], s["comment"]))
    except api.MoySkladError as e:
        s["busy"] = False
        await callback.message.answer(f"❌ MoySklad Оприходование'ni qabul qilmadi: {esc(e)}")
        return
    total = sum(it["quantity"] * it["price"] for it in items)
    name = doc.get("name", "?")
    s["done"] = (f"✅ <b>Оприходование № {esc(name)}</b> yaratildi — {len(items)} qator, {kirim.fmt(total)} so'm.\n"
                 f"Tasdiqladi: {esc(callback.from_user.full_name)}")
    database.kirim_log_save(s["sid"], status="tasdiqlandi", enter_name=name, total=total,
                            user_name=callback.from_user.full_name, comment=s["comment"])
    try:
        kirim_check.remember_prices(items, s["inv"].get("supplier", ""))
    except Exception:
        logger.exception("Narxlarni eslab qolib bo'lmadi")
    database.save_document(callback.from_user.id, "enter", doc.get("id", ""), name)
    await _refresh(callback.bot, s)


# ----------------------------------------------------------------------
# Yozilgan javoblar (tovar nomi / izoh)
# ----------------------------------------------------------------------
class _Awaiting(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        aw = _AWAIT.get(message.from_user.id) if message.from_user else None
        return bool(aw and time.time() - aw["t"] <= _AWAIT_TTL)


@router.message(F.text & ~F.text.startswith("/"), _Awaiting())
async def on_answer(message: Message):
    aw = _AWAIT[message.from_user.id]
    text = message.text.strip()
    if aw["stage"] == "note":
        _AWAIT.pop(message.from_user.id, None)
        database.kirim_note_add(text, message.from_user.id)
        await message.answer("📌 Izoh saqlandi. Endi har bir nakladnoyni o'qishda hisobga olinadi. Ro'yxat: /kirim_izohlar")
        return
    s = _SESS.get(aw["sid"])
    if not s:
        _AWAIT.pop(message.from_user.id, None)
        await message.answer("Bu nakladnoy muddati o'tgan.")
        return
    if aw["stage"] in ("product", "choose"):
        cands = await kirim.candidates(text, text)
        if not cands:
            await message.answer("🔎 Topilmadi. Boshqacha yozib ko'ring (masalan, bitta so'zi).")
            return
        _AWAIT[message.from_user.id] = {**aw, "stage": "choose", "options": cands, "t": time.time()}
        await message.answer("Qaysi biri?", reply_markup=choice_kb([(c["name"], f"kq:{s['sid']}:{k}") for k, c in enumerate(cands)]))
        return
    if aw["stage"] == "comment":
        _AWAIT.pop(message.from_user.id, None)
        s["comment"] = (s["comment"] + "; " if s["comment"] else "") + text
        note = await message.answer("⏳ Izoh bilan qayta o'qiyapman…")
        try:
            inv = await kirim.read(s["image"], s["media_type"], s["caption"], s["comment"])
        except kirim.InvoiceError as e:
            await note.edit_text(f"❌ Qayta o'qib bo'lmadi: {esc(e)}")
            return
        if inv["rows"]:
            s["inv"], s["picks"], s["skipped"], s["pending"] = inv, {}, set(), None
            s["matched"] = await kirim.match(inv["rows"])
        s["note_offer"] = True
        database.kirim_log_save(s["sid"], supplier=inv["supplier"], number=inv["number"], inv_date=inv["date"],
                                total=inv["sum"], comment=s["comment"])
        await note.edit_text("✅ Izoh hisobga olindi, kartochka yangilandi.")
        await _refresh(message.bot, s)


@router.message(F.photo, F.caption.lower().startswith("kirim"))
async def on_manual_photo(message: Message):
    """Nakladnoy rasmini botga «kirim» izohi bilan yuborish — guruhdagidek kartochka keladi."""
    from .guruh import GroupMsg
    buf = await message.bot.download(message.photo[-1])
    gm = GroupMsg(chat_id=message.chat.id, chat_title="Bot chati", message_id=message.message_id,
                  sender_id=message.from_user.id, sender_name=message.from_user.full_name,
                  text=(message.caption or "")[5:].strip())
    await message.answer("⏳ Nakladnoyni o'qiyapman…")
    if not await process_image(message.bot, gm, base64.b64encode(buf.read()).decode(), "image/jpeg"):
        await message.answer("🤷 Bu rasmda nakladnoy topilmadi yoki o'qib bo'lmadi.")


# ----------------------------------------------------------------------
# Buyruqlar
# ----------------------------------------------------------------------
@router.message(Command("kirim"))
async def cmd_kirim(message: Message):
    import user_reader
    groups = [g["title"] or str(g["chat_id"]) for g in database.kirim_groups_all()] + [str(c) for c in config.KIRIM_CHATS]
    st = user_reader.status()["state"]
    await message.answer(
        "📥 <b>Snabjeniya → Оприходование</b>\n\n"
        f"👥 Guruh: {esc(', '.join(groups)) if groups else '⚠️ tanlanmagan — /kirim_guruh'}\n"
        f"👤 Shaxsiy profil: {'✅ ulangan' if st == 'ok' else esc(st)}\n"
        f"📌 Izohlar: {len(database.kirim_notes_all())} ta (/kirim_izohlar)\n"
        f"🧠 O'rgatilgan nomlar: {len(database.kirim_aliases_all())} ta (/kirim_lugat)\n\n"
        "Guruhga nakladnoy rasmi tashlansa (o'zingiz tashlasangiz ham), sizga kartochka keladi. Kelmayotgan bo'lsa: /oqish\n\n"
        "«✅ Tasdiqlash» bosmaguningizcha omborga hech narsa "
        "qo'shilmaydi.\n\n/kirim_izoh matn — doimiy qoida qo'shish\n/kirim_tarix — nazorat: oxirgi nakladnoylar")


@router.message(Command("kirim_guruh"))
async def cmd_groups(message: Message):
    import user_reader
    try:
        groups = await user_reader.list_groups()
    except RuntimeError as e:
        await message.answer(f"⚠️ {esc(e)} Avval shaxsiy profilni ulang (/guruhlar da holati).")
        return
    on = kirim.watched_chats()
    _group_titles.update({g["id"]: g["title"] for g in groups})
    opts = [(("✅ " if g["id"] in on else "▫️ ") + g["title"][:50], f"kg:{g['id']}") for g in groups[:40]]
    await message.answer("👥 Nakladnoylar tashlanadigan guruhni tanlang (✅ — kuzatilmoqda):", reply_markup=choice_kb(opts))


@router.callback_query(F.data.startswith("kg:"))
async def cb_group(callback: CallbackQuery):
    try:
        chat_id = int(callback.data.split(":")[1])
    except ValueError:
        return
    if not database.kirim_group_remove(chat_id):
        database.kirim_group_add(chat_id, _group_titles.get(chat_id, str(chat_id)), callback.from_user.id)
        await callback.answer("✅ Kuzatilmoqda")
    else:
        await callback.answer("O'chirildi")
    on = kirim.watched_chats()
    opts = [(("✅ " if cid in on else "▫️ ") + t[:50], f"kg:{cid}") for cid, t in list(_group_titles.items())[:40]]
    await callback.message.edit_reply_markup(reply_markup=choice_kb(opts))


@router.message(Command("kirim_izoh"))
async def cmd_note(message: Message, command: CommandObject):
    if command.args and command.args.strip():
        database.kirim_note_add(command.args, message.from_user.id)
        await message.answer("📌 Izoh saqlandi. Ro'yxat: /kirim_izohlar")
        return
    _AWAIT[message.from_user.id] = {"sid": "", "stage": "note", "t": time.time()}
    await message.answer("✍️ Izohni yozing: nakladnoylarni qanday tushunish kerak (masalan, «Verve Trade narxi blok uchun, "
                         "1 blok = 10 dona»).")


def _notes_view() -> tuple[str, object]:
    notes = database.kirim_notes_all()
    if not notes:
        return "📌 Izoh yo'q. Qo'shish: /kirim_izoh matn", None
    lines = ["📌 <b>Izohlar</b> (har bir nakladnoyni o'qishda AI'ga beriladi):"]
    lines += [f"{k}. {esc(n['text'])}" for k, n in enumerate(notes, 1)]
    return "\n".join(lines), choice_kb([(f"🗑 {k}-izohni o'chirish", f"kd:{n['id']}") for k, n in enumerate(notes, 1)])


@router.message(Command("kirim_izohlar"))
async def cmd_notes(message: Message):
    text, kb = _notes_view()
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("kd:"))
async def cb_note_delete(callback: CallbackQuery):
    nid = callback.data.split(":")[1]
    if nid.isdigit():
        database.kirim_note_delete(int(nid))
    await callback.answer("O'chirildi")
    text, kb = _notes_view()
    await callback.message.edit_text(text, reply_markup=kb)


_STATUS = {"kutilmoqda": "⏳", "tasdiqlandi": "✅", "bekor": "❌"}


@router.message(Command("kirim_tarix"))
async def cmd_history(message: Message):
    rows = database.kirim_log_list(15)
    if not rows:
        await message.answer("Hali nakladnoy kelmagan.")
        return
    from datetime import datetime, timedelta, timezone
    tz = timezone(timedelta(hours=5))
    out = ["🗂 <b>Nazorat: oxirgi nakladnoylar</b>"]
    for r in rows:
        t = datetime.fromtimestamp(r["created_at"], tz).strftime("%d.%m %H:%M")
        line = f"{_STATUS.get(r['status'], '•')} {t} · {esc(r['supplier'] or '?')} · {kirim.fmt(r['total'] or 0)} so'm"
        if r["enter_name"]:
            line += f" · Оприходование № {esc(r['enter_name'])}"
        if r["user_name"]:
            line += f" · {esc(r['user_name'])}"
        if r["comment"]:
            line += f"\n    💬 {esc(r['comment'])}"
        if r["link"]:
            line += f' · <a href="{r["link"]}">rasm</a>'
        out.append(line)
    await message.answer("\n".join(out), disable_web_page_preview=True)


@router.message(Command("kirim_lugat"))
async def cmd_aliases(message: Message):
    rows = database.kirim_aliases_all()
    if not rows:
        await message.answer("🧠 Hali hech narsa o'rgatilmagan.")
        return
    out = ["🧠 <b>O'rgatilgan nomlar</b> (nakladnoyda → MoySklad):"]
    out += [f"• {esc(r['alias'])} → {esc(r['product_name'])}" + (f" ×{kirim.fmt(r['per'])}" if r["per"] != 1 else "")
            for r in rows]
    out.append("\nUnutish: /kirim_unut nakladnoydagi nom")
    text = "\n".join(out)
    for k in range(0, len(text), 3800):
        await message.answer(text[k:k + 3800])


@router.message(Command("kirim_unut"))
async def cmd_forget(message: Message, command: CommandObject):
    name = (command.args or "").strip()
    if name and database.kirim_alias_delete(kirim.akey(name)):
        await message.answer(f"🗑 «{esc(name)}» unutildi, keyingi safar yana so'raladi.")
    else:
        await message.answer("Topilmadi. Nomni /kirim_lugat dagidek aynan yozing.")
