"""handlers/resplit.py — /ajrat: eski nakladnoylarni 6 oylik tovar bo'yicha ajratish (avval ko'rib chiqish, keyin tasdiq). Qoidalar: resplit.py."""
import asyncio
import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import moysklad_api as api
import resplit as rs

from .common import IsAdmin

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_PLANS: dict[int, dict] = {}                 # chat_id -> {"split": [...], "restate": [...]} (tasdiqdan oldin ko'rib chiqilgan)
_LOCK = asyncio.Lock()


async def _answer_long(message: Message, text: str, kb=None) -> None:
    while len(text) > 3900:
        cut = text.rfind("\n", 0, 3900)
        await message.answer(text[:cut])
        text = text[cut + 1:]
    await message.answer(text, reply_markup=kb)


@router.message(Command("ajrat"))
async def cmd_ajrat(message: Message, command: CommandObject):
    if not (command.args or "").strip():
        await message.answer("📦 <b>Птичье молоко / Пробиотик tovarini alohida nakladnoyga ajratish</b> (eski nakladnoylar uchun)\n\n"
                             "<code>/ajrat Межик сити 01.10.2026 15.12.2026</code>\n\n"
                             "Avval ro'yxat ko'rsatiladi, tasdiqlasangiz ajratiladi. Sanalar berilmasa — oxirgi 6 oy.")
        return
    try:
        name, start, end = rs.parse_args(command.args)
        await message.answer("🔎 Nakladnoylar tekshirilmoqda...")
        async with _LOCK:
            agent = await rs.find_agent(name)
            plan = await rs.build_plan(agent, start, end)
    except (rs.ResplitError, api.MoySkladError) as e:
        await message.answer(f"❌ {e}")
        return
    ids = [p["id"] for p in plan if p["kind"] == "split"]
    re_ids = [p["id"] for p in plan if p.get("restate")]
    _PLANS[message.chat.id] = {"split": ids, "restate": re_ids}
    kb = None
    if ids or re_ids:
        b = InlineKeyboardBuilder()
        b.button(text=f"✅ Bajarish ({len(ids) + len(re_ids)} ta)", callback_data="rs:go")
        b.button(text="❌ Bekor", callback_data="rs:no")
        b.adjust(1)
        kb = b.as_markup()
    await _answer_long(message, rs.format_plan(agent.get("name", name), start, end, plan), kb)


@router.callback_query(F.data == "rs:no")
async def cb_no(call: CallbackQuery):
    _PLANS.pop(call.message.chat.id, None)
    await call.answer("Bekor qilindi")
    await call.message.edit_reply_markup(reply_markup=None)


@router.callback_query(F.data == "rs:go")
async def cb_go(call: CallbackQuery):
    job = _PLANS.pop(call.message.chat.id, None)
    if isinstance(job, list):
        job = {"split": job, "restate": []}
    ids, re_ids = (job or {}).get("split", []), (job or {}).get("restate", [])
    if not ids and not re_ids:
        await call.answer("Ro'yxat eskirgan — /ajrat ni qayta yuboring", show_alert=True)
        return
    await call.answer("Ishlanmoqda...")
    await call.message.edit_reply_markup(reply_markup=None)         # ikki marta bosilmasin
    await call.message.answer(f"⏳ {len(ids) + len(re_ids)} ta nakladnoy ishlanmoqda, biroz kuting...")
    async with _LOCK:
        try:
            results = await rs.apply(ids, re_ids)
        except (rs.ResplitError, api.MoySkladError) as e:
            await call.message.answer(f"❌ {e}")
            return
    await _answer_long(call.message, rs.format_result(results))
