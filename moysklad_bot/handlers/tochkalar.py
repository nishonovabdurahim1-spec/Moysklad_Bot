"""handlers/tochkalar.py — tochkalar nazorati buyruqlari (faqat adminlar).

/tochkalar               — ro'yxatni ko'rish
/tochkalar + qatorlar    — ro'yxatni butunlay almashtirish (har qatorda bitta tochka nomi; «12 Бахор» kabi raqam bo'lsa ham bo'ladi)
/tochka_qosh + qatorlar  — qo'shish
/tochka_ochir + qatorlar — olib tashlash
/zakazsiz                — hozir tekshirish: so'nggi 24 soatda zakaz bermagan tochkalar
/tochka_ostatka          — hozir: tochkalar oladigan tovarlardan kam qolganlari (yordamchilarga boradigan xabar)
"""
import html

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

import config
import database
import moysklad_api as api
import tg_text
import tochka_watch as tw

from .common import IsAdmin

router = Router()
router.message.filter(IsAdmin())

HELP = (
    "Ro'yxatni berish: /tochkalar va keyingi qatorlarda har bir tochka nomi, masalan:\n"
    "<code>/tochkalar\nБахор\nЧиланзар Мондо\nАлгоритм</code>\n"
    "Qo'shish: /tochka_qosh, olib tashlash: /tochka_ochir (xuddi shunday, nomlar keyingi qatorlarda).\n"
    "Nom o'rniga MoySklad'dagi kontragent havolasi yoki id'sini ham yozsa bo'ladi.\n"
    "Hozir tekshirish: /zakazsiz, yordamchilar qoldiq xabari: /tochka_ostatka"
)


async def _answer_long(message: Message, text: str) -> None:
    for part in tg_text.split(text):
        await message.answer(part)


def _list_text() -> str:
    watch = database.tochka_watch_all()
    if not watch:
        return "🏪 Tochkalar ro'yxati hali bo'sh.\n\n" + HELP
    lines = [f"🏪 <b>Kuzatiladigan tochkalar: {len(watch)} ta</b>",
             f"Har kuni {html.escape(config.TOCHKA_WATCH_AT or 'o‘chiq')} da zakaz bermaganlari yuboriladi.", ""]
    for i, w in enumerate(watch, 1):
        label = w.get("label") or ""
        extra = f" <i>({html.escape(label)})</i>" if label and tw.tokens(label) != tw.tokens(w["agent_name"]) else ""
        lines.append(f"{i}. {html.escape(w['agent_name'])}{extra}")
    return "\n".join(lines + ["", HELP])


async def _match(message: Message, text: str) -> dict | None:
    names = tw.parse_lines(text)
    if not names:
        return None
    await message.answer(f"⏳ {len(names)} ta nom MoySklad kontragentlariga moslanmoqda...")
    try:
        return tw.match_names(names, await tw.load_counterparties())
    except api.MoySkladError as e:
        await message.answer(f"⚠️ MoySklad'dan o'qib bo'lmadi: {html.escape(str(e))}")
        return {}


@router.message(Command("tochkalar"))
async def cmd_list(message: Message, command: CommandObject):
    res = await _match(message, command.args or "")
    if res is None:
        await _answer_long(message, _list_text())
        return
    if not res:
        return
    items = tw.to_items(res)
    if not items:
        await _answer_long(message, "Hech bir nom topilmadi, eski ro'yxat o'zgarmadi.\n\n" + tw.format_match(res))
        return
    database.tochka_watch_replace(items)
    total = len(database.tochka_watch_all())
    await _answer_long(message, tw.format_match(res, saved=total, total=total))


@router.message(Command("tochka_qosh"))
async def cmd_add(message: Message, command: CommandObject):
    res = await _match(message, command.args or "")
    if res is None:
        await message.answer("Nomlarni buyruqdan keyingi qatorlarda yozing.\n\n" + HELP)
        return
    if not res:
        return
    new = database.tochka_watch_add(tw.to_items(res))
    await _answer_long(message, tw.format_match(res, saved=new, total=len(database.tochka_watch_all())))


@router.message(Command("tochka_ochir"))
async def cmd_remove(message: Message, command: CommandObject):
    names = tw.parse_lines(command.args or "")
    if not names:
        await message.answer("Olib tashlanadigan nomlarni buyruqdan keyingi qatorlarda yozing.")
        return
    watch = database.tochka_watch_all()
    gone, unknown = [], []
    for nm in names:
        cid = tw.agent_id_of(nm)
        hit = [w for w in watch if (cid and w["agent_id"] == cid)
               or (not cid and tw.tokens(nm) in (tw.tokens(w["agent_name"]), tw.tokens(w.get("label") or "")))]
        if hit:
            database.tochka_watch_remove([w["agent_id"] for w in hit])
            gone += [w["agent_name"] for w in hit]
        else:
            unknown.append(nm)
    lines = []
    if gone:
        lines.append(f"🗑 Olib tashlandi ({len(gone)} ta):")
        lines += [f"• {html.escape(n)}" for n in gone]
    if unknown:
        lines.append(f"❓ Ro'yxatda yo'q ({len(unknown)} ta) — nomni /tochkalar dagidek yozing:")
        lines += [f"• {html.escape(n)}" for n in unknown]
    lines.append(f"\nRo'yxatda endi: {len(database.tochka_watch_all())} ta")
    await _answer_long(message, "\n".join(lines))


@router.message(Command("zakazsiz"))
async def cmd_missing(message: Message):
    await message.answer("⏳ Zakazlar tekshirilmoqda...")
    try:
        rep = await tw.missing_report()
    except api.MoySkladError as e:
        await message.answer(f"⚠️ MoySklad'dan o'qib bo'lmadi: {html.escape(str(e))}")
        return
    if rep is None:
        await message.answer("🏪 Tochkalar ro'yxati bo'sh.\n\n" + HELP)
        return
    await _answer_long(message, tw.format_missing(rep))


@router.message(Command("tochka_ostatka"))
async def cmd_stock(message: Message):
    await message.answer("⏳ Tochkalar zakazlari va qoldiq hisoblanmoqda...")
    try:
        rep = await tw.stock_report()
    except api.MoySkladError as e:
        await message.answer(f"⚠️ MoySklad'dan o'qib bo'lmadi: {html.escape(str(e))}")
        return
    await _answer_long(message, tw.format_stock(rep))
