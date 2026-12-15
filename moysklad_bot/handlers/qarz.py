"""handlers/qarz.py — /qarz: kontragent qarzdorligini bot orqali yopish.

Oldin har bir otgruzkaga kirib «to'landi» qilib, alohida pul kirimi (приходный ордер) yaratish kerak edi. Endi:
  1. kontragent nomini yozasiz -> yopilmagan otgruzkalar va ularning yoshi (0–30 kun, 31–90 ...) ko'rinadi;
  2. nimani yopishni tanlaysiz: bu/o'tgan hafta, kerakli hafta yoki oy, so'nggi 1/3/6/12 oy, hammasi;
     tanlangan davr ichida — hammasini, kerakli nakladnoylarni belgilab, yoki summa yozib (eng eskisidan);
  3. tasdiqlaysiz va naqd (приходный ордер) yoki bank (входящий платёж) turini tanlaysiz — bitta hujjat hammasini yopadi.
Hujjat yaratilgach har bir otgruzka haqiqatan to'langan bo'lganini qayta tekshiradi.
"""
import html
import logging
import re
import time
import uuid

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import database
import debt_report
import debts
import moysklad_api as api

from .common import IsAdmin, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_Q: dict[str, dict] = {}          # sid -> seans
_QA: dict[int, dict] = {}         # user_id -> kutilayotgan matn: {"sid", "stage": "search"|"amount", "t"}
_TTL = 3 * 3600
_PAGE = 8
esc = html.escape


def _kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for row in rows:
        kb.row(*[InlineKeyboardButton(text=t, callback_data=d) for t, d in row])
    return kb.as_markup()


def _purge() -> None:
    now = time.time()
    for k in [k for k, s in _Q.items() if now - s["created"] > _TTL]:
        del _Q[k]
    for u in [u for u, a in _QA.items() if now - a["t"] > _TTL]:
        del _QA[u]


def _new(user_id: int) -> str:
    _purge()
    sid = uuid.uuid4().hex[:8]
    _Q[sid] = {"user": user_id, "created": time.time(), "agent": None, "cands": [], "dems": [], "sel": set(),
               "alloc": [], "busy": False, "done": False,
               "scope": None, "label": ""}
    _QA[user_id] = {"sid": sid, "stage": "search", "t": time.time()}
    try:        # boshqa matnli oqim (viloyat o'rgatish) bilan to'qnashmasin
        from . import viloyat_chat
        viloyat_chat._AWAIT.pop(user_id, None)
    except Exception:
        pass
    return sid


def _sess(cb: CallbackQuery, sid: str) -> dict | None:
    s = _Q.get(sid)
    return s if s and s["user"] == cb.from_user.id else None


# ----------------------------------------------------------------------
# Ko'rinishlar
# ----------------------------------------------------------------------
def _scope(s: dict) -> list[dict]:
    """Tanlangan davrdagi nakladnoylar (davr tanlanmagan bo'lsa — hammasi)."""
    return s["dems"] if s.get("scope") is None else s["scope"]


def _set_scope(s: dict, dems: list[dict] | None, label: str = "") -> None:
    s["scope"], s["label"], s["sel"] = dems, label, set()


def _day(d: dict, fmt: str = "%d.%m.%y") -> str:
    return d["day"].strftime(fmt) if d["day"] else "?"


