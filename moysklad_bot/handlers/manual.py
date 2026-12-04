"""
handlers/manual.py — qo'lda hujjat yaratish (AI'siz), mahsulot qidirish va qoldiq.

Qo'lda yaratish oqimi (FSM):
  1. Yo'nalish tanlanadi (menyudagi tugma orqali)
  2. Kontragent nomi so'raladi (Списание uchun o'tkaziladi)
  3. Mahsulotlar har bir qatorda "nom x miqdor" ko'rinishida kiritiladi
  4. Qoralama ko'rsatiladi -> tasdiqlash (zakaz.py dagi confirm handleri ushlaydi)
"""
import logging
import re
import time
import uuid

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from draft_store import (
    apply_defaults, create_draft, get_catalog, get_draft, resolve_counterparty, resolve_items,
    to_quantity,
)
from moysklad_api import MoySkladError, get_product_price, search_products
from services import stock_report
from .common import (
    DIRECTION_NAMES, IsAdmin, choice_kb, confirm_kb, draft_message, esc, safe_edit,
)

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class ManualDoc(StatesGroup):
    waiting_counterparty = State()
    waiting_items = State()


ITEMS_PROMPT = (
    "🛒 Mahsulotlarni kiriting, har birini yangi qatordan:\n"
    "<code>mahsulot nomi x miqdor</code>\n\n"
    "Masalan:\n<code>coca-cola 0.5 x 10\nfanta x 5</code>"
)

# "nom x miqdor": x/X/х/×/* — ajratuvchi, oldida bo'sh joy bo'lishi shart ("tex 5" buzilmasin)
_ITEM_RE = re.compile(r"^(?P<name>.+?)\s+[xXхХ×*]\s*(?P<qty>\d+(?:[.,]\d+)?)\s*$")


def parse_item_lines(text: str) -> list[dict]:
    """Ko'p qatorli matnni [{name, quantity, unit}] ga aylantiradi. Miqdor yo'q bo'lsa — 1."""
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = _ITEM_RE.match(line)
        name, qty = (m.group("name").strip(), to_quantity(m.group("qty"))) if m else (line, 1)
        items.append({"name": name, "quantity": qty, "unit": "dona"})
    return items


# ----------------------------------------------------------------------
# Qo'lda hujjat: yo'nalishni tanlash
# ----------------------------------------------------------------------
@router.callback_query(F.data.regexp(r"^new:(supply|demand|loss)$"))
async def cb_new_doc(callback: CallbackQuery, state: FSMContext):
    direction = callback.data.split(":", 1)[1]
    draft_id, _ = create_draft(direction)
    await state.update_data(draft_id=draft_id, direction=direction)
    await callback.answer()

    title = f"<b>{DIRECTION_NAMES[direction]}</b>\n\n"
    if direction == "loss":
        # Списание uchun kontragent kerak emas — to'g'ridan mahsulotlarga
        await state.set_state(ManualDoc.waiting_items)
        await callback.message.answer(title + ITEMS_PROMPT)
    else:
        await state.set_state(ManualDoc.waiting_counterparty)
        await callback.message.answer(
            title + "👤 Kontragent (mijoz yoki yetkazib beruvchi) nomini yozing:"
        )


@router.message(ManualDoc.waiting_counterparty, F.text, ~F.text.startswith("/"))
async def manual_counterparty(message: Message, state: FSMContext):
    data = await state.get_data()
    draft = get_draft(data.get("draft_id", ""))
    if not draft:
        await state.clear()
        await message.answer("Qoralama muddati o'tdi, /start dan boshlang.")
        return
    found = await resolve_counterparty(draft, message.text.strip())
    note = "✅ topildi" if found else "⚠️ bazadan topilmadi (keyin yaratish mumkin)"
    await state.set_state(ManualDoc.waiting_items)
    await message.answer(
        f"Kontragent: {esc(draft['counterparty_name'])} ({note})\n\n" + ITEMS_PROMPT
    )


@router.message(ManualDoc.waiting_items, F.text, ~F.text.startswith("/"))
async def manual_items(message: Message, state: FSMContext):
    data = await state.get_data()
    draft = get_draft(data.get("draft_id", ""))
    if not draft:
        await state.clear()
        await message.answer("Qoralama muddati o'tdi, /start dan boshlang.")
        return

    raw_items = parse_item_lines(message.text)
    if not raw_items:
        await message.answer("Mahsulot kiritilmadi. Qaytadan yuboring.")
        return

    await message.answer("🔎 Mahsulotlar bazadan qidirilmoqda...")
    await resolve_items(draft, raw_items)
    await apply_defaults(draft, message.from_user.id)
    await state.clear()

    if draft["unresolved"]:
        names = ", ".join(esc(u["query"]) for u in draft["unresolved"])
        await message.answer(
            f"⚠️ Bu mahsulotlar aniq topilmadi: <b>{names}</b>.\n"
            "Ularni aniqroq nom bilan qayta yuboring yoki /start menyusidan boshlang.\n"
            "Topilganlari quyida:"
        )

    if not draft["items"]:
        await message.answer("Hech qanday mahsulot topilmadi.")
        return

    await message.answer(draft_message(draft), reply_markup=confirm_kb(draft))


