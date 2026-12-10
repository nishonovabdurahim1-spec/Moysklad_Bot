"""handlers/ai_test.py — /ai_test: AI (Claude/Gemini) ulanishini va rasm qabul qilishini tekshiradi. Faqat adminlar."""
import html

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

import ai
from .common import IsAdmin

router = Router()


@router.message(Command("ai_test"), IsAdmin())
async def cmd_ai_test(message: Message):
    await message.answer("⏳ AI ulanishi tekshirilmoqda...")
    try:
        info = await ai.ping()
    except ai.AIError as e:
        await message.answer(f"❌ {html.escape(str(e))}\nBatafsil sabab Render → Logs'da.")
    else:
        await message.answer(f"✅ {html.escape(info)}")