def v_summary(s: dict) -> tuple[str, InlineKeyboardMarkup]:
    dems = s["dems"]
    total = sum(d["due"] for d in dems)
    lines = [f"💳 <b>{esc(s['agent']['name'])}</b> — yopilmagan nakladnoylar",
             f"📄 {len(dems)} ta · jami <b>{debts.money(total)}</b> so'm", ""]
    lines += [f"• {lbl}: {n} ta — {debts.money(sm)}" for lbl, n, sm in debts.age_summary(dems)]
    lines += ["", "<i>Hisob otgruzkalar bo'yicha; MoySklad'dagi umumiy balans (avans, qaytarish) bilan farq qilishi mumkin.</i>",
              "", "Qaysi qarzni yopamiz?"]
    sid = s["sid"]
    mon = debts.week_start(debts.today())
    return "\n".join(lines), _kb([
        [("📅 Bu hafta", f"qw:{sid}:{mon:%Y%m%d}"), ("📅 O'tgan hafta", f"qw:{sid}:{mon - debts.timedelta(days=7):%Y%m%d}")],
        [("🗓 Haftani tanlash", f"qW:{sid}"), ("🗓 Oyni tanlash", f"qO:{sid}")],
        [("📅 So'nggi 1 oy", f"qm:{sid}:1"), ("3 oy", f"qm:{sid}:3")],
        [("6 oy", f"qm:{sid}:6"), ("1 yil", f"qm:{sid}:12")],
        [(f"🔢 Hammasi ({len(dems)} ta)", f"qm:{sid}:all")],
        [("☑️ Nakladnoylarni o'zim tanlayman", f"ql:{sid}:0")],
        [("💰 Summa bo'yicha (eng eskisidan)", f"qs:{sid}")],
        [("❌ Bekor qilish", f"qx:{sid}")]])


def v_weeks(s: dict) -> tuple[str, InlineKeyboardMarkup]:
    sid = s["sid"]
    rows = [[(f"{debts.week_label(w)} · {n} ta · {debts.money(sm)}", f"qw:{sid}:{w:%Y%m%d}")] for w, n, sm in debts.by_week(s["dems"])[:12]]
    rows.append([("↩️ Orqaga", f"qb:{sid}")])
    return f"🗓 <b>{esc(s['agent']['name'])}</b> — qaysi hafta? (qarzi bor haftalar, yangisidan)", _kb(rows)


def v_months(s: dict) -> tuple[str, InlineKeyboardMarkup]:
    sid = s["sid"]
    rows = [[(f"{debts.month_label(y, m)} · {n} ta · {debts.money(sm)}", f"qo:{sid}:{y}{m:02d}")] for y, m, n, sm in debts.by_month(s["dems"])[:18]]
    rows.append([("↩️ Orqaga", f"qb:{sid}")])
    return f"🗓 <b>{esc(s['agent']['name'])}</b> — qaysi oy? (qarzi bor oylar, yangisidan)", _kb(rows)


def v_scope(s: dict) -> tuple[str, InlineKeyboardMarkup]:
    sid, dems = s["sid"], _scope(s)
    lines = [f"📆 <b>{esc(s['agent']['name'])}</b> — {esc(s['label'])}",
             f"📄 {len(dems)} ta nakladnoy · qarz <b>{debts.money(sum(d['due'] for d in dems))}</b> so'm", ""]
    lines += [f"• №{esc(d['name'])} · {_day(d)} · {debts.money(d['due'])}" for d in dems[:12]]
    if len(dems) > 12:
        lines.append(f"… va yana {len(dems) - 12} ta")
    lines += ["", "Bu davrda nimani yopamiz?"]
    return "\n".join(lines), _kb([
        [(f"✅ Hammasini ({len(dems)} ta)", f"qy:{sid}")],
        [("☑️ Nakladnoylarni o'zim tanlayman", f"ql:{sid}:0")],
        [("💰 Summa bo'yicha (eng eskisidan)", f"qs:{sid}")],
        [("↩️ Orqaga", f"qb:{sid}"), ("❌ Bekor", f"qx:{sid}")]])


