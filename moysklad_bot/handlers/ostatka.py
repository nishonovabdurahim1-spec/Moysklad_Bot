"""handlers/ostatka.py — qoldiq (ostatka) ro'yxatini MoySklad bilan tenglashtirish.

Ro'yxatni matn qilib yuborasiz («ОСТАТОК ...» sarlavhasi bilan yoki /ostatka dan keyin) -> bot reja ko'rsatadi (qaysi mahsulot qanchadan
qanchaga o'zgaradi) -> tugma bosilgach ombor qoldig'i ro'yxatga tenglashtiriladi: ko'pi — списание, kami — оприходование.
Mantiq stock_sync.py da.
"""
import logging
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import draft_store
import moysklad_api as api
import stock_sync
from database import log
from .common import IsAdmin, esc, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_TTL = 2 * 3600
_S: dict[str, dict] = {}           # sid -> sessiya
_WAIT: dict[int, float] = {}       # user_id -> /ostatka dan keyin ro'yxat kutilmoqda (vaqt)
_WAIT_TTL = 15 * 60


def _today() -> date:
    return datetime.now(timezone(timedelta(hours=5))).date()      # Toshkent


def _fmt_day(d: date | None) -> str:
    return "bugun (hozirgi vaqt)" if d is None or d >= _today() else d.strftime("%d.%m.%Y") + ", 23:59"


def _purge() -> None:
    now = time.time()
    for k in [k for k, s in _S.items() if now - s["created"] > _TTL]:
        del _S[k]
    for u in [u for u, t in _WAIT.items() if now - t > _WAIT_TTL]:
        del _WAIT[u]


class IsStockList(BaseFilter):
    """«ОСТАТОК ...» sarlavhali ro'yxat, yoki /ostatka dan keyin yuborilgan matn."""
    async def __call__(self, message: Message) -> bool:
        if not message.text or message.text.startswith("/") or not message.from_user:
            return False
        waiting = time.time() - _WAIT.get(message.from_user.id, 0) <= _WAIT_TTL
        return waiting or stock_sync.looks_like_stock_list(message.text)


def _chunks(lines: list[str], limit: int = 3600) -> list[str]:
    out, cur = [], ""
    for ln in lines:
        if cur and len(cur) + len(ln) + 1 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{ln}" if cur else ln
    return out + ([cur] if cur else [])


@router.message(Command("ostatka"))
async def cmd_ostatka(message: Message):
    _WAIT[message.from_user.id] = time.time()
    await message.answer(
        "📋 <b>Qoldiqni tenglashtirish</b>\n\n"
        "Qoldiq ro'yxatini matn qilib yuboring (har qatorda «nom - son», masalan <code>Клубника-34 дона</code>; "
        "sarlavhalar BOSH HARFDA: <code>СИРОБЛАР</code>).\n"
        "Bot avval faqat <b>rejani ko'rsatadi</b> — hech narsa o'zgarmaydi. Tasdiqlasangiz: ro'yxatdagi son ombordagidan kam bo'lsa — "
        "списание, ko'p bo'lsa — оприходование hujjati yaratiladi.\nOmbor: /setup dagi standart ombor.")


@router.message(F.text, IsStockList())
async def on_stock_list(message: Message):
    _purge()
    _WAIT.pop(message.from_user.id, None)
    uid = message.from_user.id
    rows = stock_sync.parse_stock_list(message.text)
    parsed = [r for r in rows if r.qty is not None]
    if len(parsed) < 1:
        await message.answer("⚠️ Ro'yxatdan «nom - son» qatorlari topilmadi. Masalan: <code>Клубника-34 дона</code>")
        return
    try:
        org, store = await draft_store.default_selection(uid)
    except api.MoySkladError as e:
        await message.answer(f"⚠️ Tashkilot/ombor olinmadi: {esc(e)}")
        return
    if not (org and store):
        await message.answer("⚠️ Avval standart tashkilot va omborni tanlang: /setup")
        return
    progress = await message.answer(f"⏳ {len(parsed)} ta qator o'qildi. «{esc(store['name'])}» ombori bilan solishtirilmoqda (1–2 daqiqa)...")
    try:
        await stock_sync.match_items(rows)
        stock = await stock_sync.store_stock(store["id"])
    except api.MoySkladError as e:
        await safe_edit(progress, f"⚠️ MoySklad bilan ishlab bo'lmadi: {esc(e)}")
        return
    sid = uuid.uuid4().hex[:8]
    _S[sid] = {"user": uid, "created": time.time(), "rows": rows, "stock": stock, "org": org, "store": store, "busy": False, "done": False,
                "day": stock_sync.parse_day(message.text, _today())}
    log(uid, "ostatka_list", {"rows": len(rows), "parsed": len(parsed)})
    await _show_plan(message, progress, sid)


