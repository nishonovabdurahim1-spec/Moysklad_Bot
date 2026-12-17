"""handlers/kamqoldi.py — /kamqoldi: kam qolgan va tugagan tovarlar ro'yxati (kunlik eslatma bilan bir xil). Faqat adminlar."""
import html

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

import moysklad_api as api
import stock_alert
import tg_text
from .common import IsAdmin

router = Router()


@router.message(Command("kamqoldi"), IsAdmin())
async def cmd_low_stock(message: Message):
    await message.answer("⏳ Qoldiq tekshirilmoqda...")
    try:
        rep = await stock_alert.collect()
    except api.MoySkladError as e:
        await message.answer(f"⚠️ MoySklad'dan o'qib bo'lmadi: {html.escape(str(e))}")
        return
    parts = tg_text.split(stock_alert.format_report(rep))       # hamma tovar, kerak bo'lsa bir necha xabarda
    for i, part in enumerate(parts):
        await message.answer(part, reply_markup=stock_alert.kb() if i == len(parts) - 1 else None)
