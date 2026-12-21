"""handlers/feedup_chat.py — Feed Up «Заказ» xati SKRINSHOTLARI chatda: o'qish, filialni topish, otgruzka yaratish.

zakaz.py har bir rasmni avval shu yerga beradi (try_handle). Feed Up xati bo'lmasa — False, oddiy oqim davom etadi.
Ko'p rasm (albom yoki birma-bir, 25–30 tagacha) BITTA ro'yxatga yig'iladi:
  - rasmlar navbat bilan o'qiladi (bir vaqtda _AI_PARALLEL tadan — telefon va AI limiti uchun);
  - ro'yxat har safar chatning ENG PASTIGA qayta chiqariladi (eski nusxa o'chiriladi), o'qish tugaguncha
    «⏳ yana N ta rasm o'qilmoqda» deb turadi va «Yaratish» tugmasi chiqmaydi;
  ✅/🟢 filial topildi · ⚠️ filialni tanlash kerak · ♻️ bu zakaz № allaqachon otgruzka qilingan.
«✅ Otgruzka yaratish» bosilgandagina MoySklad'da hujjatlar yaratiladi (Feed Up qoidalari: feedup.create_demand).
/filiallar — filial kodi (yoki nomi) → MoySklad'dagi to'liq nom ro'yxati: ko'rish, yozish, o'chirish.
"""
import asyncio
import contextlib
import logging
import time
import uuid

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import database
import feedup
import feedup_photo
from ai import AIError
from draft_store import default_selection

from .common import IsAdmin, choice_kb, esc, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_SESS: dict[str, dict] = {}          # sid -> yig'ilgan zakazlar
_OPEN: dict[int, str] = {}           # user_id -> ochiq (hali yaratilmagan) sid
_LOCKS: dict[int, asyncio.Lock] = {}
_INFLIGHT: dict[int, int] = {}      # user_id -> hozir o'qilayotgan rasmlar soni
_JOIN_SEC = 10 * 60                  # shu vaqt ichida kelgan rasmlar bitta ro'yxatga qo'shiladi
_TTL = 6 * 3600
_AI_PARALLEL = 3                     # bir vaqtda nechta rasm AI'ga yuboriladi
_DEBOUNCE = 2.5                      # oxirgi rasmdan keyin shuncha soniya kutib, ro'yxat pastga qayta chiqariladi
_AI_SEM = asyncio.Semaphore(_AI_PARALLEL)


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


def _open_session(uid: int) -> dict | None:
    s = _SESS.get(_OPEN.get(uid) or "")
    if not s or s["busy"] or s["finished"] or time.time() - s["t"] > _JOIN_SEC:
        return None
    return s


def is_collecting(uid: int) -> bool:
    """Foydalanuvchida hozir Feed Up rasmlari yig'ilyaptimi (zakaz.py har rasm uchun «o'qilmoqda» yozmasligi uchun)."""
    return _open_session(uid) is not None


def _new_session(uid: int, chat_message: Message) -> dict:
    sid = uuid.uuid4().hex[:8]
    s = _SESS[sid] = {"sid": sid, "user": uid, "created": time.time(), "t": time.time(), "orders": [], "card": None,
                      "busy": False, "finished": False, "failed": 0, "src": chat_message,
                      "render": None}
    _OPEN[uid] = sid
    return s


async def _read(image_b64: str, media_type: str) -> dict | None:
    """AI bilan o'qish: bir vaqtda _AI_PARALLEL ta, AI xatosida bir marta qayta urinadi."""
    async with _AI_SEM:
        try:
            return await feedup_photo.read(image_b64, media_type)
        except AIError:
            await asyncio.sleep(3)
            return await feedup_photo.read(image_b64, media_type)


