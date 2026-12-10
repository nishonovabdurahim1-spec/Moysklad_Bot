"""handlers/ai_test.py — /ai_test: har bir sozlangan AI provayderini (Claude / Gemini / OpenAI-mos) rasm bilan sinaydi. Faqat adminlar."""
import html

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

import ai
import config
from .common import IsAdmin

router = Router()


@router.message(Command("ai_test"), IsAdmin())
async def cmd_ai_test(message: Message):
    configured = config.ai_configured()
    if not configured:
        names = ", ".join(config.AI_KEY_ENV.values())
        await message.answer(f"❌ Hech qaysi AI kaliti sozlanmagan. Render → Environment'ga bittasini qo'shing: {names}.")
        return
    await message.answer("⏳ AI ulanishi tekshirilmoqda...")
    main, chain = config.ai_provider(), config.ai_chain()
    lines = []
    for prov in configured:
        role = "asosiy" if prov == main else ("zaxira" if prov in chain else "ishlatilmaydi")
        try:
            info = await ai.ping(prov)
            lines.append(f"✅ [{role}] {html.escape(info)}")
        except ai.AIError as e:
            lines.append(f"❌ [{role}] {html.escape(ai.label(prov))}: {html.escape(str(e))}")
    if main not in configured:
        lines.append(f"⚠️ Asosiy provayder ({main}) uchun kalit yo'q: {config.AI_KEY_ENV[main]}.")
    tail = "" if len(chain) > 1 else "\nZaxira o'chiq. Yoqish: AI_FALLBACK=auto"
    await message.answer("\n".join(lines) + tail + "\nBatafsil sabab Render → Logs'da.")