def _plan(s: dict, include_maybe: bool) -> stock_sync.Plan:
    for r in s["rows"]:
        r.current = None
    return stock_sync.build_plan(s["rows"], s["stock"], include_maybe)


def _kb(s: dict, sid: str, base, wide) -> InlineKeyboardBuilder:
    kb = InlineKeyboardBuilder()
    n = len(base.enter) + len(base.loss)
    if n:
        kb.button(text=f"✅ Tenglashtirish ({n} ta)", callback_data=f"os:go:{sid}:0")
    extra = len(wide.enter) + len(wide.loss) - n
    if extra > 0:
        kb.button(text=f"➕ Aniq emaslar bilan ({n + extra} ta)", callback_data=f"os:go:{sid}:1")
    if n or extra:
        kb.button(text="🧪 Sinab ko'rish (hujjat yaratilmaydi)", callback_data=f"os:dry:{sid}")
    yday = _today() - timedelta(days=1)
    if s.get("day") == yday:
        kb.button(text="📅 Bugungi sana bilan", callback_data=f"os:day:{sid}:t")
    else:
        kb.button(text=f"📅 Kechagi sana bilan ({yday.strftime('%d.%m')})", callback_data=f"os:day:{sid}:y")
    kb.button(text="❌ Bekor", callback_data=f"os:x:{sid}")
    kb.adjust(1)
    return kb


async def _show_plan(message: Message, progress: Message, sid: str) -> None:
    s = _S[sid]
    base, wide = _plan(s, False), _plan(s, True)
    s["include_maybe"] = False
    head = [f"📋 <b>Qoldiq rejasi</b> — ombor: <b>{esc(s['store']['name'])}</b>",
            f"📅 Hujjat sanasi: <b>{_fmt_day(s.get('day'))}</b>",
            f"✅ o'zgaradi: {len(base.enter) + len(base.loss)} (оприходование {len(base.enter)}, списание {len(base.loss)}) · "
            f"o'zgarmaydi: {len(base.same)} · ❓ aniq emas: {len(base.maybe)} · ❌ topilmadi: {len(base.none)} · ⚠️ o'qilmadi: {len(base.skipped)}"]
    body: list[str] = []
    if base.loss:
        body += ["", "➖ <b>Списание</b> (omborda ko'p):"] + [stock_sync.fmt_change(r) for r in base.loss]
    if base.enter:
        body += ["", "➕ <b>Оприходование</b> (omborda kam):"] + [stock_sync.fmt_change(r) for r in base.enter]
    if base.maybe:
        body += ["", "❓ <b>Aniq emas</b> (hozircha kiritilmaydi):"]
        for r in base.maybe:
            alt = ", ".join(esc(c["name"]) for c in (r.candidates or [])[:2]) or esc(r.product_name)
            body.append(f"• {esc(r.name)} {stock_sync._n(r.qty or 0)} → {alt}")
    if base.none:
        body += ["", "❌ <b>MoySklad'da topilmadi</b>:"] + [f"• {esc(r.name)} — {stock_sync._n(r.qty or 0)}" for r in base.none]
    if base.skipped:
        body += ["", "⚠️ <b>Miqdori yo'q / o'qilmadi</b>:"] + [f"• {esc(r.raw)}" for r in base.skipped]
    if base.duplicates:
        body += ["", "♻️ Bir mahsulotga ikki qator tushdi (ikkinchisi olinmadi):"] + [f"• {esc(r.raw)}" for r in base.duplicates]

    kb = _kb(s, sid, base, wide)
    n = len(base.enter) + len(base.loss)
    extra = len(wide.enter) + len(wide.loss) - n
    if not n and not extra:
        body += ["", "ℹ️ O'zgartiradigan narsa yo'q."]
    parts = _chunks(head + body)
    await safe_edit(progress, parts[0], kb.as_markup() if len(parts) == 1 else None)
    for i, part in enumerate(parts[1:], 1):
        await message.answer(part, reply_markup=kb.as_markup() if i == len(parts) - 1 else None)