def v_list(s: dict, page: int) -> tuple[str, InlineKeyboardMarkup]:
    dems, sid = _scope(s), s["sid"]
    pages = max(1, -(-len(dems) // _PAGE))
    page = max(0, min(page, pages - 1))
    rows = []
    for i in range(page * _PAGE, min(len(dems), (page + 1) * _PAGE)):
        d = dems[i]
        rows.append([(f"{'☑️' if d['id'] in s['sel'] else '⬜'} №{d['name']} · {_day(d)} · {debts.money(d['due'])}", f"qt:{sid}:{i}")])
    nav = []
    if page > 0:
        nav.append(("◀️", f"ql:{sid}:{page - 1}"))
    nav.append((f"{page + 1}/{pages}", f"ql:{sid}:{page}"))
    if page < pages - 1:
        nav.append(("▶️", f"ql:{sid}:{page + 1}"))
    rows.append(nav)
    chosen = [d for d in dems if d["id"] in s["sel"]]
    if chosen:
        rows.append([(f"✅ Tanlanganlarni yopish ({len(chosen)} ta · {debts.money(sum(d['due'] for d in chosen))})", f"qk:{sid}")])
    rows.append([("↩️ Orqaga", f"qv:{sid}" if s.get("scope") is not None else f"qb:{sid}")])
    period = f" ({esc(s['label'])})" if s.get("scope") is not None else ""
    return f"☑️ <b>{esc(s['agent']['name'])}</b>{period} — yopiladigan nakladnoylarni belgilang:", _kb(rows)


def v_confirm(s: dict) -> tuple[str, InlineKeyboardMarkup]:
    alloc, sid = s["alloc"], s["sid"]
    total = sum(p for _, p in alloc)
    lines = [f"🧾 <b>{esc(s['agent']['name'])}</b> — to'lovni tasdiqlang" + (f" ({esc(s['label'])})" if s.get("label") else ""), ""]
    for d, p in alloc[:25]:
        day = d["day"].strftime("%d.%m.%Y") if d["day"] else "?"
        part = f" <i>(qisman, qarz {debts.money(d['due'])})</i>" if p < d["due"] else ""
        lines.append(f"• №{esc(d['name'])} · {day} · {debts.money(p)}{part}")
    if len(alloc) > 25:
        lines.append(f"… va yana {len(alloc) - 25} ta")
    lines += ["", f"📄 {len(alloc)} ta nakladnoy · 💰 Jami: <b>{debts.money(total)}</b> so'm"]
    if not config.DEBT_LIVE:
        lines.append("\n🧪 <b>Sinov rejimi</b> (DEBT_LIVE=0): hujjat yaratilmaydi.")
    return "\n".join(lines), _kb([
        [("💵 Naqd — приходный ордер", f"qp:{sid}:cashin")],
        [("🏦 Bank — входящий платёж", f"qp:{sid}:paymentin")],
        [("🧪 Sinab ko'rish (hujjat yaratilmaydi)", f"qp:{sid}:dry")],
        [("↩️ Orqaga", f"qb:{sid}"), ("❌ Bekor", f"qx:{sid}")]])


# ----------------------------------------------------------------------
# Kirish
# ----------------------------------------------------------------------
async def _search(message: Message, sid: str, text: str) -> None:
    await message.answer("🔎 Qidirilmoqda...")
    try:
        rows = await api.search_counterparty(text.strip()[:80], limit=8)
    except api.MoySkladError as e:
        await message.answer(f"⚠️ MoySklad'dan qidirib bo'lmadi: {esc(str(e))}")
        return
    except Exception as e:                                   # tarmoq/vaqt tugashi va h.k. — indamay qolmaslik uchun
        logger.exception("Qarz: kontragent qidirishda kutilmagan xato")
        await message.answer(f"⚠️ Qidirishda xato: {esc(type(e).__name__)}. Qaytadan yozing.")
        return
    if not rows:
        await message.answer(f"«{esc(text)}» nomli kontragent topilmadi. Boshqacha yozing (nomning bir qismini).")
        return
    s = _Q[sid]
    s["cands"] = rows
    if len(rows) == 1:
        await _open(message, sid, rows[0])
        return
    await message.answer("Qaysi kontragent?", reply_markup=_kb([[(r.get("name", "?"), f"qa:{sid}:{k}")] for k, r in enumerate(rows)]
                                                                 + [[("❌ Bekor", f"qx:{sid}")]]))


async def _open(target: Message, sid: str, agent: dict, edit: bool = False) -> None:
    s = _Q[sid]
    s["agent"] = {"id": agent.get("id") or agent["meta"]["href"].rsplit("/", 1)[-1], "name": agent.get("name", "?"), "meta": agent["meta"]}
    s["sid"] = sid
    _QA.pop(s["user"], None)
    try:
        s["dems"] = await debts.unpaid_demands(s["agent"]["id"])
    except api.MoySkladError as e:
        await target.answer(f"⚠️ Otgruzkalarni o'qib bo'lmadi: {esc(str(e))}")
        return
    except Exception as e:
        logger.exception("Qarz: otgruzkalarni o'qishda kutilmagan xato")
        await target.answer(f"⚠️ Otgruzkalarni o'qishda xato: {esc(type(e).__name__)}. Qaytadan urinib ko'ring.")
        return
    if not s["dems"]:
        _Q.pop(sid, None)
        text = f"🎉 <b>{esc(s['agent']['name'])}</b> — yopilmagan nakladnoy yo'q."
        await (safe_edit(target, text) if edit else target.answer(text))
        return
    text, kb = v_summary(s)
    await (safe_edit(target, text, kb) if edit else target.answer(text, reply_markup=kb))


async def _start(message: Message, user_id: int, query: str = "") -> None:
    sid = _new(user_id)
    if query.strip():
        await _search(message, sid, query)
    else:
        await message.answer("💳 <b>Qarzdorlikni yopish</b>\n\nKontragent nomini yozing (yoki bir qismini):")


@router.message(Command("qarz"))
async def cmd_qarz(message: Message, command: CommandObject):
    await _start(message, message.from_user.id, command.args or "")


@router.callback_query(F.data == "menu:qarz")
async def cb_menu(callback: CallbackQuery):
    await callback.answer()
    await _start(callback.message, callback.from_user.id)


# ----------------------------------------------------------------------
# Tugmalar
# ----------------------------------------------------------------------
async def _gone(callback: CallbackQuery) -> None:
    await callback.answer("Muddati o'tdi, /qarz ni qaytadan boshlang.", show_alert=True)


@router.callback_query(F.data.startswith("qa:"))
async def cb_agent(callback: CallbackQuery):
    _, sid, k = callback.data.split(":")
    s = _sess(callback, sid)
    if not s or not k.isdigit() or int(k) >= len(s["cands"]):
        return await _gone(callback)
    await callback.answer()
    await _open(callback.message, sid, s["cands"][int(k)], edit=True)


def _to_confirm(s: dict, alloc: list[tuple[dict, int]]) -> tuple[str, InlineKeyboardMarkup]:
    s["alloc"] = alloc
    return v_confirm(s)


@router.callback_query(F.data.startswith("qm:"))
async def cb_mode(callback: CallbackQuery):
    _, sid, m = callback.data.split(":")
    s = _sess(callback, sid)
    if not s or not s["agent"]:
        return await _gone(callback)
    _set_scope(s, None, "hammasi" if m == "all" else f"so'nggi {m} oy")
    alloc = debts.select_recent(s["dems"], None if m == "all" else int(m))
    if not alloc:
        await callback.answer("Bu davrda yopilmagan nakladnoy yo'q.", show_alert=True)
        return
    await callback.answer()
    text, kb = _to_confirm(s, alloc)
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("qW:"))
async def cb_weeks(callback: CallbackQuery):
    s = _sess(callback, callback.data.split(":", 1)[1])
    if not s or not s["agent"]:
        return await _gone(callback)
    await callback.answer()
    text, kb = v_weeks(s)
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("qO:"))
async def cb_months(callback: CallbackQuery):
    s = _sess(callback, callback.data.split(":", 1)[1])
    if not s or not s["agent"]:
        return await _gone(callback)
    await callback.answer()
    text, kb = v_months(s)
    await safe_edit(callback.message, text, kb)


