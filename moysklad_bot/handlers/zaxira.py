"""handlers/zaxira.py — /zaxira (bazani hozir yuborish) va /tiklash (zaxira faylidan tiklash). Faqat adminlar."""
import logging
import time

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, Message

import backup

from .common import IsAdmin, esc

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_PENDING: dict[int, dict] = {}          # admin -> {"file_id": ..., "t": ...}
_TTL = 10 * 60
MAX_SIZE = 19 * 1024 * 1024             # Telegram bot yuklab olish chegarasi ~20 MB


@router.message(Command("zaxira"))
async def cmd_zaxira(message: Message, bot: Bot):
    n = await backup.send_to_admins(bot)
    if not n:
        await message.answer("⚠️ Zaxirani yuborib bo'lmadi. Render loglarini tekshiring.")


def _doc_of(message: Message):
    """Buyruq yozilgan xabarning o'zidagi fayl yoki u javob bergan xabardagi fayl."""
    if message.document:
        return message.document
    rep = message.reply_to_message
    return rep.document if rep and rep.document else None


async def _ask(message: Message):
    doc = _doc_of(message)
    if not doc:
        await message.answer("Zaxira fayliga (💾 bot_….db.gz) <b>javob qilib</b> /tiklash deb yozing "
                             "yoki faylni /tiklash izohi bilan yuboring.")
        return
    if (doc.file_size or 0) > MAX_SIZE:
        await message.answer("⚠️ Fayl juda katta (20 MB dan oshiq).")
        return
    _PENDING[message.from_user.id] = {"file_id": doc.file_id, "t": time.time()}
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Ha, tiklash", callback_data="bk:yes"),
        InlineKeyboardButton(text="❌ Bekor", callback_data="bk:no")]])
    await message.answer(f"♻️ <b>{esc(doc.file_name or 'zaxira')}</b> dan tiklansinmi?\n\n"
                         "Hozirgi baza (viloyat lug'ati, filiallar, standartlar va h.k.) shu fayldagisi bilan <b>almashtiriladi</b>.",
                         reply_markup=kb)


@router.message(Command("tiklash"))
async def cmd_tiklash(message: Message):
    await _ask(message)


@router.message(F.document, F.caption.regexp(r"^/tiklash\b"))
async def doc_tiklash(message: Message):
    await _ask(message)


@router.callback_query(F.data == "bk:no")
async def cb_no(callback: CallbackQuery):
    _PENDING.pop(callback.from_user.id, None)
    await callback.message.edit_text("Bekor qilindi.")
    await callback.answer()


@router.callback_query(F.data == "bk:yes")
async def cb_yes(callback: CallbackQuery, bot: Bot):
    p = _PENDING.pop(callback.from_user.id, None)
    if not p or time.time() - p["t"] > _TTL:
        await callback.message.edit_text("Muddati o'tdi. /tiklash ni qaytadan yozing.")
        await callback.answer()
        return
    await callback.answer("Tiklanmoqda…")
    try:
        buf = await bot.download(p["file_id"])
        res = backup.restore_bytes(buf.read())
    except backup.BackupError as e:
        await callback.message.edit_text(f"⚠️ {esc(e)}")
        return
    except Exception:
        logger.exception("Tiklashda xato")
        await callback.message.edit_text("⚠️ Tiklab bo'lmadi (kutilmagan xato). Render loglarini tekshiring.")
        return
    names = {"vil_items": "viloyat tovarlari", "vil_branches": "filiallar", "standards": "standartlar", "comment_aliases": "izoh lug'ati"}
    lines = [f"• {names.get(k, k)}: {v}" for k, v in res["rows"].items()]
    await callback.message.edit_text("✅ Baza tiklandi.\n" + "\n".join(lines))
