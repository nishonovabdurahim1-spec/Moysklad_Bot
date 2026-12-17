"""handlers/vanna.py — /vannalar: kafelardagi vannalar soni (faqat adminlar). Kiritish Ilova'ning «Vanna» bo'limida."""
import html

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

import moysklad_api as api
import tg_text
import vanna

from .common import IsAdmin

router = Router()
router.message.filter(IsAdmin())


@router.message(Command("vannalar"))
async def cmd_vannalar(message: Message):
    await message.answer("⏳ Otgruzkalar o'qilmoqda...")
    try:
        ov = await vanna.run_overview(refresh=True)
    except api.MoySkladError as e:
        await message.answer(f"⚠️ MoySklad'dan o'qib bo'lmadi: {html.escape(str(e))}")
        return
    for part in tg_text.split(vanna.format_overview(ov)):
        await message.answer(part)