async def try_handle(message: Message, image_b64: str, media_type: str) -> bool:
    uid = message.from_user.id
    lock = _LOCKS.setdefault(uid, asyncio.Lock())
    _INFLIGHT[uid] = _INFLIGHT.get(uid, 0) + 1
    try:
        try:
            order = await _read(image_b64, media_type)
        except Exception as e:
            logger.warning("Feed Up sifatida o'qilmadi: %s", e,
                           exc_info=not isinstance(e, (AIError, feedup_photo.FeedupPhotoError)))
            s = _open_session(uid)
            if s is None:
                return False                   # Feed Up yig'ilmayapti — oddiy oqim o'zi hal qiladi
            s["failed"] += 1
            _schedule(s)
            return True
        if order is None:
            s = _open_session(uid)
            if s:
                _schedule(s)
            return False
        item = await _item(order)
        async with lock:
            _purge()
            s = _open_session(uid) or _new_session(uid, message)
            s["t"] = time.time()
            if any(o["order"]["order_no"] and o["order"]["order_no"] == order["order_no"] for o in s["orders"]):
                s.setdefault("dups", []).append(order["order_no"])
            else:
                s["orders"].append(item)
        _schedule(s)
        return True
    finally:
        _INFLIGHT[uid] = max(0, _INFLIGHT.get(uid, 1) - 1)


async def _item(order: dict) -> dict:
    try:
        res = await feedup_photo.resolve(order)
    except Exception as e:
        logger.exception("Feed Up filialini topib bo'lmadi")
        res = {"pick": None, "candidates": [], "by": None, "error": str(e)}
    try:
        prods, _missing = await feedup.feed_products()
        names = [p["name"] for p in prods]
    except Exception:
        logger.exception("Feed Up mahsulotlari olinmadi")
        names = []
    names = names or list(feedup.config.FEEDUP_PRODUCTS)
    qty, how = feedup_photo.flavour_split(order["comment"], order["packs"], names)
    return {"order": order, "cands": res["candidates"], "pick": res["pick"], "by": res["by"], "qty": qty, "names": names,
            "how": how, "dup": _done_name(order["order_no"]), "result": None, "error": res.get("error"), "asked": False}


def _pending(s: dict) -> int:
    return _INFLIGHT.get(s["user"], 0)


def _schedule(s: dict) -> None:
    """Ro'yxatni biroz kutib (yangi rasmlar kelishi mumkin) pastga qayta chiqaradi."""
    t = s.get("render")
    if t and not t.done():
        t.cancel()
    s["render"] = asyncio.create_task(_render_later(s))


async def _render_later(s: dict) -> None:
    try:
        await asyncio.sleep(_DEBOUNCE)
    except asyncio.CancelledError:
        return
    try:
        await _repost(s)
    except Exception:
        logger.exception("Feed Up ro'yxatini chiqarib bo'lmadi")


async def _repost(s: dict) -> None:
    """Savollarni (kerak bo'lsa) va ro'yxatni chatning eng pastiga chiqaradi; eski ro'yxat xabari o'chiriladi."""
    if not s["orders"] and not s["failed"]:
        return
    src = s["src"]
    if _pending(s) and s["card"] is not None:      # hali o'qilmoqda — ro'yxat joyida yangilanadi, chat to'lib ketmaydi
        text, kb = _card(s)
        with contextlib.suppress(Exception):
            await safe_edit(s["card"], text, kb)
            return
    if _pending(s) == 0:
        for i, o in enumerate(s["orders"]):
            if not o["pick"] and not o["dup"] and not o["result"] and o["cands"] and not o["asked"]:
                o["asked"] = True
                await _ask_pick(src, s["sid"], i)
    old, s["card"] = s["card"], None
    if old is not None:
        with contextlib.suppress(Exception):
            await old.delete()
    text, kb = _card(s)
    s["card"] = await src.answer(text, reply_markup=kb)


def _line(i: int, o: dict) -> str:
    od = o["order"]
    head = f"{od['shop'] or '?'}" + (f" ({od['code']})" if od["code"] else "")
    if o["result"]:
        mark, agent = "✅", f"→ {esc(o['pick']['name'])} · otgruzka №{esc(o['result'])}"
    elif o["dup"]:
        mark, agent = "♻️", f"— allaqachon bor: otgruzka №{esc(o['dup'])}"
    elif o["pick"]:
        mark, agent = "🟢", f"→ {esc(o['pick']['name'])}"
    elif o["cands"]:
        mark, agent = "⚠️", "— filialni tanlang (yuqorida)"
    else:
        mark, agent = "❌", "— Feed Up kontragenti topilmadi (/filiallar)"
    out = [f"{i + 1}. {mark} <b>{esc(head)}</b> {agent}",
           f"    {od['packs']:g} уп · {_n(od['total'])} so'm · №{esc(od['order_no'] or '?')}"]
    if o["how"] == "izoh bo'yicha":
        out.append("    🍦 " + ", ".join(f"{n.split()[1] if len(n.split()) > 1 else n} {q:g}"
                                       for n, q in zip(o["names"], o["qty"], strict=False) if q))
    elif od["comment"] or o["how"] != "teng":
        out.append("    🍦 " + esc(o["how"]))
    for w in od["warnings"]:
        out.append("    ⚠️ " + esc(w))
    if o["error"]:
        out.append("    ⚠️ " + esc(o["error"]))
    return "\n".join(out)


