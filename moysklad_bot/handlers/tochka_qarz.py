"""handlers/tochka_qarz.py — /tochka_qarz: «Точка» holatidagi nakladnoylar qarzini bitta tugma bilan yopish.

  1. /tochka_qarz -> bot «Точка» holatidagi to'lanmagan nakladnoylarni topadi: jami soni, summasi, tochkalar bo'yicha;
  2. «Hammasini yopish» yoki bitta tochkani tanlaysiz -> yana bir bor tasdiqlaysiz (nechta Приходный ордер, qancha summa);
  3. bot har tochka uchun Приходный ордер yaratadi (har nakladnoyga qolgan qarzi bog'lanadi) va natijani tekshiradi;
  4. xato qilingan bo'lsa «↩️ Qaytarish» — yaratilgan hujjatlar o'chiriladi.
«Не оплачено» va boshqa holatdagi nakladnoylarga tegilmaydi.
"""
import html
import logging
import time
import uuid

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import database
import debts
import moysklad_api as api
import tochka_debts as td

from .common import IsAdmin, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_S: dict[str, dict] = {}            # sid -> seans
_TTL = 6 * 3600
_PAGE = 8
esc = html.escape
money = debts.money


def _kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for row in rows:
        kb.row(*[InlineKeyboardButton(text=t, callback_data=d) for t, d in row])
    return kb.as_markup()


def _purge() -> None:
    now = time.time()
    for k in [k for k, s in _S.items() if now - s["created"] > _TTL]:
        del _S[k]


def _sess(cb: CallbackQuery, sid: str) -> dict | None:
    s = _S.get(sid)
    return s if s and s["user"] == cb.from_user.id else None


async def _gone(cb: CallbackQuery) -> None:
    await cb.answer("Seans eskirgan. /tochka_qarz ni qaytadan bosing.", show_alert=True)


def _name(s: dict, href: str) -> str:
    return s["names"].get(href, "?")


def v_summary(s: dict) -> tuple[str, InlineKeyboardMarkup | None]:
    dems = s["dems"]
    if not dems:
        return f"✅ «{td.STATE_NAME}» holatidagi to'lanmagan nakladnoy yo'q.", None
    total = sum(d["due"] for d in dems)
    groups = td.by_agent(dems)
    lines = [f"📋 <b>«{td.STATE_NAME}» holatidagi to'lanmagan nakladnoylar</b>",
             f"Jami: <b>{len(dems)} ta</b> · <b>{money(total)} so'm</b> · {len(groups)} ta tochka", ""]
    for href, n, sm in groups[:15]:
        lines.append(f"🏪 {esc(_name(s, href))} — {n} ta · {money(sm)}")
    if len(groups) > 15:
        lines.append(f"… yana {len(groups) - 15} ta tochka")
    lines += ["", "Yopilganda har tochka bo'yicha <b>Приходный ордер</b> yaratiladi, har nakladnoyga qolgan qarzi bog'lanadi. "
              "«Не оплачено» holatidagilarga tegilmaydi."]
    sid = s["sid"]
    return "\n".join(lines), _kb([[(f"✅ Hammasini yopish ({len(dems)} ta)", f"tqa:{sid}")],
                                  [("🏪 Bitta tochkani tanlash", f"tql:{sid}:0")],
                                  [("❌ Bekor", f"tqx:{sid}")]])


