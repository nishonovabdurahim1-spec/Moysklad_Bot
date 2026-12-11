"""handlers/quti.py — /quti: «1 quti = nechta dona» ni o'rgatish (zakaz izohidagi «3 quti fanta» avtomatik qo'shilishi uchun).

/quti                       — o'rgatilganlar ro'yxati
/quti Фанта 1.5 = 12        — Фанта 1.5 ning 1 qutisi 12 dona
Tovarning o'zi quti hisobida bo'lsa yoki MoySklad'da «упаковки» kiritilgan bo'lsa, o'rgatish shart emas.
"""
import html
import re
import time

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

import comment_items
import database

from .common import IsAdmin, choice_kb, safe_edit

router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
_PENDING: dict[int, dict] = {}
esc = html.escape
_ARG = re.compile(r"^(?P<name>.+?)\s*=\s*(?P<qty>\d+(?:[.,]\d+)?)\s*$")


def _fmt(x: float) -> str:
    return f"{x:g}"


@router.message(Command("quti"))
async def cmd_quti(message: Message, command: CommandObject):
    arg = (command.args or "").strip()
    if not arg:
        rows = database.box_sizes_all()
        text = "📦 <b>Quti nisbati</b>\nO'rgatish: <code>/quti Фанта 1.5 = 12</code> (1 quti = 12 dona)\n\n" + \
            ("\n".join(f"• {esc(r['name'])} — 1 quti = {_fmt(r['qty'])}" for r in rows[:40]) if rows else "Hali o'rgatilmagan.")
        await message.answer(text)
        return
    m = _ARG.match(arg)
    if not m:
        await message.answer("Shunday yozing: <code>/quti Фанта 1.5 = 12</code>")
        return
    qty = float(m.group("qty").replace(",", "."))
    if not 0 < qty <= 100000:
        await message.answer("Son 0 dan katta bo'lishi kerak.")
        return
    res = await comment_items.match_line({"raw": m.group("name"), "name": m.group("name"), "qty": 1, "unit": ""})
    top = res.get("matches") or []
    if res["status"] == "ok":
        database.box_size_set(top[0]["id"], top[0]["name"], qty)
        await message.answer(f"✅ Eslab qoldim: <b>{esc(top[0]['name'])}</b> — 1 quti = {_fmt(qty)}")
    elif top:
        _PENDING[message.from_user.id] = {"qty": qty, "cands": top, "t": time.time()}
        await message.answer("Qaysi tovar?", reply_markup=choice_kb([(c["name"], f"bq:{k}") for k, c in enumerate(top)]))
    else:
        await message.answer(f"«{esc(m.group('name'))}» bazadan topilmadi. Nomini aniqroq yozing.")


@router.callback_query(F.data.startswith("bq:"))
async def cb_pick(callback: CallbackQuery):
    p = _PENDING.get(callback.from_user.id)
    k = callback.data.split(":", 1)[1]
    if not p or time.time() - p["t"] > 3600 or not k.isdigit() or int(k) >= len(p["cands"]):
        await callback.answer("Muddati o'tdi, buyruqni qaytaring.", show_alert=True)
        return
    c = p["cands"][int(k)]
    database.box_size_set(c["id"], c["name"], p["qty"])
    _PENDING.pop(callback.from_user.id, None)
    await callback.answer("Eslab qoldim ✅")
    await safe_edit(callback.message, f"✅ Eslab qoldim: <b>{esc(c['name'])}</b> — 1 quti = {_fmt(p['qty'])}")
