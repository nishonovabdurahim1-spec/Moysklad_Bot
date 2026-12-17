"""
handlers/common.py — barcha handlerlar uchun umumiy yordamchilar:
  - faqat adminlarga ruxsat beruvchi filtr
  - inline klaviaturalar
  - matn formatlovchilar (HTML-xavfsiz)
"""
import html

from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import ADMIN_IDS, WEBAPP_URL, WORKER_IDS


class IsAdmin(BaseFilter):
    """Faqat ADMIN_IDS ro'yxatidagi foydalanuvchilarga ruxsat beradi (xabar va tugma uchun)."""
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user = event.from_user
        return user is not None and user.id in ADMIN_IDS


class IsWorker(BaseFilter):
    """WORKER_IDS ro'yxatidagi ishchilar: faqat /start va Mini App (Viloyat) — boshqa buyruqlar yo'q."""
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user = event.from_user
        return user is not None and user.id in WORKER_IDS


class IsSkladchi(BaseFilter):
    """Skladchi (sklad.py): Mini App'da faqat «Sanash» va «Abarot»."""
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        import sklad
        user = event.from_user
        return user is not None and user.id in sklad.ids()


def worker_menu_kb():
    kb = InlineKeyboardBuilder()
    if WEBAPP_URL:
        kb.button(text="📱 Ilovani ochish", web_app=WebAppInfo(url=WEBAPP_URL))
    return kb.as_markup() if WEBAPP_URL else None


def esc(value) -> str:
    """Telegram HTML parse_mode uchun xavfsiz matn (&, <, > ni almashtiradi)."""
    return html.escape(str(value), quote=False)


async def safe_edit(message: Message, text: str, kb=None) -> None:
    """edit_text, lekin 'message is not modified' xatosini e'tiborsiz qoldiradi."""
    try:
        await message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise


def main_menu_kb():
    """Asosiy menyu tugmalari (WEBAPP_URL berilgan bo'lsa — birinchi qatorda Mini App tugmasi)."""
    kb = InlineKeyboardBuilder()
    layout = [2, 1, 2, 1, 1, 1]
    if WEBAPP_URL:
        kb.button(text="📱 Ilovani ochish", web_app=WebAppInfo(url=WEBAPP_URL))
        layout.insert(0, 1)
    kb.button(text="📥 Kirim (Приход)", callback_data="new:supply")
    kb.button(text="📤 Chiqim (Накладная)", callback_data="new:demand")
    kb.button(text="➖ Списание", callback_data="new:loss")
    kb.button(text="📦 Qoldiq", callback_data="menu:stock")
    kb.button(text="🔎 Mahsulot qidirish", callback_data="menu:search")
    kb.button(text="⚙️ Tashkilot / ombor", callback_data="menu:setup")
    kb.button(text="💳 Qarz yopish", callback_data="menu:qarz")
    kb.button(text="📑 Zanjir zakazlari", callback_data="chain:menu")
    kb.adjust(*layout)
    return kb.as_markup()


def confirm_kb(draft: dict):
    """Hujjat qoralamasi tugmalari: tasdiqlash, tashkilot/ombor/to'lov turi tanlash."""
    draft_id = draft["id"]
    kb = InlineKeyboardBuilder()
    rows = []

    kb.button(text="✅ Tasdiqlash", callback_data=f"confirm:{draft_id}")
    rows.append(1)
    if (draft["direction"] in ("supply", "demand", "customerorder")
            and draft.get("counterparty_name") and not draft.get("counterparty_id")):
        kb.button(text=f"➕ Kontragent yaratish: {draft['counterparty_name'][:40]}",
                  callback_data=f"mkcp:{draft_id}")
        rows.append(1)
    kb.button(text=f"🏢 {draft.get('organization_name') or 'Tashkilotni tanlang'}",
              callback_data=f"chorg:{draft_id}")
    kb.button(text=f"🏬 {draft.get('store_name') or 'Omborni tanlang'}",
              callback_data=f"chstore:{draft_id}")
    rows += [1, 1]
    if draft.get("payment_attr"):
        kb.button(text=f"💳 {draft.get('payment_name') or 'Тип оплаты — tanlang'}",
                  callback_data=f"chpay:{draft_id}")
        rows.append(1)
    kb.button(text="✏️ Tahrirlash", callback_data=f"edit:{draft_id}")
    kb.button(text="❌ Bekor qilish", callback_data=f"cancel:{draft_id}")
    rows.append(2)
    kb.adjust(*rows)
    return kb.as_markup()


