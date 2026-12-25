"""
bot.py — MoySklad Telegram botining asosiy ishga tushirish fayli.

Bitta jarayonda ikkita narsa ishlaydi:
  - Telegram polling (chat)
  - aiohttp veb-server (Mini App sahifasi, API va /health)

Ishga tushirish:
    python bot.py
"""
import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiohttp import web

import backup
import balance
import bot_commands
import daily_summary
import debt_report
import log_mask
import makro_orders
import salesdoc_daily
import salesdoc_sync
import stock_alert
import tochka_close
import tochka_watch
import user_reader
import config
from database import init_db
from handlers import all_routers
from handlers.errors import on_error
from moysklad_api import close_session
from webapp.api import create_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
log_mask.install()          # webhook secret, tokenlar va kalitlar logga «***» bo'lib yoziladi
logger = logging.getLogger("bot")


async def start_web_server(bot: Bot | None = None) -> web.AppRunner:
    """Veb-serverni PORT da ishga tushiradi (Render port kutadi; Mini App shu yerdan xizmat qiladi)."""
    runner = web.AppRunner(create_app(warm_cache=True, bot=bot))  # MoySklad ma'lumotnomalari oldindan yuklanadi
    await runner.setup()
    await web.TCPSite(runner, config.WEB_HOST, config.PORT).start()
    logger.info("Veb-server ishga tushdi: port %s", config.PORT)
    return runner


async def setup_menu_button(bot: Bot) -> None:
    """Chat yonidagi menyu tugmasini Mini App ga ulaydi (WEBAPP_URL berilgan bo'lsa)."""
    if not config.WEBAPP_URL:
        logger.warning("WEBAPP_URL berilmagan — Mini App tugmasi ko'rsatilmaydi.")
        return
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
            text="📱 Ilova", web_app=WebAppInfo(url=config.WEBAPP_URL)))
    except Exception:
        logger.exception("Menyu tugmasini o'rnatib bo'lmadi (WEBAPP_URL https:// bilan boshlanishi kerak)")


async def main():
    # 1) Majburiy sozlamalarni tekshirish
    missing = config.validate()
    if missing:
        logger.error("Quyidagi sozlamalar .env da yetishmayapti: %s", ", ".join(missing))
        logger.error(".env faylini to'ldiring (.env.example dan nusxa oling).")
        sys.exit(1)

    # 2) Bazani tayyorlash
    init_db()

    # 3) Bot va dispatcher
    bot = Bot(
        token=config.TELEGRAM_BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    # 4) Routerlarni ulash
    for r in all_routers:
        dp.include_router(r)
    dp.errors.register(on_error)          # kutilmagan xato bo'lsa bot indamay qolmasin

    if not config.WEBHOOK_SECRET:
        logger.warning("WEBHOOK_SECRET berilmagan — avto-otgruzka webhook'i ishlamaydi (Render Environment ga qo'shing).")
    runner = await start_web_server(bot)
    balance_task = None
    debt_task = None
    backup_task = None
    stock_task = None
    reader_task = None
    salesdoc_task = None
    sd_daily_task = None
    tochka_task = None
    makro_task = None
    summary_task = None
    tclose_task = None
    try:
        await setup_menu_button(bot)
        await bot_commands.install(bot)                                # «/» menyusidagi buyruqlar (adminlarga to'liq)
        try:
            from handlers.ship_cb import sync_webhooks
            logger.info("MoySklad webhook: %s", await sync_webhooks())   # server/manzil o'zgargan bo'lsa
        except Exception:
            logger.exception("MoySklad webhook'ini yangi manzilga ko'chirib bo'lmadi (/webhook_on bilan qo'lda yoqing)")
        logger.info("Bot ishga tushdi ✅  Adminlar: %s, ishchilar: %s", config.ADMIN_IDS, config.WORKER_IDS)
        # 5) Polling (eski yangilanishlarni o'tkazib yuborib)
        await bot.delete_webhook(drop_pending_updates=True)
        balance_task = asyncio.create_task(balance.daily_loop(bot))    # har kuni BALANCE_AT da avto-balans
        debt_task = asyncio.create_task(debt_report.weekly_loop(bot))  # haftada bir marta muddati o'tgan qarzdorlar (DEBT_REMIND)
        stock_task = asyncio.create_task(stock_alert.daily_loop(bot))  # har kuni STOCK_ALERT_AT da kam qolgan tovarlar
        await backup.startup_check(bot)                                # baza bo'sh bo'lsa (yangi deploy) /tiklash eslatmasi
        backup_task = asyncio.create_task(backup.daily_loop(bot))      # har kuni BACKUP_AT da baza zaxirasi adminlarga
        reader_task = asyncio.create_task(user_reader.run(bot))        # guruhni shaxsiy profil orqali o'qish (TG_* berilgan bo'lsa)
        salesdoc_task = asyncio.create_task(salesdoc_sync.loop(bot))   # Sales Doctor'ga qoldiq (faqat SALESDOC_MODE=auto)
        sd_daily_task = asyncio.create_task(salesdoc_daily.loop(bot))  # SalesDoc savdosi -> kunlik otgruzka (SALESDOC_DAILY_MODE)
        tochka_task = asyncio.create_task(tochka_watch.run(bot))       # 07:00 zakaz bermagan tochkalar + yordamchilarga qoldiq
        makro_task = asyncio.create_task(makro_orders.seed_on_start())  # Makro: ma'lum filial va artikullarni bir marta o'rganadi
        summary_task = asyncio.create_task(daily_summary.daily_loop(bot))  # kechki xulosa: guruh zakazlari + Snabjeniya
        tclose_task = asyncio.create_task(tochka_close.daily_loop(bot))   # ertalab «Точка» qarz xulosasi (faqat o'qiydi)
        await dp.start_polling(bot)
    finally:
        if balance_task:
            balance_task.cancel()
        if debt_task:
            debt_task.cancel()
        if backup_task:
            backup_task.cancel()
        if stock_task:
            stock_task.cancel()
        if reader_task:
            reader_task.cancel()
        if salesdoc_task:
            salesdoc_task.cancel()
        if sd_daily_task:
            sd_daily_task.cancel()
        if tochka_task:
            tochka_task.cancel()
        if makro_task:
            makro_task.cancel()
        if summary_task:
            summary_task.cancel()
        if tclose_task:
            tclose_task.cancel()
        await runner.cleanup()
        await close_session()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot to'xtatildi.")
