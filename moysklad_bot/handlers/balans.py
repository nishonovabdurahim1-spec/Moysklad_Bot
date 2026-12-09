"""handlers/balans.py — /balans (hozir ishga tushirish) va /balans_sinov (hujjat yaratmasdan ko'rish). Faqat adminlar."""
import html

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

import balance
import moysklad_api as api
from .common import IsAdmin

router = Router()


async def _run(message: Message, live: bool | None) -> None:
    await message.answer("⏳ Ostatka tekshirilmoqda...")
    try:
        await message.answer(await balance.run(live=live))
    except (balance.BalanceError, api.MoySkladError) as e:
        await message.answer(f"⚠️ {html.escape(str(e))}")


@router.message(Command("balans"), IsAdmin())
async def cmd_balans(message: Message):
    """BALANCE_LIVE sozlamasiga qarab: sinov yoki haqiqiy Перемещение."""
    await _run(message, None)


@router.message(Command("balans_sinov"), IsAdmin())
async def cmd_balans_sinov(message: Message):
    """Hech qachon hujjat yaratmaydi — faqat nima qilishini ko'rsatadi."""
    await _run(message, False)
