"""handlers/excel_order.py — do'kon zanjiri Excel buyurtmalari chatda: faylni (yoki bir nechtasini) yuboring — bot kontragentni topadi/yaratadi,
zakaz rasmiylashtiradi va otgruzka qiladi. Qoidalar va cheklovlar: excel_order.py.

Bir necha fayl (albom yoki ketma-ket) bitta umumiy xulosa bilan javob beriladi. Narx turi sozlanmagan / yangi kontragent buyurtmalari
kutishda qoladi: narxni sozlab, /excel → «Otgruzka qilish» ni bosing (faylni qayta yuborish shart emas)."""
import asyncio
import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import database
import excel_order as xl

from .common import IsAdmin, esc

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_ICON = {"done": "✅", "created": "🆕", "waiting": "⏳", "skipped": "↩️", "error": "❌"}
_BATCH: dict[int, dict] = {}                 # chat_id -> {"items": [...], "inflight": int, "task": Task|None}
_WORK = asyncio.Lock()                       # MoySklad'ga ketma-ket (so'rov limiti)
_IDLE = 3.0                                  # oxirgi fayldan so'ng shuncha soniya jim tursa — xulosa yuboriladi


def _is_excel(m: Message) -> bool:
    return bool(m.document and (m.document.file_name or "").lower().endswith((".xls", ".xlsx")))


def summary(results: list[dict]) -> str:
    done = [r for r in results if r["status"] == "done"]
    lines = [f"{_ICON[r['status']]} <b>{esc(r['store'])}</b> — {esc(r['text'])}" for r in results]
    head = f"📦 Excel buyurtmalar: {len(results)} ta"
    parts = [f"✅ otgruzka {len(done)}"] + [f"{_ICON[s]} {sum(1 for r in results if r['status'] == s)}"
                                         for s in ("created", "waiting", "error", "skipped") if any(r["status"] == s for r in results)]
    foot = ""
    if done:
        foot += f"\n\nOtgruzka jami: <b>{xl.money(sum(r.get('total', 0) for r in done))}</b> so'm"
    if any(r["status"] in ("created", "waiting") for r in results):
        foot += "\n🆕/⏳: MoySklad'da kontragentga narx turini belgilang, so'ng pastdagi tugmani bosing (faylni qayta yuborish shart emas)."
    return head + " (" + ", ".join(parts) + ")\n\n" + "\n".join(lines) + foot


def _kb(results: list[dict]):
    if not any(r["status"] in ("created", "waiting", "error") for r in results):
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text="▶️ Kutayotganlarni otgruzka qilish", callback_data="xl:run")
    return kb.as_markup()


async def _send(message: Message, results: list[dict]) -> None:
    text, kb = summary(results), _kb(results)
    while len(text) > 3900:                                  # Telegram 4096 belgidan uzun xabarni qabul qilmaydi
        cut = text.rfind("\n", 0, 3900)
        await message.answer(text[:cut])
        text = text[cut + 1:]
    await message.answer(text, reply_markup=kb)


async def _flush(message: Message, chat_id: int) -> None:
    while True:
        await asyncio.sleep(_IDLE)
        b = _BATCH.get(chat_id)
        if b and b["inflight"] == 0:
            break
        if not b:
            return
    items, _BATCH[chat_id]["items"] = _BATCH[chat_id]["items"], []
    if items:
        await _send(message, items)


@router.message(_is_excel)
async def on_excel(message: Message, bot: Bot):
    chat = message.chat.id
    b = _BATCH.setdefault(chat, {"items": [], "inflight": 0, "task": None})
    first = not b["items"] and b["inflight"] == 0
    b["inflight"] += 1
    if first:
        await message.answer("📥 Excel qabul qilindi, ishlanmoqda...")
    try:
        doc = message.document
        if (doc.file_size or 0) > xl.MAX_BYTES:
            res = {"status": "error", "store": doc.file_name, "text": "fayl juda katta"}
        else:
            try:
                data = (await bot.download(doc.file_id)).read()
                order = xl.parse(data)
            except xl.ExcelError as e:
                res = {"status": "error", "store": doc.file_name or "fayl", "text": str(e)}
            else:
                async with _WORK:
                    res = await xl.process(order)
    except Exception as e:                                   # kutilmagan xato bitta faylni yiqitmasin
        logger.exception("Excel buyurtma xatosi")
        res = {"status": "error", "store": message.document.file_name or "fayl", "text": f"kutilmagan xato: {e}"}
    b["items"].append(res)
    b["inflight"] -= 1
    if b["task"] and not b["task"].done():
        b["task"].cancel()
    b["task"] = asyncio.create_task(_flush(message, chat))


async def _run_open(message: Message) -> None:
    rows = database.excel_open()
    if not rows:
        await message.answer("Kutayotgan Excel buyurtma yo'q.")
        return
    await message.answer(f"▶️ {len(rows)} ta buyurtma qayta ishlanmoqda...")
    cache: dict = {}
    results = []
    async with _WORK:
        for r in rows:
            try:
                results.append(await xl.process(r["payload"], cache))
            except Exception as e:
                logger.exception("Excel buyurtma xatosi")
                results.append({"status": "error", "store": r["store"], "text": f"kutilmagan xato: {e}"})
    await _send(message, results)


@router.message(Command("excel"))
async def cmd_excel(message: Message):
    rows = database.excel_open()
    if not rows:
        await message.answer("📦 Excel buyurtma: kutayotgani yo'q.\nBuyurtma faylini (.xls/.xlsx) shu yerga yuboring.")
        return
    lines = [f"• <b>{esc(r['store'])}</b> № {esc(r['number'])} — {esc(r['note'] or 'kutmoqda')}" for r in rows[:40]]
    kb = InlineKeyboardBuilder()
    kb.button(text="▶️ Kutayotganlarni otgruzka qilish", callback_data="xl:run")
    await message.answer(f"📦 Kutayotgan Excel buyurtmalar: {len(rows)} ta\n\n" + "\n".join(lines), reply_markup=kb.as_markup())


@router.callback_query(F.data == "xl:run")
async def cb_run(call: CallbackQuery):
    await call.answer("Ishlanmoqda...")
    await _run_open(call.message)
