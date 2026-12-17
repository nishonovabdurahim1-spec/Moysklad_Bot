"""handlers/salesdoc.py — /salesdoc: MoySklad qoldig'ini Sales Doctor bilan solishtirish va (ruxsat bo'lsa) yozish.
Faqat adminlar. SALESDOC_MODE=off — faqat ko'rsatadi; manual yoki auto — «Yuborish» tugmasi ham chiqadi."""
import html
from datetime import date, timedelta

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import config
import moysklad_api as api
import salesdoc_api as sd
import salesdoc_daily
import salesdoc_sync
from .common import IsAdmin

router = Router()
CB_SEND = "sdsync:send"


def _kb(plan) -> InlineKeyboardMarkup | None:
    if config.SALESDOC_MODE not in ("manual", "auto") or plan.blocked or not plan.change_count:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=f"📤 Sales Doctor'ga yozish ({plan.change_count} ta)", callback_data=CB_SEND)]])


def _setup_text() -> str:
    return ("⚙️ Sales Doctor ulanmagan. Render → Environment ga qo'shing:\n"
            "<code>SALESDOC_URL</code> = https://mondo.salesdoc.io\n"
            "<code>SALESDOC_LOGIN</code>, <code>SALESDOC_PASSWORD</code> — bot uchun alohida API foydalanuvchisi.")


@router.message(Command("salesdoc"), IsAdmin())
async def cmd_salesdoc(message: Message):
    if not sd.configured():
        await message.answer(_setup_text())
        return
    await message.answer("⏳ Sales Doctor va MoySklad qoldig'i solishtirilmoqda...")
    try:
        plan = await salesdoc_sync.build_plan()
    except (sd.SalesDocError, api.MoySkladError) as e:
        await message.answer(f"⚠️ O'qib bo'lmadi: {html.escape(str(e))}")
        return
    text = salesdoc_sync.format_plan(plan)
    if config.SALESDOC_MODE == "off":
        text += "\n\nℹ️ Rejim: faqat ko'rish (SALESDOC_MODE=off). Hech narsa yozilmadi."
    elif config.SALESDOC_MODE == "auto":
        text += f"\n\n🔁 Avtomatik: har {config.SALESDOC_EVERY} daqiqada yoziladi."
    await message.answer(text, reply_markup=_kb(plan))


@router.callback_query(F.data == CB_SEND, IsAdmin())
async def cb_send(cb: CallbackQuery):
    if config.SALESDOC_MODE not in ("manual", "auto"):
        await cb.answer("Yozish o'chiq (SALESDOC_MODE=off)", show_alert=True)
        return
    await cb.answer("Yuborilmoqda...")
    await cb.message.edit_reply_markup(reply_markup=None)
    try:
        plan = await salesdoc_sync.build_plan()          # qoldiq o'zgargan bo'lishi mumkin — qaytadan o'qiymiz
        sent = await salesdoc_sync.apply_plan(plan)
    except (sd.SalesDocError, api.MoySkladError) as e:
        await cb.message.answer(f"⚠️ Yozilmadi: {html.escape(str(e))}")
        return
    await cb.message.answer(f"✅ Sales Doctor'da {sent} ta tovar qoldig'i yangilandi.")


# --- /salesdoc_kun: kunlik otgruzka ko'rinishi (hech narsa yozmaydi) ---------------------------------------------
def _day_arg(text: str | None) -> date | None:
    arg = (text or "").split(maxsplit=1)[1].strip().lower() if len((text or "").split()) > 1 else ""
    if not arg or arg in ("bugun", "today"):
        return salesdoc_daily.today()
    if arg in ("kecha", "yesterday"):
        return salesdoc_daily.today() - timedelta(days=1)
    try:
        return date.fromisoformat(arg)
    except ValueError:
        return None


@router.message(Command("salesdoc_kun"), IsAdmin())
async def cmd_salesdoc_kun(message: Message):
    """Sales Doctor'da chiqib ketgan tovarlardan shu kun yoziladigan otgruzka qanday bo'lishini ko'rsatadi. Yozmaydi."""
    if not sd.configured():
        await message.answer(_setup_text())
        return
    day = _day_arg(message.text)
    if day is None:
        await message.answer("Sana: <code>/salesdoc_kun</code>, <code>/salesdoc_kun kecha</code> yoki "
                             "<code>/salesdoc_kun 2026-12-17</code>")
        return
    await message.answer("⏳ Sales Doctor buyurtmalari o'qilmoqda...")
    try:
        plan = await salesdoc_daily.make_plan(day)
    except (sd.SalesDocError, api.MoySkladError) as e:
        hint = ""
        if getattr(e, "code", None) == 403:
            hint = ("\nSales Doctor bu so'rovga ruxsat bermadi (403). Sales Doctor qo'llab-quvvatlashidan bot foydalanuvchisiga "
                    "API v2 da login va getOrder amallarini ochib berishni so'rang.")
        await message.answer(f"⚠️ O'qib bo'lmadi: {html.escape(str(e))}{hint}")
        return
    mode = config.SALESDOC_DAILY_MODE
    tail = {"on": f"🔁 Har kuni {config.SALESDOC_DAILY_AT} da avtomatik yoziladi.",
            "preview": f"ℹ️ Har kuni {config.SALESDOC_DAILY_AT} da faqat shu ko'rinish yuboriladi (yozilmaydi)."}.get(
        mode, "ℹ️ Avtomatik yozish o'chiq (SALESDOC_DAILY_MODE=off).")
    await message.answer(salesdoc_daily.format_plan(plan) + "\n\nBu faqat ko'rinish, hech narsa yozilmadi.\n" + tail)