async def _show_scope(callback: CallbackQuery, s: dict, dems: list[dict], label: str) -> None:
    if not dems:
        await callback.answer(f"{label}: yopilmagan nakladnoy yo'q.", show_alert=True)
        return
    _set_scope(s, dems, label)
    await callback.answer()
    text, kb = v_scope(s)
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("qw:"))
async def cb_week(callback: CallbackQuery):
    _, sid, key = callback.data.split(":")
    s = _sess(callback, sid)
    if not s or not s["agent"]:
        return await _gone(callback)
    try:
        mon = debts.datetime.strptime(key, "%Y%m%d").date()
    except ValueError:
        return await _gone(callback)
    sun = mon + debts.timedelta(days=6)
    await _show_scope(callback, s, debts.in_range(s["dems"], mon, sun), f"hafta {debts.week_label(mon)}")


@router.callback_query(F.data.startswith("qo:"))
async def cb_month(callback: CallbackQuery):
    _, sid, key = callback.data.split(":")
    s = _sess(callback, sid)
    if not s or not s["agent"] or not (key.isdigit() and len(key) == 6 and 1 <= int(key[4:]) <= 12):
        return await _gone(callback)
    y, m = int(key[:4]), int(key[4:])
    start, end = debts.month_range(y, m)
    await _show_scope(callback, s, debts.in_range(s["dems"], start, end), debts.month_label(y, m))