def _ready(s: dict) -> list[dict]:
    return [o for o in s["orders"] if o["pick"] and not o["dup"] and not o["result"] and o["order"]["packs"] > 0]


def _card(s: dict):
    sid, ords = s["sid"], s["orders"]
    lines = [f"📦 <b>Feed Up zakazlari: {len(ords)} ta</b> (rasmlardan)"] + [_line(i, o) for i, o in enumerate(ords)]
    if _pending(s):
        lines.append(f"\n⏳ Yana {_pending(s)} ta rasm o'qilmoqda…")
    if s["failed"]:
        lines.append(f"\n⚠️ {s['failed']} ta rasmni o'qib bo'lmadi — ularni qayta yuboring.")
    if s.get("dups"):
        lines.append("♻️ Ikki marta yuborilgan rasm(lar) bitta hisoblandi: " + ", ".join("№" + esc(x) for x in s["dups"]))
    ready = _ready(s)
    lines.append(f"\nTayyor: <b>{len(ready)} ta</b> · {sum(o['order']['packs'] for o in ready):g} уп · "
                 f"{_n(sum(o['order']['total'] for o in ready))} so'm (xatdagi narx; MoySklad'da kontragent narx turi qo'yiladi)")
    if s["finished"]:
        lines.append("✔️ Tugadi.")
    kb = None
    if not s["finished"]:
        b = InlineKeyboardBuilder()
        if ready and not _pending(s) and not s["busy"]:
            b.button(text=f"✅ {len(ready)} ta otgruzka yaratish", callback_data=f"fu:go:{sid}")
        b.button(text="❌ Bekor qilish", callback_data=f"fu:x:{sid}")
        b.adjust(1)
        kb = b.as_markup()
    return "\n".join(lines), kb


async def _refresh(s: dict) -> None:
    """Ro'yxatni joyida yangilaydi (tugma bosilganda)."""
    if s["card"] is None:
        return await _repost(s)
    text, kb = _card(s)
    try:
        await safe_edit(s["card"], text, kb)
    except Exception:
        await _repost(s)


async def _ask_pick(message: Message, sid: str, i: int) -> None:
    o = _SESS[sid]["orders"][i]
    od = o["order"]
    opts = [(c["name"], f"fu:p:{sid}:{i}:{j}") for j, c in enumerate(o["cands"][:6])]
    opts.append(("⏭ O'tkazib yuborish", f"fu:s:{sid}:{i}"))
    await message.answer(f"❓ {i + 1}. <b>{esc(od['shop'])}</b>" + (f" (kod {esc(od['code'])})" if od["code"] else "")
                         + " — qaysi filial? Tanlovingiz eslab qolinadi (/filiallar da ko'rinadi).", reply_markup=choice_kb(opts))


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
    feedup_photo.remember_agent(o["order"]["code"], c["id"], c["name"], o["order"]["shop"])
    for other in s["orders"]:          # shu kodli boshqa zakazlar ham darhol bog'lanadi
        if other is not o and not other["pick"] and other["order"]["code"] and other["order"]["code"] == o["order"]["code"]:
            other["pick"], other["by"] = c, "tanlov"
    await cb.answer("Eslab qolindi ✅")
    await safe_edit(cb.message, f"✅ {esc(o['order']['shop'])} ({esc(o['order']['code'] or '—')}) → {esc(c['name'])}")
    await _refresh(s)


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
    if _pending(s):
        return await cb.answer("Hali rasmlar o'qilmoqda, biroz kuting.", show_alert=True)
    _org, store = await default_selection(cb.from_user.id)
    if not store:
        return await cb.answer("Avval omborni tanlang (/setup).", show_alert=True)
    s["busy"] = True
    await cb.answer("Yaratilmoqda…")
    with contextlib.suppress(Exception):
        await safe_edit(cb.message, _card(s)[0] + "\n\n⏳ Otgruzkalar yaratilmoqda…")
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
    await _refresh(s)