def v_list(s: dict, page: int) -> tuple[str, InlineKeyboardMarkup]:
    groups = td.by_agent(s["dems"])
    pages = max(1, (len(groups) + _PAGE - 1) // _PAGE)
    page = max(0, min(page, pages - 1))
    rows = [[(f"{_name(s, h)[:28]} — {n} ta · {money(sm)}", f"tqg:{s['sid']}:{page * _PAGE + i}")]
            for i, (h, n, sm) in enumerate(groups[page * _PAGE:(page + 1) * _PAGE])]
    nav = []
    if page > 0:
        nav.append(("⬅️", f"tql:{s['sid']}:{page - 1}"))
    if page < pages - 1:
        nav.append(("➡️", f"tql:{s['sid']}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([("🔙 Orqaga", f"tqb:{s['sid']}")])
    return f"🏪 Qaysi tochkani yopamiz? ({page + 1}/{pages})", _kb(rows)


def v_confirm(s: dict) -> tuple[str, InlineKeyboardMarkup]:
    sel = s["sel"]
    n_docs = len(td.plan_docs(sel))
    agents = {d["agent"] for d in sel}
    who = esc(_name(s, next(iter(agents)))) if len(agents) == 1 else f"{len(agents)} ta tochka"
    text = (f"⚠️ <b>Tasdiqlang</b>\n\n🏪 {who}\n🧾 {len(sel)} ta nakladnoy («{td.STATE_NAME}»)\n"
            f"💰 {money(sum(d['due'] for d in sel))} so'm\n\n"
            f"MoySklad'da <b>{n_docs} ta Приходный ордер</b> yaratiladi (bugungi sana bilan). Kassaga kirim sifatida ko'rinadi.")
    return text, _kb([[("✅ Ha, yopish", f"tqp:{s['sid']}")], [("🔙 Orqaga", f"tqb:{s['sid']}")]])


@router.message(Command("tochka_qarz", "tochkaqarz"))
async def cmd_tochka_qarz(message: Message):
    _purge()
    wait = await message.answer(f"⏳ «{td.STATE_NAME}» holatidagi nakladnoylar tekshirilmoqda...")
    try:
        dems = await td.unpaid()
        names = await td.agent_names(dems)
    except (td.TochkaDebtError, api.MoySkladError) as e:
        await safe_edit(wait, f"⚠️ MoySklad'dan o'qib bo'lmadi: {esc(str(e))}")
        return
    sid = uuid.uuid4().hex[:8]
    _S[sid] = {"sid": sid, "user": message.from_user.id, "created": time.time(), "dems": dems, "names": names,
               "sel": [], "busy": False, "done": False, "docs": []}
    text, kb = v_summary(_S[sid])
    await safe_edit(wait, text, kb)


@router.callback_query(F.data.startswith("tqa:"))
async def cb_all(cb: CallbackQuery):
    s = _sess(cb, cb.data.split(":")[1])
    if not s or s["done"]:
        return await _gone(cb)
    s["sel"] = list(s["dems"])
    await cb.answer()
    await safe_edit(cb.message, *v_confirm(s))


@router.callback_query(F.data.startswith("tql:"))
async def cb_list(cb: CallbackQuery):
    _, sid, page = cb.data.split(":")
    s = _sess(cb, sid)
    if not s or s["done"]:
        return await _gone(cb)
    await cb.answer()
    await safe_edit(cb.message, *v_list(s, int(page)))


@router.callback_query(F.data.startswith("tqg:"))
async def cb_pick(cb: CallbackQuery):
    _, sid, i = cb.data.split(":")
    s = _sess(cb, sid)
    groups = td.by_agent(s["dems"]) if s else []
    if not s or s["done"] or int(i) >= len(groups):
        return await _gone(cb)
    href = groups[int(i)][0]
    s["sel"] = [d for d in s["dems"] if d["agent"] == href]
    await cb.answer()
    await safe_edit(cb.message, *v_confirm(s))


@router.callback_query(F.data.startswith("tqb:"))
async def cb_back(cb: CallbackQuery):
    s = _sess(cb, cb.data.split(":")[1])
    if not s or s["done"]:
        return await _gone(cb)
    s["sel"] = []
    await cb.answer()
    await safe_edit(cb.message, *v_summary(s))


@router.callback_query(F.data.startswith("tqx:"))
async def cb_cancel(cb: CallbackQuery):
    _S.pop(cb.data.split(":")[1], None)
    await cb.answer()
    await safe_edit(cb.message, "❌ Bekor qilindi. Hech narsa yaratilmadi.")


def _undo_kb(sid: str) -> InlineKeyboardMarkup:
    return _kb([[("↩️ Qaytarish (hujjatlarni o'chirish)", f"tqu:{sid}")]])


@router.callback_query(F.data.startswith("tqp:"))
async def cb_pay(cb: CallbackQuery):
    sid = cb.data.split(":")[1]
    s = _sess(cb, sid)
    if not s or not s["sel"]:
        return await _gone(cb)
    if s["busy"] or s["done"]:
        await cb.answer("⏳ Bajarilmoqda yoki bajarilgan.")
        return
    s["busy"] = True                                    # await dan OLDIN — ikkinchi bosish o'tib ketmasin
    await cb.answer("⏳ Yopilmoqda...")
    await safe_edit(cb.message, "⏳ Приходный ордер'lar yaratilmoqda...")

    async def progress(done: int, total: int) -> None:
        if done == total or done % 5 == 0:
            await safe_edit(cb.message, f"⏳ Приходный ордер'lar yaratilmoqda... {done}/{total}")

    try:
        res = await td.pay(s["sel"], tag=sid, on_progress=progress)
    except td.PartialError as e:
        s["busy"], s["done"], s["docs"] = False, True, e.docs
        database.log(cb.from_user.id, "tochka_debt_partial", {"docs": [d["name"] for d in e.docs], "error": str(e)})
        await safe_edit(cb.message, f"⚠️ {esc(str(e))}\n\nQolganini yopish uchun /tochka_qarz ni qayta bosing "
                                    "(yopilganlari takrorlanmaydi) yoki yaratilganlarni qaytaring.", _undo_kb(sid))
        return
    except (td.TochkaDebtError, api.MoySkladError) as e:
        s["busy"] = False
        await safe_edit(cb.message, f"❌ Hech narsa yaratilmadi:\n{esc(str(e))}\n\n/tochka_qarz ni qayta bosib ko'ring.")
        return
    except Exception as e:
        s["busy"] = False
        logger.exception("Tochka qarzini yopishda kutilmagan xato")
        await safe_edit(cb.message, f"❌ Kutilmagan xato: {esc(str(e))}")
        return
    s["busy"] = False
    skipped = (f"\nℹ️ Allaqachon to'langan yoki holati o'zgargan, o'tkazib yuborildi: {len(res['skipped'])} ta"
               if res["skipped"] else "")
    if not res["live"]:
        await safe_edit(cb.message, f"🧪 <b>Sinov rejimi (DEBT_LIVE=0):</b> {res['count']} ta nakladnoy, {money(res['paid'])} so'm, "
                                    f"{res['planned']} ta Приходный ордер yaratilar edi — hech narsa yaratilmadi." + skipped)
        return
    if not res["docs"]:
        _S.pop(sid, None)
        await safe_edit(cb.message, "ℹ️ Tanlangan nakladnoylar allaqachon to'langan — hech narsa yaratilmadi." + skipped)
        return
    s["done"], s["docs"] = True, res["docs"]
    database.log(cb.from_user.id, "tochka_debt_paid", {"paid": res["paid"], "count": res["count"],
                                                       "docs": [d["name"] for d in res["docs"]], "tag": sid})
    lines = ["✅ <b>«Точка» qarzi yopildi</b>",
             f"💰 {money(res['paid'])} so'm · {res['count']} ta nakladnoy · {len(res['docs'])} ta Приходный ордер"]
    lines += [f"🧾 №{esc(str(d['name']))} — {money(d['sum'])} ({d['n']} ta)" for d in res["docs"][:10]]
    if len(res["docs"]) > 10:
        lines.append(f"… yana {len(res['docs']) - 10} ta hujjat")
    if res["unverified"]:
        lines += ["", "⚠️ <b>Tekshiring:</b> hujjat yaratildi, lekin bular hali to'langan ko'rinmayapti: "
                  + esc(", ".join(res["unverified"][:10]))]
    await safe_edit(cb.message, "\n".join(lines) + skipped, _undo_kb(sid))


@router.callback_query(F.data.startswith("tqu:"))
async def cb_undo_ask(cb: CallbackQuery):
    sid = cb.data.split(":")[1]
    s = _sess(cb, sid)
    if not s or not s["docs"]:
        await cb.answer("Qaytarib bo'lmaydi: seans eskirgan (bot qayta ishga tushgan bo'lishi mumkin). "
                        "Hujjatlarni MoySklad'da qo'lda o'chiring.", show_alert=True)
        return
    await cb.answer()
    await cb.message.answer(f"↩️ {len(s['docs'])} ta Приходный ордер o'chirilsinmi? Nakladnoylar yana to'lanmagan bo'lib qoladi.",
                            reply_markup=_kb([[("🗑 Ha, o'chirish", f"tqv:{sid}")], [("Yo'q", f"tqn:{sid}")]]))


@router.callback_query(F.data.startswith("tqn:"))
async def cb_undo_no(cb: CallbackQuery):
    await cb.answer()
    await safe_edit(cb.message, "Hujjatlar joyida qoldi.")


@router.callback_query(F.data.startswith("tqv:"))
async def cb_undo(cb: CallbackQuery):
    sid = cb.data.split(":")[1]
    s = _sess(cb, sid)
    if not s or not s["docs"] or s["busy"]:
        return await _gone(cb)
    s["busy"] = True
    await cb.answer("⏳ O'chirilmoqda...")
    ok, failed = await td.undo(s["docs"])
    s["busy"] = False
    database.log(cb.from_user.id, "tochka_debt_undo", {"deleted": ok, "failed": failed, "tag": sid})
    if failed:
        s["docs"] = [d for d in s["docs"] if str(d.get("name")) in failed]
        await safe_edit(cb.message, f"⚠️ {ok} ta o'chirildi, {len(failed)} tasini o'chirib bo'lmadi: {esc(', '.join(failed[:10]))}",
                        _kb([[("🔁 Qayta urinish", f"tqv:{sid}")]]))
        return
    _S.pop(sid, None)
    await safe_edit(cb.message, f"↩️ {ok} ta Приходный ордер o'chirildi. Nakladnoylar avvalgi holatiga qaytdi.")