@router.callback_query(F.data.startswith("qv:"))
async def cb_scope(callback: CallbackQuery):
    s = _sess(callback, callback.data.split(":", 1)[1])
    if not s or not s["agent"] or s.get("scope") is None:
        return await _gone(callback)
    await callback.answer()
    text, kb = v_scope(s)
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("qy:"))
async def cb_scope_all(callback: CallbackQuery):
    s = _sess(callback, callback.data.split(":", 1)[1])
    if not s or not s["agent"] or not _scope(s):
        return await _gone(callback)
    await callback.answer()
    text, kb = _to_confirm(s, [(d, d["due"]) for d in _scope(s)])
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("ql:"))
async def cb_list(callback: CallbackQuery):
    _, sid, p = callback.data.split(":")
    s = _sess(callback, sid)
    if not s or not s["agent"]:
        return await _gone(callback)
    await callback.answer()
    text, kb = v_list(s, int(p))
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("qt:"))
async def cb_toggle(callback: CallbackQuery):
    _, sid, i = callback.data.split(":")
    s = _sess(callback, sid)
    if not s or not i.isdigit() or int(i) >= len(_scope(s)):
        return await _gone(callback)
    d = _scope(s)[int(i)]
    s["sel"] ^= {d["id"]}
    await callback.answer()
    text, kb = v_list(s, int(i) // _PAGE)
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("qk:"))
async def cb_selected(callback: CallbackQuery):
    sid = callback.data.split(":", 1)[1]
    s = _sess(callback, sid)
    if not s:
        return await _gone(callback)
    alloc = [(d, d["due"]) for d in s["dems"] if d["id"] in s["sel"]]
    if not alloc:
        await callback.answer("Hech narsa belgilanmagan.", show_alert=True)
        return
    await callback.answer()
    text, kb = _to_confirm(s, alloc)
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("qs:"))
async def cb_amount(callback: CallbackQuery):
    sid = callback.data.split(":", 1)[1]
    s = _sess(callback, sid)
    if not s or not s["agent"]:
        return await _gone(callback)
    total = sum(d["due"] for d in _scope(s))
    _QA[callback.from_user.id] = {"sid": sid, "stage": "amount", "t": time.time()}
    await callback.answer()
    period = f" ({esc(s['label'])})" if s.get("scope") is not None else ""
    await callback.message.answer(f"💰 Qancha to'lov olindi? Summani yozing (so'mda, masalan <code>5000000</code> yoki <code>5 mln</code>).\n"
                                  f"Qarz{period}: {debts.money(total)}. Eng eski nakladnoydan boshlab yopiladi, oxirgisi qisman bo'lishi mumkin.")


