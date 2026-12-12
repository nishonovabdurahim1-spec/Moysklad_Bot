"""handlers/chain.py — zanjir (Excel) zakazlari: fayl yuborilsa zakaz ochiladi va otgruzka qilinadi.

Mantiq chain_orders.py da (aiogram'siz); bu yerda faqat Telegram: fayl qabul qilish, natija xabari, «🔁 Qayta urinish».
"""
import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import chain_orders
import database
from database import log
from .common import IsAdmin, esc, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_MAX_BYTES = 5_000_000


class IsExcelDoc(BaseFilter):
    """Hujjat .xls / .xlsx bo'lsa."""
    async def __call__(self, message: Message) -> bool:
        doc = message.document
        return bool(doc and (doc.file_name or "").lower().endswith((".xls", ".xlsx")))


class IsZipDoc(BaseFilter):
    """Hujjat .zip bo'lsa (ichida ko'p Excel zakaz)."""
    async def __call__(self, message: Message) -> bool:
        doc = message.document
        return bool(doc and (doc.file_name or "").lower().endswith(".zip"))


def _chunks(text: str, limit: int = 3800) -> list[str]:
    """Telegram 4096 belgi chegarasi: uzun xabarni qatorlar bo'yicha bo'ladi."""
    out, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    return out + ([cur] if cur else [])


def _kb(res: chain_orders.Result):
    if res.status not in chain_orders.RETRYABLE:
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text="🔁 Qayta urinish", callback_data=f"chn:r:{res.order_no}")
    return kb.as_markup()


def _status_kb(rows: list[dict]):
    if not any(r["status"] in chain_orders.RETRYABLE for r in rows):
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text="🔁 Hammasini qayta urinish", callback_data="chn:all")
    return kb.as_markup()


async def _show_status(message: Message) -> None:
    rows = database.chain_orders_list(limit=40)
    await message.answer(chain_orders.format_status(rows), reply_markup=_status_kb(rows))


@router.message(F.document, IsExcelDoc())
async def on_excel_order(message: Message, bot: Bot):
    """Zanjirdan kelgan Excel zakaz -> kontragent -> narx -> zakaz -> otgruzka."""
    doc = message.document
    if (doc.file_size or 0) > _MAX_BYTES:
        await message.answer("⚠️ Fayl juda katta (5 MB dan kichik bo'lishi kerak).")
        return
    try:
        await bot.send_chat_action(message.chat.id, "typing")
        file = await bot.get_file(doc.file_id)
        buf = await bot.download_file(file.file_path)
        data = buf.read()
    except Exception as e:
        logger.exception("Excel faylni yuklab bo'lmadi")
        await message.answer(f"⚠️ Faylni yuklab bo'lmadi: {esc(e)}")
        return
    try:
        order = chain_orders.parse(data)
    except chain_orders.ChainParseError as e:
        await message.answer(f"⚠️ «{esc(doc.file_name)}»: {esc(e)}")
        return
    log(message.from_user.id, "chain_file", {"order_no": order.order_no, "store": order.store, "items": len(order.items)})
    res = await chain_orders.import_order(order)
    log(message.from_user.id, "chain_result", {"order_no": order.order_no, "status": res.status})
    await message.answer(chain_orders.format_result(res), reply_markup=_kb(res))


@router.message(F.document, IsZipDoc())
async def on_zip_orders(message: Message, bot: Bot):
    """ZIP ichidagi hamma Excel zakazlar: ketma-ket qayta ishlanadi, oxirida bitta umumiy xabar."""
    doc = message.document
    if (doc.file_size or 0) > chain_orders.ZIP_MAX_TOTAL_BYTES:
        await message.answer("⚠️ ZIP juda katta (50 MB dan kichik bo'lishi kerak).")
        return
    try:
        await bot.send_chat_action(message.chat.id, "typing")
        file = await bot.get_file(doc.file_id)
        buf = await bot.download_file(file.file_path)
        files, skipped = chain_orders.extract_excel_files(buf.read())
    except chain_orders.ChainParseError as e:
        await message.answer(f"⚠️ «{esc(doc.file_name)}»: {esc(e)}")
        return
    except Exception as e:
        logger.exception("ZIP yuklanmadi")
        await message.answer(f"⚠️ ZIP ni yuklab bo'lmadi: {esc(e)}")
        return
    progress = await message.answer(f"⏳ ZIP ichida {len(files)} ta zakaz fayli topildi, birin-ketin ishlanmoqda...")
    log(message.from_user.id, "chain_zip", {"files": len(files)})
    results, problems = await chain_orders.import_many(files)
    for r in results:
        log(message.from_user.id, "chain_result", {"order_no": r.order_no, "status": r.status})
    text = chain_orders.format_summary(results, title=f"📦 <b>ZIP ({len(files)} fayl):</b>", problems=skipped + problems)
    parts = _chunks(text)
    rows = [{"status": r.status} for r in results]
    await safe_edit(progress, parts[0], _status_kb(rows) if len(parts) == 1 else None)
    for i, part in enumerate(parts[1:], 1):
        await message.answer(part, reply_markup=_status_kb(rows) if i == len(parts) - 1 else None)


@router.callback_query(F.data.startswith("chn:r:"))
async def cb_retry(callback: CallbackQuery):
    order_no = callback.data.split(":", 2)[2]
    await callback.answer("Qayta urinilmoqda...")
    res = await chain_orders.retry(order_no)
    if res is None:
        await callback.message.answer(f"⚠️ №{esc(order_no)} zakazi topilmadi — Excel faylni qayta yuboring.")
        return
    await safe_edit(callback.message, chain_orders.format_result(res), _kb(res))


@router.callback_query(F.data == "chn:all")
async def cb_retry_all(callback: CallbackQuery):
    await callback.answer("Hammasi qayta urinilmoqda...")
    results = await chain_orders.retry_all()
    await callback.message.answer(chain_orders.format_summary(results))


@router.message(Command("zanjir"))
async def cmd_chain(message: Message):
    await _show_status(message)


@router.callback_query(F.data == "chain:menu")
async def cb_chain_menu(callback: CallbackQuery):
    await callback.answer()
    await _show_status(callback.message)
