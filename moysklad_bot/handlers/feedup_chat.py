"""handlers/feedup_chat.py — Feed Up «Заказ» xati SKRINSHOTI chatda: o'qish, filialni topish, otgruzka yaratish.

zakaz.py har bir rasmni avval shu yerga beradi (try_handle). Feed Up xati bo'lmasa — False, oddiy oqim davom etadi.
Bir necha rasm ketma-ket (yoki albom) yuborilsa — 10 daqiqa ichidagilari BITTA kartochkaga yig'iladi:
  ✅ filial topildi  ·  ⚠️ filialni tanlash kerak (kod birinchi marta ko'rildi yoki bir xil nomli filiallar)
  ♻️ bu zakaz № allaqachon otgruzka qilingan — qayta yaratilmaydi.
«✅ Otgruzka yaratish» bosilgandagina MoySklad'da hujjatlar yaratiladi (Feed Up qoidalari: feedup.create_demand).
"""
import asyncio
import logging
import time
import uuid

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import database
import feedup
import feedup_photo
from draft_store import default_selection

from .common import IsAdmin, choice_kb, esc, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.callback_query.filter(IsAdmin())

_SESS: dict[str, dict] = {}          # sid -> yig'ilgan zakazlar
_OPEN: dict[int, str] = {}           # user_id -> ochiq (hali yaratilmagan) sid
_LOCKS: dict[int, asyncio.Lock] = {}
_JOIN_SEC = 10 * 60                  # shu vaqt ichida kelgan rasmlar bitta kartochkaga qo'shiladi
_TTL = 6 * 3600


def _n(x) -> str:
    x = float(x or 0)
    return f"{x:,.0f}".replace(",", " ") if x.is_integer() else f"{x:,.2f}"


def _purge() -> None:
    now = time.time()
    for k in [k for k, s in _SESS.items() if now - s["created"] > _TTL]:
        _SESS.pop(k, None)
    for u in [u for u, k in _OPEN.items() if k not in _SESS]:
        _OPEN.pop(u, None)


def _done_name(order_no: str) -> str | None:
    return database.vil_meta_get("fu_order:" + order_no) if order_no else None


async def try_handle(message: Message, image_b64: str, media_type: str) -> bool:
    try:
        order = await feedup_photo.read(image_b64, media_type)
    except feedup_photo.FeedupPhotoError as e:
        await message.answer(f"⚠️ Feed Up rasmi: {esc(e)}")
        return True
    except Exception:
        logger.info("Rasm Feed Up xati sifatida o'qilmadi — keyingi oqimga o'tiladi", exc_info=True)
        return False
    if order is None:
        return False
    try:
        res = await feedup_photo.resolve(order)
    except Exception as e:
        logger.exception("Feed Up filialini topib bo'lmadi")
        res = {"pick": None, "candidates": [], "by": None, "error": str(e)}
    prods, _missing = await feedup.feed_products()
    names = [p["name"] for p in prods] or list(feedup.config.FEEDUP_PRODUCTS)
    qty, how = feedup_photo.flavour_split(order["comment"], order["packs"], names)
    item = {"order": order, "cands": res["candidates"], "pick": res["pick"], "by": res["by"], "qty": qty, "names": names,
            "how": how, "dup": _done_name(order["order_no"]), "result": None, "error": res.get("error")}
    uid = message.from_user.id
    lock = _LOCKS.setdefault(uid, asyncio.Lock())
    async with lock:
        _purge()
        sid = _OPEN.get(uid)
        s = _SESS.get(sid) if sid else None
        if not s or s["busy"] or s["finished"] or time.time() - s["t"] > _JOIN_SEC:
            sid = uuid.uuid4().hex[:8]
            s = _SESS[sid] = {"user": uid, "created": time.time(), "t": time.time(), "orders": [], "card": None,
                              "busy": False, "finished": False}
            _OPEN[uid] = sid
        if any(o["order"]["order_no"] and o["order"]["order_no"] == order["order_no"] for o in s["orders"]):
            await message.answer(f"♻️ Zakaz №{esc(order['order_no'])} shu ro'yxatda bor — ikkinchi marta qo'shilmadi.")
            return True
        s["orders"].append(item)
        s["t"] = time.time()
        await _show(message, sid)
        if not item["pick"] and not item["dup"] and item["cands"]:
            await _ask_pick(message, sid, len(s["orders"]) - 1)
    return True