@router.callback_query(F.data.startswith("qb:"))
async def cb_back(callback: CallbackQuery):
    sid = callback.data.split(":", 1)[1]
    s = _sess(callback, sid)
    if not s or not s["agent"]:
        return await _gone(callback)
    s["alloc"] = []
    _set_scope(s, None)
    await callback.answer()
    text, kb = v_summary(s)
    await safe_edit(callback.message, text, kb)


@router.callback_query(F.data.startswith("qx:"))
async def cb_cancel(callback: CallbackQuery):
    sid = callback.data.split(":", 1)[1]
    if _sess(callback, sid):
        _Q.pop(sid, None)
    _QA.pop(callback.from_user.id, None)
    await callback.answer()
    await safe_edit(callback.message, "❌ Bekor qilindi.")


@router.callback_query(F.data.startswith("qp:"))
async def cb_pay(callback: CallbackQuery):
    _, sid, doc = callback.data.split(":")
    s = _sess(callback, sid)
    dry = doc == "dry"
    if not s or not s["alloc"] or (doc not in debts.DOC_TYPES and not dry):
        return await _gone(callback)
    if s["busy"] or s["done"]:
        await callback.answer("⏳ Bajarilmoqda yoki bajarilgan.")
        return
    s["busy"] = True                      # await dan OLDIN — ikkinchi bosish o'tib ketmasin
    await callback.answer("⏳ To'lov rasmiylashtirilmoqda...")
    try:
        res = await debts.pay(s["agent"], s["alloc"], "cashin" if dry else doc, live=False if dry else None)
    except (debts.DebtError, api.MoySkladError) as e:
        s["busy"] = False
        await callback.message.answer(f"❌ To'lov yaratilmadi:\n{esc(str(e))}\n\nQayta urinib ko'rishingiz mumkin (yopilganlari takrorlanmaydi).")
        return
    except Exception as e:
        s["busy"] = False
        logger.exception("Qarzni yopishda kutilmagan xato")
        await callback.message.answer(f"❌ Kutilmagan xato: {esc(str(e))}")
        return
    s["busy"] = False
    skipped = f"\nℹ️ Allaqachon to'langan, o'tkazib yuborildi: {esc(', '.join(res['skipped'][:10]))}" if res["skipped"] else ""
    if not res["live"]:
        await callback.message.answer(f"🧪 <b>Sinov:</b> {res.get('planned', 0)} ta nakladnoy, {debts.money(res['paid'])} so'm yopilar edi — hech narsa yaratilmadi."
                                      + ("" if dry else "\nHaqiqatan yaratish uchun DEBT_LIVE=1 qiling.") + skipped)
        return
    if not res["docs"]:
        _Q.pop(sid, None)
        await safe_edit(callback.message, "ℹ️ Tanlangan nakladnoylar allaqachon to'langan — hech narsa yaratilmadi." + skipped)
        return
    s["done"] = True
    database.log(callback.from_user.id, "debt_paid", {"agent": s["agent"]["name"], "paid": res["paid"], "docs": [d["name"] for d in res["docs"]], "type": doc})
    lines = ["✅ <b>Qarz yopildi</b>", f"🏪 {esc(s['agent']['name'])}", f"💰 {debts.money(res['paid'])} so'm · {sum(d['n'] for d in res['docs'])} ta nakladnoy"]
    lines += [f"🧾 {debts.DOC_TYPES[doc].split(' (')[0]} №{esc(str(d['name']))} — {debts.money(d['sum'])} ({d['n']} ta)" for d in res["docs"]]
    if res["unverified"]:
        lines += ["", "⚠️ <b>Tekshiring:</b> to'lov hujjati yaratildi, lekin bu nakladnoylar hali to'langan ko'rinmayapti: "
                  + esc(", ".join(res["unverified"][:10]))]
    _Q.pop(sid, None)
    await safe_edit(callback.message, "\n".join(lines) + skipped)


