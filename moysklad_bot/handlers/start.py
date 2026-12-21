"""
handlers/start.py — /start, /help buyruqlari va asosiy menyu.
"""
from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message

from database import log
from .common import IsAdmin, IsSkladchi, IsWorker, main_menu_kb, worker_menu_kb

router = Router()

WELCOME = (
    "👋 <b>Salom! MoySklad boshqaruv botiga xush kelibsiz.</b>\n\n"
    "Men orqali siz MoySklad'da hujjatlar yaratishingiz mumkin:\n"
    "• 📥 Kirim (Приёмка)\n"
    "• 📤 Chiqim / Накладная (Отгрузка)\n"
    "• ➖ Списание\n\n"
    "📱 <b>Ilova:</b> pastdagi «Ilova» tugmasi orqali hujjatni qulay shaklda yarating "
    "(tashkilot, ombor, to'lov turi, kontragent, mahsulotlar) va qoldiqni ombor bo'yicha ko'ring.\n\n"
    "<b>Yoki chatda:</b> menga buyurtmani shunchaki tashlang — "
    "matn, skrinshot yoki forward qilingan xabar bo'lsin — "
    "men o'zim kim va nima ekanini aniqlab, hujjat qoralamasini tayyorlayman. "
    "Siz faqat tasdiqlaysiz ✅\n\n"
    "Quyidagi menyudan tanlang yoki to'g'ridan-to'g'ri buyurtma yuboring."
)

HELP = (
    "<b>📖 Yordam</b>\n\n"
    "<b>Buyruqlar:</b>\n"
    "/start — asosiy menyu\n"
    "/help — yordam\n"
    "/setup — standart tashkilot va omborni tanlash\n"
    "/stock nom — qoldiqni ko'rish (qaysi ombordan — so'rayman)\n"
    "/search — mahsulot qidirish\n"
    "/qarz — kontragent qarzdorligini yopish (to'lov hujjati bilan)\n"
    "/tochka_qarz — «Точка» holatidagi nakladnoylar qarzini bitta tugma bilan yopish\n"
    "/qarzlar — muddati o'tgan qarzdorlar (har hafta o'zi ham xabar beradi)\n"
    "/kamqoldi — kam qolgan va tugagan tovarlar (har kuni ertalab o'zi ham xabar beradi)\n"
    "/tochkalar — kuzatiladigan tochkalar ro'yxati (7:00 da zakaz bermaganlari keladi)\n"
    "/vannalar — kafelardagi vannalar soni (kiritish: Ilova → «Vanna»)\n"
    "/zakazsiz — hozir: so'nggi 24 soatda zakaz bermagan tochkalar\n"
    "/tochka_ostatka — tochkalar oladigan tovarlardan kam qolganlari (yordamchilarga har kuni boradi)\n"
    "/salesdoc — Sales Doctor qoldig'ini MoySklad bilan solishtirish (agentlar uchun)\n"
    "/ostatka — qoldiq ro'yxatini MoySklad bilan tenglashtirish (ro'yxatni «ОСТАТОК ...» sarlavhasi bilan yuboring)\n"
    "/zanjir — zanjir (Excel) zakazlari holati; Excel faylni (yoki ko'p fayl bitta ZIP'da) shunchaki yuboring\n"
    "/quti — «1 quti = nechta dona» ni o'rgatish (izohdagi quti uchun)\n"
    "/skladchi — skladchi (xoztovar qoldig'i) profili: qo'shish, guruh va ombor\n"
    "/filiallar — Feed Up filiallari: rasmdagi kod → MoySklad'dagi to'liq nom (ko'rish va yozish)\n\n"
    "<b>Avtomatik rejim:</b>\n"
    "Shunchaki buyurtmani yuboring (matn / rasm / forward) — "
    "bot uni tahlil qilib, hujjat qoralamasini chiqaradi.\n\n"
    "Misol:\n"
    "<i>«Akmal akaga 10 dona coca-cola 0.5, 5 ta fanta jo'natamiz»</i>"
)


@router.message(CommandStart(), IsAdmin())
async def cmd_start(message: Message):
    log(message.from_user.id, "start")
    await message.answer(WELCOME, reply_markup=main_menu_kb())


@router.message(CommandStart(), IsWorker())
async def cmd_start_worker(message: Message):
    log(message.from_user.id, "start_worker")
    await message.answer(
        "👋 Salom! Bu yerda Viloyat nakladnoylarini yozasiz.\n\n"
        "📱 «Ilovani ochish» tugmasini bosing: filialni tanlab, yuk xatidagi tovarlarni yozing.\n"
        "Zakaz va otgruzka haqidagi xabarlar shu yerga ham keladi (ularni faqat ko'rasiz).",
        reply_markup=worker_menu_kb())


@router.message(CommandStart(), IsSkladchi())
async def cmd_start_sklad(message: Message):
    log(message.from_user.id, "start_sklad")
    await message.answer(
        "👋 Salom! Bu yerda xoztovarlar qoldig'ini to'g'rilab borasiz.\n\n"
        "📱 «Ilovani ochish» tugmasini bosing:\n"
        "• <b>Sanash</b> — mahsulotni topib haqiqiy sonini yozing. Tugagan bo'lsa «Tugadi» ni bosing (0 bo'ladi).\n"
        "  «Guruhdagi tovarlar» tugmasi qoldig'i bor hamma tovarni ro'yxat qilib beradi.\n"
        "• <b>Abarot</b> — filiallar kun bo'yicha nima olgani.\n\n"
        "Saqlashdan oldin bot farqni ko'rsatadi, tasdiqlaganingizda MoySklad'da Списание yoki Оприходование bo'ladi.",
        reply_markup=worker_menu_kb())


@router.message(Command("help"), IsAdmin())
async def cmd_help(message: Message):
    await message.answer(HELP)


@router.callback_query(F.data == "menu:main", IsAdmin())
async def cb_main(callback: CallbackQuery):
    await callback.message.edit_text(WELCOME, reply_markup=main_menu_kb())
    await callback.answer()


# Ruxsati yo'q foydalanuvchilar uchun (eng past prioritet bo'lishi uchun
# bu yerda emas, bot.py da global middleware/filtr orqali ham qilish mumkin).
@router.message(CommandStart())
async def cmd_start_denied(message: Message):
    await message.answer(
        "⛔️ Kechirasiz, sizda botdan foydalanish huquqi yo'q.\n"
        f"Sizning ID: <code>{message.from_user.id}</code>\n"
        "Admin'ga shu ID ni bering."
    )
