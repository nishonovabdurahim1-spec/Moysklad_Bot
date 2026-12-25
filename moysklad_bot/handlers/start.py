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
    "<b>Har kuni:</b>\n"
    "/oqish — guruhlarni o'qish holati, AI va ovoz tekshiruvi\n"
    "/xulosa — bugungi kun yakuni (har kuni 21:00 da o'zi ham keladi)\n"
    "/stock nom — qoldiqni ko'rish · /search — mahsulot qidirish\n"
    "/kamqoldi — kam qolgan va tugagan tovarlar (har kuni ertalab o'zi ham)\n\n"
    "<b>Qarzlar va tochkalar:</b>\n"
    "/qarz — kontragent qarzini yopish (to'lov hujjati bilan)\n"
    "/tochka_qarz — «Точка» holatidagi nakladnoylar qarzini bitta tugma bilan yopish\n"
    "/tochka_hisobot — «Точка» qarzi hisoboti (CSV). Keyin tartib bilan: /tochka_bolish → /tochka_ortiqcha → "
    "/tochka_taqsimlash → /tochka_yopish (har biri avval reja ko'rsatadi, tasdiqsiz ishlamaydi)\n"
    "/tochka_qaytarish — «yopish» ПКОlarini o'chirish · /tochka_tarix — log va nusxalar · /tochka_kunlik on|off\n"
    "/qarzlar — muddati o'tgan qarzdorlar (har hafta o'zi ham)\n"
    "/tochkalar — kuzatiladigan tochkalar (7:00 da zakaz bermaganlari keladi)\n"
    "/zakazsiz — so'nggi 24 soatda zakaz bermagan tochkalar\n"
    "/tochka_ostatka — tochkalar oladigan tovarlardan kam qolganlari\n"
    "/vannalar — kafelardagi vannalar soni\n\n"
    "<b>Zakazlar (Feed Up, Makro, Excel):</b>\n"
    "/filiallar — Feed Up filiallari: kod → MoySklad'dagi nom\n"
    "/makro — Makro zakazlari · /makro_tekshir — yangi artikul va filiallar\n"
    "/zanjir — Excel zakazlari holati (faylni shunchaki yuboring)\n"
    "/otgruzka_qayta — MoySklad band bo'lib tayyorlanmagan otgruzkalarni qayta urinish\n"
    "/quti — «1 quti = nechta dona» ni o'rgatish\n\n"
    "<b>Telegram guruh zakazlari:</b>\n"
    "/guruhlar — guruhlar, rejim va profillar · /guruh_tanlash — guruhni yoqish/o'chirish\n"
    "/guruh_lugat — o'rgatilgan nomlar · /guruh_lugat_ochir nom — o'chirish\n\n"
    "<b>Snabjeniya (nakladnoy → Оприходование):</b>\n"
    "/kirim — holat · /kirim_tarix — oxirgi nakladnoylar · /kirim_guruh — guruhni tanlash\n"
    "/kirim_izoh matn — doimiy qoida · /kirim_izohlar — qoidalar · /kirim_lugat — o'rgatilgan nomlar\n\n"
    "<b>Ombor va sozlamalar:</b>\n"
    "/ostatka — qoldiq ro'yxatini MoySklad bilan tenglashtirish\n"
    "/ajrat — Птичье молоко / Пробиотик nakladnoyini ajratish\n"
    "/balans — avto-balans (Перемещение) · /balans_sinov — faqat ko'rsatadi\n"
    "/salesdoc — Sales Doctor qoldig'i · /salesdoc_kun — kunlik savdo → otgruzka\n"
    "/skladchi — skladchi profili · /setup — standart tashkilot va ombor\n"
    "/zaxira — baza zaxirasi · /ai_test — AI ulanishini tekshirish\n\n"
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
