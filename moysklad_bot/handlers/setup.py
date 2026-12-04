"""
handlers/setup.py — /setup buyrug'i.
Standart tashkilot va omborni tugmalar orqali tanlash (handlers/chooser.py bilan).
"""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from .common import IsAdmin
from .chooser import build_setup_view

router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


@router.message(Command("setup"))
async def cmd_setup(message: Message):
    text, kb = await build_setup_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "menu:setup")
async def cb_setup(callback: CallbackQuery):
    await callback.answer()
    text, kb = await build_setup_view(callback.from_user.id)
    await callback.message.answer(text, reply_markup=kb)