def _session(callback: CallbackQuery) -> tuple[str, dict] | None:
    sid = callback.data.split(":")[2]
    s = _S.get(sid)
    return (sid, s) if s and s["user"] == callback.from_user.id else None


@router.callback_query(F.data.startswith("os:x:"))
async def cb_cancel(callback: CallbackQuery):
    sid = callback.data.split(":")[2]
    _S.pop(sid, None)
    await callback.answer("Bekor qilindi")
    await callback.message.answer("❌ Bekor qilindi. MoySklad'da hech narsa o'zgarmadi.")


@router.callback_query(F.data.startswith("os:day:"))
async def cb_day(callback: CallbackQuery):
    got = _session(callback)
    if not got:
        await callback.answer("Muddati o'tdi, ro'yxatni qayta yuboring.", show_alert=True)
        return
    sid, s = got
    if s["busy"] or s["done"]:
        await callback.answer("Allaqachon bajarilmoqda/bajarildi.", show_alert=True)
        return
    s["day"] = _today() - timedelta(days=1) if callback.data.endswith(":y") else None
    await callback.answer("Sana o'zgardi")
    kb = _kb(s, sid, _plan(s, False), _plan(s, True))
    try:
        await callback.message.edit_reply_markup(reply_markup=kb.as_markup())
    except Exception:
        logger.debug("tugmalarni yangilab bo'lmadi", exc_info=True)
    await callback.message.answer(f"📅 Hujjat sanasi: <b>{_fmt_day(s.get('day'))}</b>")


@router.callback_query(F.data.startswith("os:dry:"))
async def cb_dry(callback: CallbackQuery):
    got = _session(callback)
    if not got:
        await callback.answer("Muddati o'tdi, ro'yxatni qayta yuboring.", show_alert=True)
        return
    sid, s = got
    plan = _plan(s, True)
    await callback.answer()
    await callback.message.answer(f"🧪 Sinov: yaratilgan bo'lardi — списание {len(plan.loss)} qator, оприходование {len(plan.enter)} qator. "
                                  "Hech narsa yaratilmadi.")


@router.callback_query(F.data.startswith("os:go:"))
async def cb_go(callback: CallbackQuery):
    got = _session(callback)
    if not got:
        await callback.answer("Muddati o'tdi, ro'yxatni qayta yuboring.", show_alert=True)
        return
    sid, s = got
    if s["busy"] or s["done"]:
        await callback.answer("Allaqachon bajarilmoqda/bajarildi.", show_alert=True)
        return
    s["busy"] = True
    include_maybe = callback.data.endswith(":1")
    await callback.answer("Hujjatlar yaratilmoqda...")
    try:
        plan = _plan(s, include_maybe)
        day = s.get("day")
        comment = f"Qoldiq tenglashtirish (bot), {(day if day and day < _today() else _today()).strftime('%d.%m.%Y')}"
        res = await stock_sync.apply_plan(plan, s["org"]["id"], s["store"]["id"], comment, moment=stock_sync.day_moment(day))
    except Exception as e:
        logger.exception("Qoldiqni tenglashtirishda xato")
        s["busy"] = False
        await callback.message.answer(f"⚠️ Xato: {esc(type(e).__name__)}: {esc(e)}. Hujjat yaratilgan-yaratilmaganini MoySklad'da tekshiring.")
        return
    s["busy"] = False
    lines = ["📋 <b>Qoldiq tenglashtirildi</b> — sana: " + _fmt_day(s.get("day"))]
    if res["loss"]:
        lines.append(f"➖ Списание №{esc(res['loss'].get('name', '?'))} — {len(plan.loss)} qator")
    if res["enter"]:
        lines.append(f"➕ Оприходование №{esc(res['enter'].get('name', '?'))} — {len(plan.enter)} qator")
    lines += [f"⚠️ {esc(e)}" for e in res["errors"]]
    if res["errors"]:
        lines.append("Yaratilgan hujjat qayta yaratilmaydi; xatosi bor qismini MoySklad'da qo'lda kiriting.")
    s["done"] = bool(res["loss"] or res["enter"]) and not res["errors"]
    log(callback.from_user.id, "ostatka_apply", {"loss": bool(res["loss"]), "enter": bool(res["enter"]), "errors": len(res["errors"])})
    await callback.message.answer("\n".join(lines))
    # qisman yaratilgan bo'lsa sessiya yopiladi: qayta bosish takror hujjat yaratmasin
    if res["loss"] or res["enter"]:
        s["done"] = True
