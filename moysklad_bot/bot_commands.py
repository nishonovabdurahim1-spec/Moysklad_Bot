"""
bot_commands.py — Telegram'dagi «Menu» (/) ro'yxati. Bot ishga tushganda o'rnatiladi.

Adminlar (ADMIN_IDS) har biri o'z chatida to'liq ro'yxatni ko'radi (ko'p ishlatiladiganlari tepada);
boshqalar (yordamchi, skladchi) faqat /start ni ko'radi — qolgan buyruqlar baribir faqat adminlarda ishlaydi.

Menyuga qo'yilmaganlar (ishlaydi, lekin ro'yxatda yo'q): argument talab qiladiganlar (/kirim_izoh matn,
/guruh_lugat_ochir nom, /tochka_qosh, /makro_filial ...), texnik buyruqlar (/webhook*, /shablonlar),
sinov (/balans_sinov), xavfli (/tiklash — bazani almashtiradi), eski (/excel — o'rniga /zanjir)
va qisqa nomlar (/macro, /filial, /tochkaqarz).
"""
import logging

from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

import config

logger = logging.getLogger(__name__)

ADMIN_COMMANDS: list[tuple[str, str]] = [
    ("start", "Asosiy menyu"),
    ("oqish", "Guruhlarni o'qish holati va AI tekshiruvi"),
    ("xulosa", "Bugungi kun yakuni (zakaz va Snabjeniya)"),
    ("stock", "Tovar qoldig'i: /stock nom"),
    ("search", "Mahsulot qidirish"),
    ("qarz", "Kontragent qarzini yopish"),
    ("tochka_qarz", "«Точка» nakladnoylari qarzini yopish"),
    ("tochka_hisobot", "«Точка» qarzi: hisobot va bosqichlar (faqat o'qiydi)"),
    ("tochka_bolish", "«Точка» 1: katta ПКОni otgruzkalarga bo'lish"),
    ("tochka_ortiqcha", "«Точка» 2: переплатани kamaytirish"),
    ("tochka_taqsimlash", "«Точка» 3: bo'sh to'lovlarni bog'lash"),
    ("tochka_yopish", "«Точка» 4: har otgruzkaga alohida ПКО"),
    ("tochka_qaytarish", "«Точка»: «yopish» ПКОlarini o'chirish"),
    ("tochka_tarix", "«Точка»: amallar logi va nusxalar"),
    ("qarzlar", "Muddati o'tgan qarzdorlar"),
    ("kamqoldi", "Kam qolgan va tugagan tovarlar"),
    ("zakazsiz", "24 soatda zakaz bermagan tochkalar"),
    ("tochkalar", "Kuzatiladigan tochkalar"),
    ("tochka_ostatka", "Tochkalar tovarlaridan kam qolganlari"),
    ("filiallar", "Feed Up filiallari (kod → nom)"),
    ("makro", "Makro zakazlari"),
    ("makro_tekshir", "Makro: yangi artikul va filiallar"),
    ("zanjir", "Excel (zanjir) zakazlari holati"),
    ("otgruzka_qayta", "Tayyorlanmagan otgruzkalarni qayta urinish"),
    ("guruhlar", "Zakaz guruhlari, rejim va profillar"),
    ("guruh_tanlash", "Zakaz o'qiladigan guruhlarni tanlash"),
    ("guruh_lugat", "Guruh zakazi: o'rgatilgan nomlar"),
    ("kirim", "Snabjeniya holati"),
    ("kirim_tarix", "Snabjeniya: oxirgi nakladnoylar"),
    ("kirim_guruh", "Snabjeniya guruhini tanlash"),
    ("kirim_izohlar", "Snabjeniya qoidalari (izohlar)"),
    ("kirim_lugat", "Snabjeniya: o'rgatilgan nomlar"),
    ("vannalar", "Kafelardagi vannalar"),
    ("ostatka", "Qoldiqni MoySklad bilan tenglashtirish"),
    ("ajrat", "Птичье молоко / Пробиотик nakladnoyini ajratish"),
    ("balans", "Avto-balans (Перемещение)"),
    ("salesdoc", "Sales Doctor qoldig'ini solishtirish"),
    ("salesdoc_kun", "Sales Doctor kunlik savdosi → otgruzka"),
    ("quti", "1 quti = nechta dona"),
    ("skladchi", "Skladchi profili"),
    ("setup", "Standart tashkilot va ombor"),
    ("zaxira", "Baza zaxirasini olish"),
    ("ai_test", "AI ulanishini tekshirish"),
    ("help", "Yordam: barcha buyruqlar"),
]
PUBLIC_COMMANDS: list[tuple[str, str]] = [("start", "Botni ochish")]


def _cmds(rows: list[tuple[str, str]]) -> list[BotCommand]:
    return [BotCommand(command=c, description=d[:256]) for c, d in rows]


async def install(bot) -> None:
    """Menyu buyruqlarini o'rnatadi. Xato bo'lsa bot ishlashda davom etadi."""
    try:
        await bot.set_my_commands(_cmds(PUBLIC_COMMANDS), scope=BotCommandScopeDefault())
    except Exception as e:
        logger.warning("Umumiy menyu buyruqlarini o'rnatib bo'lmadi: %s", e)
    ok = 0
    for uid in sorted(config.ADMIN_IDS):
        try:
            await bot.set_my_commands(_cmds(ADMIN_COMMANDS), scope=BotCommandScopeChat(chat_id=uid))
            ok += 1
        except Exception as e:                       # admin botni hali /start qilmagan bo'lishi mumkin
            logger.warning("Admin %s uchun menyu buyruqlarini o'rnatib bo'lmadi: %s", uid, e)
    logger.info("Menyu buyruqlari o'rnatildi: %d ta admin, %d ta buyruq", ok, len(ADMIN_COMMANDS))