# ----------------------------------------------------------------------
# Mahsulot qidirish
# ----------------------------------------------------------------------
@router.message(Command("search"))
async def cmd_search(message: Message, command: CommandObject):
    query = (command.args or "").strip()
    if not query:
        await message.answer("Foydalanish: <code>/search coca-cola</code>")
        return
    try:
        products = await search_products(query, limit=8)
    except MoySkladError as e:
        await message.answer(f"⚠️ {esc(e)}")
        return
    if not products:
        await message.answer("Hech narsa topilmadi.")
        return
    lines = [f"🔎 <b>«{esc(query)}»</b> bo'yicha natijalar:\n"]
    for p in products:
        article = p.get("article", "")
        art = f" [{esc(article)}]" if article else ""
        lines.append(f"• {esc(p.get('name', '?'))}{art} — {get_product_price(p):,.0f} so'm")
    await message.answer("\n".join(lines))


@router.callback_query(F.data == "menu:search")
async def cb_search(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer("Qidirish uchun: <code>/search nom</code>")


# ----------------------------------------------------------------------
# Qoldiq: avval qaysi ombordan ko'rishni so'raydi
# ----------------------------------------------------------------------
_STOCK_QUERY_TTL = 3600
_stock_queries: dict[str, tuple[float, str]] = {}   # qid -> (vaqt, qidiruv matni)
ALL_STORES = "all"


def _remember_stock_query(query: str) -> str:
    now = time.time()
    for k in [k for k, (ts, _) in _stock_queries.items() if now - ts > _STOCK_QUERY_TTL]:
        del _stock_queries[k]
    qid = uuid.uuid4().hex[:8]
    _stock_queries[qid] = (now, query)
    return qid


async def _stock_text(query: str, store_id: str | None, store_name: str) -> str:
    report = await stock_report(query, store_id, limit=5)
    if not report:
        return "Mahsulot topilmadi."
    lines = [f"📦 <b>«{esc(query)}»</b> qoldig'i — 🏬 {esc(store_name)}:\n"]
    lines += [f"• {esc(r['name'])}: <b>{r['stock']}</b>" for r in report]
    return "\n".join(lines)


@router.message(Command("stock"))
async def cmd_stock(message: Message, command: CommandObject):
    query = (command.args or "").strip()
    if not query:
        await message.answer("Foydalanish: <code>/stock coca-cola</code>")
        return
    try:
        stores = await get_catalog("store")
        if len(stores) <= 1:  # tanlash kerak emas
            store = stores[0] if stores else None
            await message.answer(await _stock_text(
                query, store["id"] if store else None, store["name"] if store else "barcha omborlar"))
            return
    except MoySkladError as e:
        await message.answer(f"⚠️ {esc(e)}")
        return

    qid = _remember_stock_query(query)
    options = [("🏬 Barcha omborlar", f"stk:{qid}:{ALL_STORES}")]
    options += [(s["name"], f"stk:{qid}:{s['id']}") for s in stores]
    await message.answer(
        f"📦 <b>«{esc(query)}»</b> — qaysi ombordan qaraymiz?", reply_markup=choice_kb(options)
    )


@router.callback_query(F.data.startswith("stk:"))
async def cb_stock_pick(callback: CallbackQuery):
    _, qid, store_id = callback.data.split(":", 2)
    entry = _stock_queries.get(qid)
    if not entry:
        await callback.answer("So'rov eskirgan, /stock ni qayta yozing.", show_alert=True)
        return
    try:
        if store_id == ALL_STORES:
            store_id, store_name = None, "barcha omborlar"
        else:
            store_name = next((s["name"] for s in await get_catalog("store") if s["id"] == store_id), None)
            if store_name is None:
                await callback.answer("Ombor topilmadi.", show_alert=True)
                return
        text = await _stock_text(entry[1], store_id, store_name)
    except MoySkladError as e:
        await callback.answer(f"MoySklad xatosi: {e}", show_alert=True)
        return
    await callback.answer()
    await safe_edit(callback.message, text)


@router.callback_query(F.data == "menu:stock")
async def cb_stock(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer("Qoldiqni ko'rish uchun: <code>/stock nom</code>")
