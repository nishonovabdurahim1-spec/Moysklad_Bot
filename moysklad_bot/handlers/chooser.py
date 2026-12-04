"""
handlers/select.py — tashkilot, ombor va to'lov turini tugmalar orqali tanlash.

Ikki joyda ishlaydi:
  - hujjat qoralamasi ustida (draft_id bilan)
  - /setup menyusida (draft_id = "-", faqat standart tanlov saqlanadi)
Tashkilot va ombor tanlovi foydalanuvchi uchun eslab qolinadi.
"""
import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import DEFAULT_ORGANIZATION_ID, DEFAULT_STORE_ID
from database import get_user_settings
from draft_store import (
    get_catalog, get_draft, get_payment_options, select_option, select_payment,
)
from moysklad_api import MoySkladError
from .common import IsAdmin, confirm_kb, draft_message, esc, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.callback_query.filter(IsAdmin())

TITLES = {"org": "🏢 Tashkilotni tanlang:", "store": "🏬 Omborni tanlang:"}
NO_DRAFT = "-"


# ----------------------------------------------------------------------
# /setup ko'rinishi (qoralamasiz)
# ----------------------------------------------------------------------
async def build_setup_view(user_id: int):
    """(matn, klaviatura) — joriy standart tanlov va o'zgartirish tugmalari."""
    saved = get_user_settings(user_id)
    try:
        orgs = {o["id"]: o["name"] for o in await get_catalog("org")}
        stores = {s["id"]: s["name"] for s in await get_catalog("store")}
    except MoySkladError as e:
        return f"⚠️ MoySklad bilan bog'lanishda xato:\n{esc(e)}", None

    org_id = saved.get("org_id") or DEFAULT_ORGANIZATION_ID
    store_id = saved.get("store_id") or DEFAULT_STORE_ID
    org_name = orgs.get(org_id) or (next(iter(orgs.values())) if len(orgs) == 1 else None)
    store_name = stores.get(store_id) or (next(iter(stores.values())) if len(stores) == 1 else None)

    text = (
        "<b>⚙️ Standart sozlamalar</b>\n\n"
        f"🏢 Tashkilot: <b>{esc(org_name or '— tanlanmagan')}</b>\n"
        f"🏬 Ombor: <b>{esc(store_name or '— tanlanmagan')}</b>\n\n"
        "Bu qiymatlar yangi hujjatlarda avtomatik qo'yiladi. "
        "Har bir hujjatda ularni alohida ham o'zgartirish mumkin."
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="🏢 Tashkilotni o'zgartirish", callback_data=f"chorg:{NO_DRAFT}")
    kb.button(text="🏬 Omborni o'zgartirish", callback_data=f"chstore:{NO_DRAFT}")
    kb.adjust(1)
    return text, kb.as_markup()


async def _render_back(callback: CallbackQuery, draft_id: str):
    """Tanlovdan keyin asl ko'rinishga (qoralama yoki /setup) qaytadi."""
    if draft_id == NO_DRAFT:
        text, kb = await build_setup_view(callback.from_user.id)
        await safe_edit(callback.message, text, kb)
        return
    draft = get_draft(draft_id)
    if not draft:
        await callback.message.edit_text("Qoralama topilmadi yoki muddati o'tdi.")
        return
    await safe_edit(callback.message, draft_message(draft), confirm_kb(draft))


# ----------------------------------------------------------------------
# Tashkilot / ombor
# ----------------------------------------------------------------------
@router.callback_query(F.data.regexp(r"^ch(org|store):"))
async def cb_choose(callback: CallbackQuery):
    head, draft_id = callback.data.split(":", 1)
    kind = head[2:]  # "org" | "store"
    if draft_id != NO_DRAFT and not get_draft(draft_id):
        await callback.answer("Qoralama topilmadi.", show_alert=True)
        return
    try:
        items = await get_catalog(kind, refresh=True)
    except MoySkladError as e:
        await callback.answer(f"MoySklad xatosi: {e}", show_alert=True)
        return
    if not items:
        await callback.answer("MoySklad'da hech narsa topilmadi.", show_alert=True)
        return

    prefix = "po" if kind == "org" else "ps"
    kb = InlineKeyboardBuilder()
    for it in items:
        kb.button(text=it["name"], callback_data=f"{prefix}:{draft_id}:{it['id']}")
    kb.button(text="⬅️ Orqaga", callback_data=f"bk:{draft_id}")
    kb.adjust(1)
    await callback.answer()
    await safe_edit(callback.message, TITLES[kind], kb.as_markup())


@router.callback_query(F.data.regexp(r"^p[os]:"))
async def cb_pick_option(callback: CallbackQuery):
    head, draft_id, option_id = callback.data.split(":", 2)
    kind = "org" if head == "po" else "store"
    draft = None if draft_id == NO_DRAFT else get_draft(draft_id)
    if draft_id != NO_DRAFT and not draft:
        await callback.answer("Qoralama topilmadi.", show_alert=True)
        return
    if not await select_option(kind, option_id, draft, callback.from_user.id):
        await callback.answer("Tanlab bo'lmadi, qayta urinib ko'ring.", show_alert=True)
        return
    await callback.answer("Tanlandi ✅")
    await _render_back(callback, draft_id)


@router.callback_query(F.data.startswith("bk:"))
async def cb_back(callback: CallbackQuery):
    await callback.answer()
    await _render_back(callback, callback.data.split(":", 1)[1])


# ----------------------------------------------------------------------
# To'lov turi ("Тип оплаты")
# ----------------------------------------------------------------------
@router.callback_query(F.data.startswith("chpay:"))
async def cb_choose_payment(callback: CallbackQuery):
    draft_id = callback.data.split(":", 1)[1]
    draft = get_draft(draft_id)
    if not draft:
        await callback.answer("Qoralama topilmadi.", show_alert=True)
        return
    try:
        pay = await get_payment_options(draft["direction"], refresh=True)
    except MoySkladError as e:
        await callback.answer(f"MoySklad xatosi: {e}", show_alert=True)
        return
    if not pay or not pay["options"]:
        await callback.answer("To'lov turlari topilmadi.", show_alert=True)
        return
    kb = InlineKeyboardBuilder()
    for o in pay["options"]:
        kb.button(text=o["name"], callback_data=f"pp:{draft_id}:{o['id']}")
    kb.button(text="⬅️ Orqaga", callback_data=f"bk:{draft_id}")
    kb.adjust(1)
    await callback.answer()
    await safe_edit(callback.message, "💳 Тип оплаты ni tanlang:", kb.as_markup())


@router.callback_query(F.data.startswith("pp:"))
async def cb_pick_payment(callback: CallbackQuery):
    _, draft_id, option_id = callback.data.split(":", 2)
    draft = get_draft(draft_id)
    if not draft:
        await callback.answer("Qoralama topilmadi.", show_alert=True)
        return
    if not await select_payment(draft, option_id):
        await callback.answer("Tanlab bo'lmadi, qayta urinib ko'ring.", show_alert=True)
        return
    await callback.answer("Tanlandi ✅")
    await _render_back(callback, draft_id)