def choice_kb(options: list[tuple[str, str]]):
    """Variantlardan tanlash uchun tugmalar. options = [(matn, callback_data), ...]"""
    kb = InlineKeyboardBuilder()
    for text, data in options:
        kb.button(text=text, callback_data=data)
    kb.adjust(1)
    return kb.as_markup()


DIRECTION_NAMES = {
    "supply": "📥 Kirim (Приёмка)",
    "demand": "📤 Chiqim (Накладная)",
    "loss": "➖ Списание",
    "customerorder": "🧾 Zakaz (Заказ покупателя)",
}


def format_draft(draft: dict) -> str:
    """Hujjat qoralamasini chiroyli (HTML-xavfsiz) matnga aylantiradi."""
    lines = [f"<b>{DIRECTION_NAMES.get(draft['direction'], esc(draft['direction']))}</b>", ""]
    lines.append(f"🏢 Tashkilot: <b>{esc(draft.get('organization_name') or '— tanlanmagan')}</b>")
    lines.append(f"🏬 Ombor: <b>{esc(draft.get('store_name') or '— tanlanmagan')}</b>")
    if draft.get("payment_attr"):
        lines.append(f"💳 Тип оплаты: <b>{esc(draft.get('payment_name') or '— tanlanmagan')}</b>")
    if draft.get("counterparty_name"):
        lines.append(f"👤 Kontragent: <b>{esc(draft['counterparty_name'])}</b>")
    lines.append("")
    lines.append("🛒 <b>Mahsulotlar:</b>")
    total = 0.0
    for i, it in enumerate(draft["items"], 1):
        price = it.get("price", 0) or 0
        qty = it["quantity"]
        summ = price * qty
        total += summ
        price_str = f" × {price:,.0f} = {summ:,.0f} so'm" if price else ""
        lines.append(f"  {i}. {esc(it['name'])} — {qty} {esc(it.get('unit', 'dona'))}{price_str}")
    if total:
        lines.append("")
        lines.append(f"💰 <b>Jami: {total:,.0f} so'm</b>")
    if draft.get("comment"):
        lines.append("")
        lines.append(f"📝 {esc(draft['comment'])}")
    return "\n".join(lines)


def draft_message(draft: dict, extra: str = "") -> str:
    """Qoralama xabarining to'liq matni (ogohlantirishlar bilan)."""
    text = "📋 <b>Hujjat qoralamasi tayyor:</b>\n\n" + format_draft(draft)
    if draft["direction"] in ("supply", "demand", "customerorder") and not draft.get("counterparty_id"):
        if draft.get("counterparty_name"):
            text += (f"\n\n⚠️ <i>Kontragent «{esc(draft['counterparty_name'])}» bazadan topilmadi. "
                     f"«➕ Kontragent yaratish» tugmasini bosing.</i>")
        else:
            text += "\n\n⚠️ <i>Kontragent aniqlanmadi. Buyurtmani kontragent nomi bilan qayta yuboring.</i>"
    if not draft.get("organization_id") or not draft.get("store_id"):
        text += "\n\n⚠️ <i>Tasdiqlashdan oldin tashkilot va omborni tanlang.</i>"
    if draft.get("payment_attr") and draft.get("payment_required") and not draft.get("payment_meta"):
        text += "\n\n⚠️ <i>Tasdiqlashdan oldin «Тип оплаты» ni tanlang.</i>"
    return text + extra
