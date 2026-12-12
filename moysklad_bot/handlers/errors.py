"""handlers/errors.py — kutilmagan xatolar: log + foydalanuvchiga xabar (bot indamay qolmasin)."""
import html
import logging

from aiogram.types import ErrorEvent

logger = logging.getLogger(__name__)


async def on_error(event: ErrorEvent) -> bool:
    logger.error("Yangilanishni qayta ishlashda kutilmagan xato", exc_info=event.exception)
    upd = event.update
    target = None
    if getattr(upd, "message", None):
        target = upd.message
    elif getattr(upd, "callback_query", None):
        cb = upd.callback_query
        try:
            await cb.answer("⚠️ Xato yuz berdi", show_alert=False)
        except Exception:
            pass
        target = cb.message
    if target is not None:
        text = f"{type(event.exception).__name__}: {event.exception}"[:200]
        try:
            await target.answer(f"⚠️ Kutilmagan xato: <code>{html.escape(text)}</code>\nQaytadan urinib ko'ring. Takrorlansa — Render loglarini yuboring.")
        except Exception:
            logger.exception("Xato haqida xabar yuborib bo'lmadi")
    return True