def _line(i: int, o: dict) -> str:
    od = o["order"]
    head = f"{od['shop'] or '?'}" + (f" ({od['code']})" if od["code"] else "")
    if o["result"]:
        mark, agent = "✅", f"→ {esc(o['pick']['name'])} · otgruzka №{esc(o['result'])}"
    elif o["dup"]:
        mark, agent = "♻️", f"— allaqachon bor: otgruzka №{esc(o['dup'])}"
    elif o["pick"]:
        mark, agent = "🟢", f"→ {esc(o['pick']['name'])}" + (" (kod bo'yicha)" if o["by"] == "kod" else "")
    elif o["cands"]:
        mark, agent = "⚠️", "— filialni tanlang (pastda)"
    else:
        mark, agent = "❌", "— Feed Up kontragenti topilmadi"
    out = [f"{i + 1}. {mark} <b>{esc(head)}</b> {agent}",
           f"    {od['packs']:g} уп · {_n(od['total'])} so'm · №{esc(od['order_no'] or '?')} · yetkazish {esc(od['delivery'] or '?')}"]
    if o["how"] == "izoh bo'yicha":
        out.append("    🍦 " + ", ".join(f"{n.split()[1] if len(n.split()) > 1 else n} {q:g}" for n, q in zip(o["names"], o["qty"], strict=False) if q))
    elif od["comment"] or o["how"] != "teng":
        out.append("    🍦 " + esc(o["how"]))
    for w in od["warnings"]:
        out.append("    ⚠️ " + esc(w))
    if o["error"]:
        out.append("    ⚠️ " + esc(o["error"]))
    return "\n".join(out)


def _ready(s: dict) -> list[dict]:
    return [o for o in s["orders"] if o["pick"] and not o["dup"] and not o["result"] and o["order"]["packs"] > 0]


async def _show(message: Message, sid: str) -> None:
    s = _SESS[sid]
    ords = s["orders"]
    lines = [f"📦 <b>Feed Up zakazlari: {len(ords)} ta</b> (rasmlardan)"] + [_line(i, o) for i, o in enumerate(ords)]
    ready = _ready(s)
    lines.append(f"\nTayyor: <b>{len(ready)} ta</b> · {sum(o['order']['packs'] for o in ready):g} уп · "
                 f"{_n(sum(o['order']['total'] for o in ready))} so'm (xatdagi narx; MoySklad'da kontragent narx turi qo'yiladi)")
    if s["finished"]:
        lines.append("✔️ Tugadi.")
    kb = None
    if not s["finished"]:
        b = InlineKeyboardBuilder()
        if ready:
            b.button(text=f"✅ {len(ready)} ta otgruzka yaratish", callback_data=f"fu:go:{sid}")
        b.button(text="❌ Bekor qilish", callback_data=f"fu:x:{sid}")
        b.adjust(1)
        kb = b.as_markup()
    text = "\n".join(lines)
    if s["card"] is not None:
        try:
            await safe_edit(s["card"], text, kb)
            return
        except Exception:
            logger.info("Kartochkani yangilab bo'lmadi — yangisi yuboriladi", exc_info=True)
    s["card"] = await message.answer(text, reply_markup=kb)


async def _ask_pick(message: Message, sid: str, i: int) -> None:
    o = _SESS[sid]["orders"][i]
    od = o["order"]
    opts = [(c["name"], f"fu:p:{sid}:{i}:{j}") for j, c in enumerate(o["cands"][:6])]
    opts.append(("⏭ O'tkazib yuborish", f"fu:s:{sid}:{i}"))
    await message.answer(f"❓ {i + 1}. <b>{esc(od['shop'])}</b>" + (f" (kod {esc(od['code'])})" if od["code"] else "")
                         + " — qaysi filial? Tanlovingiz shu kod uchun eslab qolinadi.", reply_markup=choice_kb(opts))