@router.message(Command("qarzlar"))
async def cmd_overdue(message: Message):
    """Muddati o'tgan qarzdorlar ro'yxati (haftalik eslatma bilan bir xil)."""
    await message.answer("⏳ Qarzdorlar tekshirilmoqda...")
    try:
        rep = await debt_report.overdue()
    except api.MoySkladError as e:
        await message.answer(f"⚠️ MoySklad'dan o'qib bo'lmadi: {esc(str(e))}")
        return
    await message.answer(debt_report.format_report(rep), reply_markup=debt_report.kb(rep) if rep["agents"] else None)


@router.callback_query(F.data.startswith("qd:"))
async def cb_debtor(callback: CallbackQuery):
    """Eslatma ro'yxatidagi «💳 yopish»: shu kontragent bo'yicha /qarz oqimini ochadi."""
    agent_id = callback.data.split(":", 1)[1]
    await callback.answer()
    try:
        agent = await api._request("GET", f"/entity/counterparty/{agent_id}")
    except api.MoySkladError as e:
        await callback.message.answer(f"⚠️ Kontragentni o'qib bo'lmadi: {esc(str(e))}")
        return
    await _open(callback.message, _new(callback.from_user.id), agent)


# ----------------------------------------------------------------------
# Matnli javoblar: kontragent nomi / summa
# ----------------------------------------------------------------------
class _Awaiting(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        aw = _QA.get(message.from_user.id) if message.from_user else None
        return bool(aw and time.time() - aw["t"] <= _TTL)


def parse_amount(text: str) -> int | None:
    """«5000000», «5 000 000», «5 mln», «2,5 млн», «300 ming» -> tiyin (so'm × 100). Noto'g'ri bo'lsa None."""
    t = (text or "").lower().strip()
    mult = 1_000_000 if re.search(r"млн|mln|million|milyon", t) else 1000 if re.search(r"ming|тыс|\bk\b", t) else 1
    m = re.search(r"\d[\d\s.,]*", t)
    if not m:
        return None
    raw = m.group(0).strip()
    if mult > 1:
        num = float(raw.replace(" ", "").replace(",", "."))
    else:
        num = float(re.sub(r"[\s.,]", "", raw))
    value = int(round(num * mult))
    return value * 100 if value > 0 else None


@router.message(F.text & ~F.text.startswith("/"), _Awaiting())
async def on_text(message: Message):
    aw = _QA.get(message.from_user.id)     # parallel xabar holatni o'chirgan bo'lishi mumkin
    if not aw:
        await message.answer("Muddati o'tdi, /qarz ni qaytadan boshlang.")
        return
    sid = aw["sid"]
    s = _Q.get(sid)
    if not s:
        _QA.pop(message.from_user.id, None)
        await message.answer("Muddati o'tdi, /qarz ni qaytadan boshlang.")
        return
    if aw["stage"] == "search":
        await _search(message, sid, message.text)
        return
    amount = parse_amount(message.text)
    if amount is None:
        await message.answer("Summani raqam bilan yozing (masalan <code>5000000</code>).")
        return
    total = sum(d["due"] for d in _scope(s))
    if amount > total:
        await message.answer(f"Summa tanlangan qarzdan ({debts.money(total)}) katta. Kamroq summa yozing.")
        return
    _QA.pop(message.from_user.id, None)
    text, kb = _to_confirm(s, debts.allocate(_scope(s), amount))
    await message.answer(text, reply_markup=kb)