# ----------------------------------------------------------------------
# /filiallar — filial kodi/nomi → MoySklad'dagi to'liq nom
# ----------------------------------------------------------------------
FILIAL_HELP = (
    "✏️ <b>Yozish:</b> /filiallar dan keyin har qatorga bittadan:\n"
    "<code>/filiallar\n44 = Feed Up - Алфраганус\n034 = Feed Up - Учтепа</code>\n"
    "Chapda — rasmdagi qavs ichidagi kod (aynan shunday, nollari bilan) yoki filial nomi, "
    "o'ngda — MoySklad'dagi to'liq nom.\n"
    "🗑 <b>O'chirish:</b> <code>/filial_ochir 44</code>"
)


def _list_text() -> str:
    rows = feedup_photo.saved_names()
    if not rows:
        return "📋 <b>Feed Up filiallari</b>: hali hech narsa yozilmagan.\n\n" + FILIAL_HELP
    body = "\n".join(f"• {'kod ' if r['by'] == 'kod' else ''}<b>{esc(r['key'])}</b> → {esc(r['agent_name'])}" for r in rows)
    return f"📋 <b>Feed Up filiallari</b> ({len(rows)} ta):\n{body}\n\n" + FILIAL_HELP


async def _send_long(message: Message, text: str) -> None:
    while text:
        part, text = text[:3900], text[3900:]
        await message.answer(part)


@router.message(Command("filiallar", "filial"))
async def cmd_filiallar(message: Message, command: CommandObject):
    lines = feedup_photo.parse_set_lines(command.args or "")
    if not lines:
        return await _send_long(message, _list_text())
    out = []
    for ln in lines:
        if ln["error"]:
            out.append(f"⚠️ {esc(ln['raw'])} — {esc(ln['error'])}")
            continue
        try:
            agent, cands = await feedup_photo.find_full_name(ln["full"])
        except Exception as e:
            out.append(f"⚠️ {esc(ln['raw'])} — MoySklad'dan o'qib bo'lmadi: {esc(e)}")
            continue
        if not agent:
            hint = (" O'xshashlari: " + "; ".join(esc(c["name"]) for c in cands[:3])) if cands else ""
            out.append(f"❌ {esc(ln['raw'])} — «{esc(ln['full'])}» nomli Feed Up kontragenti topilmadi.{hint}")
            continue
        feedup_photo.remember_agent(ln["code"], agent["id"], agent["name"], ln["shop"])
        left = f"kod {ln['code']}" if ln["code"] else ln["shop"]
        out.append(f"✅ {esc(left)} → {esc(agent['name'])}")
        s = _open_session(message.from_user.id)
        if s:                              # ochiq ro'yxatdagi shu filial zakazlari ham darhol bog'lanadi
            for o in s["orders"]:
                same = (ln["code"] and o["order"]["code"] == ln["code"]) or \
                       (not ln["code"] and feedup_photo.name_key(o["order"]["shop"]) == feedup_photo.name_key(ln["shop"]))
                if same and not o["result"]:
                    o["pick"], o["by"] = agent, "tanlov"
            _schedule(s)
    await _send_long(message, "\n".join(out))


@router.message(Command("filial_ochir"))
async def cmd_filial_ochir(message: Message, command: CommandObject):
    keys = [x.strip() for x in (command.args or "").replace(",", "\n").splitlines() if x.strip()]
    if not keys:
        return await message.answer("O'chiriladigan kodni yozing: <code>/filial_ochir 44</code>")
    out = []
    for k in keys:
        sk = feedup_photo.code_key(k) if k.isdigit() else feedup_photo.name_key(k)
        ok = bool(sk) and database.chain_store_delete(sk)
        out.append(("🗑 " if ok else "⚠️ topilmadi: ") + esc(k))
    await message.answer("\n".join(out))