def _sess(cb: CallbackQuery, sid: str) -> dict | None:
    s = _SESS.get(sid)
    return s if s and s["user"] == cb.from_user.id else None


@router.callback_query(F.data.startswith("fu:p:"))
async def cb_pick(cb: CallbackQuery):
    _, _, sid, i, j = cb.data.split(":")
    s = _sess(cb, sid)
    if not s or s["busy"] or s["finished"]:
        return await cb.answer("Ro'yxat eskirgan.", show_alert=True)
    try:
        o = s["orders"][int(i)]
        c = o["cands"][int(j)]
    except (IndexError, ValueError):
        return await cb.answer("Variant topilmadi.", show_alert=True)
    o["pick"], o["by"] = c, "tanlov"
    feedup_photo.remember_agent(o["order"]["code"], c["id"], c["name"])
    await cb.answer("Eslab qolindi ✅")
    await safe_edit(cb.message, f"✅ {esc(o['order']['shop'])} ({esc(o['order']['code'] or '—')}) → {esc(c['name'])}")
    await _show(cb.message, sid)


@router.callback_query(F.data.startswith("fu:s:"))
async def cb_skip(cb: CallbackQuery):
    _, _, sid, i = cb.data.split(":")
    s = _sess(cb, sid)
    if not s:
        return await cb.answer("Ro'yxat eskirgan.", show_alert=True)
    await cb.answer("O'tkazib yuborildi")
    await safe_edit(cb.message, f"⏭ {esc(s['orders'][int(i)]['order']['shop'])} — o'tkazib yuborildi")


@router.callback_query(F.data.startswith("fu:x:"))
async def cb_cancel(cb: CallbackQuery):
    sid = cb.data.split(":")[2]
    s = _sess(cb, sid)
    if not s or s["busy"]:
        return await cb.answer("Bajarilmoqda yoki eskirgan.", show_alert=True)
    s["finished"] = True
    _OPEN.pop(cb.from_user.id, None)
    await cb.answer("Bekor qilindi")
    await safe_edit(cb.message, "❌ Feed Up ro'yxati bekor qilindi. MoySklad'da hech narsa yaratilmadi.")


@router.callback_query(F.data.startswith("fu:go:"))
async def cb_go(cb: CallbackQuery):
    sid = cb.data.split(":")[2]
    s = _sess(cb, sid)
    if not s or s["busy"] or s["finished"]:
        return await cb.answer("Bajarilmoqda yoki eskirgan.", show_alert=True)
    _org, store = await default_selection(cb.from_user.id)
    if not store:
        return await cb.answer("Avval omborni tanlang (/start → sozlamalar).", show_alert=True)
    s["busy"] = True
    await cb.answer("Yaratilmoqda…")
    try:
        for o in _ready(s):
            od = o["order"]
            dup = _done_name(od["order_no"])
            if dup:
                o["dup"] = dup
                continue
            desc = f"Feed Up №{od['order_no']}" + (f" · {od['comment']}" if od["comment"] else "")
            try:
                doc = await feedup.create_demand(o["pick"]["id"], store["id"], o["qty"], desc)
            except Exception as e:
                logger.exception("Feed Up otgruzkasi yaratilmadi: %s", od["order_no"])
                o["error"] = f"Yaratilmadi: {e}"
                continue
            o["result"] = doc.get("name", "?")
            if od["order_no"]:
                database.vil_meta_set("fu_order:" + od["order_no"], o["result"])
            try:
                database.save_document(cb.from_user.id, "demand", doc.get("id", ""), o["result"],
                                       user_name=cb.from_user.full_name, source="feedup_rasm",
                                       counterparty=o["pick"]["name"], total=od["total"])
            except Exception:
                logger.exception("Tarixga yozib bo'lmadi")
    finally:
        s["busy"] = False
    if not _ready(s):
        s["finished"] = True
        _OPEN.pop(cb.from_user.id, None)
    await _show(cb.message, sid)
