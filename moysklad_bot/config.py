"""
config.py — barcha sozlamalarni .env faylidan yuklaydi.
Maxfiy kalitlar hech qachon kodda yozilmaydi.
"""
import os
import re

from dotenv import load_dotenv

load_dotenv(encoding="utf-8-sig")   # Windows Bloknoti qo'shadigan BOM ham o'qiladi


def _get_admin_ids(raw: str) -> set[int]:
    """ADMIN_IDS matnini ("123,456") raqamlar to'plamiga aylantiradi."""
    ids = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


# --- Telegram ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ADMIN_IDS = _get_admin_ids(os.getenv("ADMIN_IDS", ""))
# Ishchilar: faqat «Viloyat» yozadi, otgruzka/abarotni ko'radi (o'zgartira olmaydi), Telegramdan xabar oladi (tugmalarsiz)
WORKER_IDS = _get_admin_ids(os.getenv("WORKER_IDS", "")) - ADMIN_IDS
# Skladchilar: Mini App'da faqat «Sanash» (o'z ombori, o'z guruhi) va «Abarot» — sklad.py. Botda /skladchi bilan ham qo'shiladi.
SKLADCHI_IDS = _get_admin_ids(os.getenv("SKLADCHI_IDS", ""))
SKLAD_GURUH = [x.strip() for x in os.getenv("SKLAD_GURUH", "").split(",") if x.strip()]    # mahsulot guruhi nomi(lari)
SKLAD_OMBOR = [x.strip() for x in os.getenv("SKLAD_OMBOR", "").split(",") if x.strip()]    # ombor nomi (qismi) yoki ID

# --- MoySklad ---
MOYSKLAD_TOKEN = os.getenv("MOYSKLAD_TOKEN", "").strip()
MOYSKLAD_BASE_URL = "https://api.moysklad.ru/api/remap/1.2"
DEFAULT_ORGANIZATION_ID = os.getenv("DEFAULT_ORGANIZATION_ID", "").strip()
DEFAULT_STORE_ID = os.getenv("DEFAULT_STORE_ID", "").strip()
# Hujjatdagi "Тип оплаты" maxsus maydonining MoySklad'dagi nomi
PAYMENT_ATTR_NAME = os.getenv("PAYMENT_ATTR_NAME", "Тип оплаты").strip()

# --- Mini App (veb-ilova) ---
# Telegram Mini App HTTPS manzili. Render'da RENDER_EXTERNAL_URL avtomatik beriladi.
WEBAPP_URL = (os.getenv("WEBAPP_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
PORT = int(os.getenv("PORT", "8080") or 8080)
WEB_HOST = os.getenv("WEB_HOST", "0.0.0.0").strip() or "0.0.0.0"   # Windows/tunnel: 127.0.0.1

# --- Anthropic (Claude) ---
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6").strip()
ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"

# --- AI provayderlari ---
# anthropic = Claude, gemini = Google AI Studio, openai = ISTALGAN OpenAI-mos xizmat (OpenAI, AnyModel, OpenRouter, Groq, ...).
# AI_PROVIDER bo'sh bo'lsa: kaliti bor birinchisi olinadi (anthropic -> gemini -> openai).
AI_PROVIDERS = ("anthropic", "gemini", "openai")
AI_PROVIDER = os.getenv("AI_PROVIDER", "").strip().lower()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest").strip()
# OpenAI-mos: manzil /chat/completions dan OLDINGI qismigacha (masalan https://anymodel.org/v1), model nomi xizmat katalogidan
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
# Asosiy provayder ishlamasa (kalit noto'g'ri, limit tugagan, tarmoq) keyingisiga o'tish:
#   "" yoki "off" = o'chiq, "auto" = kaliti bor boshqa barcha provayderlar, yoki "gemini,openai" kabi aniq ro'yxat
AI_FALLBACK = os.getenv("AI_FALLBACK", "").strip().lower()

# --- Ovozli xabarlar (guruh zakazlari): ovoz -> matn ---
# Tartib: VOICE_API_KEY (OpenAI-mos Whisper: Groq, OpenAI...) -> GEMINI_API_KEY -> rasmiy OpenAI kaliti. Hech biri bo'lmasa o'qilmaydi.
VOICE_API_KEY = os.getenv("VOICE_API_KEY", "").strip()
VOICE_BASE_URL = os.getenv("VOICE_BASE_URL", "https://api.groq.com/openai/v1").strip().rstrip("/")
VOICE_MODEL = os.getenv("VOICE_MODEL", "whisper-large-v3").strip()
# Ovoz xizmatlari tartibi (vergul bilan): whisper,chat,gemini,openai. Bo'sh = shu tartibda, kaliti borlari
VOICE_CHAIN = os.getenv("VOICE_CHAIN", "").strip().lower()
# «chat» (asosiy OpenAI-mos xizmat, masalan AnyModel) uchun ovoz qabul qiladigan model; bo'sh = AnyModel'da ag/gemini-3-flash
VOICE_CHAT_MODEL = os.getenv("VOICE_CHAT_MODEL", "").strip()
# Gemini'da ovoz uchun modellar (birinchisi band bo'lsa keyingisi); bo'sh = GEMINI_MODEL, gemini-flash-lite-latest
GEMINI_VOICE_MODELS = os.getenv("GEMINI_VOICE_MODELS", "").strip()

AI_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}


def ai_key(provider: str) -> str:
    return {"anthropic": ANTHROPIC_API_KEY, "gemini": GEMINI_API_KEY, "openai": OPENAI_API_KEY}.get(provider, "")


def ai_configured() -> list[str]:
    """Kaliti berilgan provayderlar (ustuvorlik tartibida)."""
    return [p for p in AI_PROVIDERS if ai_key(p)]


def ai_provider() -> str:
    """Asosiy provayder: AI_PROVIDER aniq berilgan bo'lsa shu, aks holda kaliti bor birinchisi."""
    if AI_PROVIDER in AI_PROVIDERS:
        return AI_PROVIDER
    return next(iter(ai_configured()), "anthropic")


def ai_chain() -> list[str]:
    """So'rov yuboriladigan provayderlar tartibi: asosiy + (AI_FALLBACK bo'yicha) zaxiralar."""
    main = ai_provider()
    if AI_FALLBACK in ("", "off", "0", "no", "none", "false"):
        extra: list[str] = []
    elif AI_FALLBACK == "auto":
        extra = [p for p in ai_configured() if p != main]
    else:
        extra = [p.strip() for p in AI_FALLBACK.split(",") if p.strip() in AI_PROVIDERS and ai_key(p.strip())]
    return [main] + [p for p in dict.fromkeys(extra) if p != main]


# --- Avto-otgruzka (MoySklad webhook) ---
# Webhook manzilini begonalardan himoyalovchi maxfiy so'z (harf va raqamlardan iborat)
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()

# Otgruzka qaysi buyurtma holatida boshlanadi / otgruzka qaysi holatga o'tadi
SHIP_TRIGGER_STATE = "Собран"          # buyurtma (zakaz pokupatelya) holati
SHIP_DEMAND_STATE = "Точка"            # otgruzka holati (tasdiqlangandan keyin)

# Nakladnoy: MoySklad'dagi chop etish shabloni nomi (Sozlamalar -> Chop etish shakllari). Qismi yetarli.
INVOICE_TEMPLATE = os.getenv("INVOICE_TEMPLATE", "Накладная").strip()
# MoySklad rasmiy nakladnoyi olinmasa: True — oddiy (o'zimizning) PDF chiqadi, False — sababi bilan xato ko'rsatiladi
INVOICE_FALLBACK = os.getenv("INVOICE_FALLBACK", "0").strip().lower() in ("1", "true", "yes", "on")
# Zakaz shu soatdan (Toshkent) keyin tushsa, otgruzka ertangi sana bilan yoziladi
SHIP_CUTOFF_HOUR = int(os.getenv("SHIP_CUTOFF_HOUR", "19"))
# «Abarot» bo'limi: kontragent teg yoki guruh nomi (faqat shular ko'rsatiladi)
ABAROT_GROUP = os.getenv("ABAROT_GROUP", "свои").strip()
# Kirim (Приемка) uchun nakladnoy shabloni
# Otgruzkasiz zakazni chop etish shabloni (MoySklad: Заказ покупателя)
INVOICE_TEMPLATE_ORDER = os.getenv("INVOICE_TEMPLATE_ORDER", "Заказ покупателя").strip()
INVOICE_TEMPLATE_SUPPLY = os.getenv("INVOICE_TEMPLATE_SUPPLY", "Приходная накладная").strip()

# Ombor nomi bo'yicha topiladi (ID ni qo'lda berish shart emas)
SHIP_STORE_KEYWORD = "green life"
SHIP_STORE_ID = os.getenv("SHIP_STORE_ID", "").strip()          # ixtiyoriy: aniq ID

# Tashkilot qoidasi: shu kontragentlar -> HASANOV GOODS, qolganlari -> UNIGEL BIZNES
AIRPORT_AGENTS = [
    "Аэропорт (Cono)",
    "Аэропорт Duty Free",
    "Аэропорт Прилёт (Cono)",
]
ORG_AIRPORT_KEYWORD = "hasanov"
ORG_OTHER_KEYWORD = "unigel"
ORG_AIRPORT_ID = os.getenv("ORG_AIRPORT_ID", "").strip()        # ixtiyoriy: aniq ID
ORG_OTHER_ID = os.getenv("ORG_OTHER_ID", "").strip()            # ixtiyoriy: aniq ID

# Otgruzkadagi majburiy "Тип оплаты" maydonining qiymati (maydon nomi: PAYMENT_ATTR_NAME)
PAYMENT_ATTR_VALUE = "Без оплаты"

# Excel zakazlar (do'kon zanjiri, masalan «Теген»): otgruzka tochkalarnikidek «Точка»/«Без оплаты» emas, shu holat va to'lov turi bilan
CHAIN_DEMAND_STATE = os.getenv("CHAIN_DEMAND_STATE", "Договор").strip()
CHAIN_PAYMENT = os.getenv("CHAIN_PAYMENT", "Перечисление").strip()

# --- Ma'lumotlar bazasi ---
DB_PATH = os.getenv("DB_PATH", "bot.db").strip()


def validate() -> list[str]:
    """Majburiy sozlamalar ro'yxatidan yetishmayotganlarini qaytaradi."""
    required = {
        "TELEGRAM_BOT_TOKEN": TELEGRAM_BOT_TOKEN,
        "MOYSKLAD_TOKEN": MOYSKLAD_TOKEN,
        AI_KEY_ENV[ai_provider()]: ai_key(ai_provider()),
        "ADMIN_IDS": ADMIN_IDS,
    }
    return [name for name, value in required.items() if not value]

# Feed Up tezkor zakaz: kontragent nomi shu so'z bilan boshlanadi; 1 uп = 4 xil mahsulot × FEEDUP_PER_PACK dona
FEEDUP_PREFIX = os.getenv("FEEDUP_PREFIX", "Feed Up")
FEEDUP_PER_PACK = float(os.getenv("FEEDUP_PER_PACK", "5"))
FEEDUP_PRODUCTS = [x.strip() for x in os.getenv(
    "FEEDUP_PRODUCTS", "Эскимо Манго New,Эскимо Маракуйя New,Эскимо Шоколадный New,Эскимо Ягодный New").split(",") if x.strip()]
FEEDUP_STATE = os.getenv("FEEDUP_STATE", "Договор")      # Feed Up zakazlari shu holatda yaratiladi
# Makro (Excel) zakazlari tashkiloti: fayldagi yetkazib beruvchi «OOO VERTUNO»
MAKRO_ORG_KEYWORDS = [x.strip() for x in os.getenv("MAKRO_ORG_KEYWORDS", "vertuno,вертуно,вертуна").split(",") if x.strip()]
FEEDUP_ORG_KEYWORDS = [x.strip() for x in os.getenv("FEEDUP_ORG_KEYWORDS", "vertuno,вертуно,вертуна").split(",") if x.strip()]
FEEDUP_PAYMENT = os.getenv("FEEDUP_PAYMENT", "Перечисление")
# Feed Up zakaz RASMI (Gmail «Заказ» skrinshoti): mahsulot kodi(lari) va bir xil nomli filiallarda so'rash
FEEDUP_PRODUCT_CODES = [x.strip() for x in os.getenv("FEEDUP_PRODUCT_CODES", "07924").split(",") if x.strip()]
FEEDUP_ASK_SAME_NAME = os.getenv("FEEDUP_ASK_SAME_NAME", "1") != "0"   # «Юнусобод» kabi: kod tanish bo'lmaguncha tanlatadi

# Avtomatik otgruzka: «свои» guruhidagi tochkalardan kelgan zakaz, AUTO_SHIP_DELAY_MIN daqiqadan keyin o'zi otgruzka bo'ladi
# (shu vaqt ichida zakazni tahrirlash yoki «⏸ To'xtatish» bosish mumkin). O'chirish: AUTO_SHIP=0
AUTO_SHIP = os.getenv("AUTO_SHIP", "1").strip().lower() not in ("0", "false", "no", "off", "")
AUTO_SHIP_DELAY_MIN = float(os.getenv("AUTO_SHIP_DELAY_MIN", "10"))
AUTO_SHIP_WINDOW_H = float(os.getenv("AUTO_SHIP_WINDOW_H", "24"))

# «Только касса»: zakazda FAQAT shu mahsulotlar bo'lsa — zakaz holati avtomatik CASH_STATE ga o'tadi, otgruzka qilinmaydi
CASH_PRODUCTS = [x.strip() for x in os.getenv("CASH_PRODUCTS", "Только Касса,Мешок для инкассации").split(",") if x.strip()]
CASH_STATE = os.getenv("CASH_STATE", "Только касса").strip()

# Standartlar (standards.json): «свои» tochkalari otgruzkasida miqdorlar standart qadamga yaxlitlanadi. O'chirish: STANDARDS=0
STANDARDS = os.getenv("STANDARDS", "1").strip().lower() not in ("0", "false", "no", "off", "")
STANDARDS_ALL = os.getenv("STANDARDS_ALL", "0").strip().lower() in ("1", "true", "yes", "on")   # 1 = barcha mijozlarga

# Otgruzka yaratilgach zakaz (pokupatel) holati shunga o'tadi («Собран» → «Доставлен»). Bo'sh qoldirilsa — o'zgarmaydi.
ORDER_DONE_STATE = os.getenv("ORDER_DONE_STATE", "Доставлен").strip()

# «Доставлен» ga o'tkazish vaqti (Toshkent): otgruzka qilingan «Собран» zakazlar shu soatdan keyin «Доставлен» bo'ladi
DELIVER_HOUR = int(os.getenv("DELIVER_HOUR", "18"))

# Kechasi tushgan zakazlar shu soatgacha (Toshkent) kutadi va shu vaqtda birdan otgruzka bo'ladi. Bu vaqtdan keyin tushganlar —
# AUTO_SHIP_DELAY_MIN daqiqadan keyin. Bo'sh qoldirilsa — kutish yo'q (hammasi AUTO_SHIP_DELAY_MIN dan keyin).
AUTO_SHIP_AT = os.getenv("AUTO_SHIP_AT", "06:30").strip()

# Viloyat nakladnoylari: narx turi (mahsulotdagi «Вилоят»), to'lov turi, otgruzka holati (bo'sh = o'zgartirilmaydi)
VILOYAT_PRICE_TYPE = os.getenv("VILOYAT_PRICE_TYPE", "Вилоят")
VILOYAT_PAYMENT = os.getenv("VILOYAT_PAYMENT", "Оплата наличными")
VILOYAT_STATE = os.getenv("VILOYAT_STATE", "Вилоят")                 # oddiy viloyat tovarlari
# Konditor hisoblanadigan tovarlar — MoySklad'dagi TO'LIQ nomi (vergul bilan). Faqat shular bor nakladnoy konditorniki, qolgani — viloyat.
VILOYAT_KOND_PRODUCTS = [x.strip() for x in os.getenv("VILOYAT_KOND_PRODUCTS", "Чизкейк (12-шт.)").split(",") if x.strip()]
VILOYAT_STATE_KOND = os.getenv("VILOYAT_STATE_KOND", "Не оплачено")  # konditor tovarlari (jem, topping, chizkeyk...)
VILOYAT_ORG_KEYWORDS = [k.strip().lower() for k in os.getenv("VILOYAT_ORG_KEYWORDS", "unigel").split(",") if k.strip()]
VILOYAT_STORE_KEYWORDS = [k.strip().lower() for k in os.getenv("VILOYAT_STORE_KEYWORDS", "green life").split(",") if k.strip()]


# Avto-balans (balance.py): Green life minus qoldig'ini boshqa skladlardan Перемещение bilan to'ldirish
BALANCE_AT = os.getenv("BALANCE_AT", "08:30").strip()                 # Toshkent vaqti; bo'sh = o'chiq
BALANCE_LIVE = os.getenv("BALANCE_LIVE", "0").strip().lower() in ("1", "true", "yes")   # 0 = faqat hisobot (sinov)
BALANCE_SOURCE_KEYWORDS = [k.strip().lower() for k in
                           os.getenv("BALANCE_SOURCE_KEYWORDS", "новый цех,сергили").split(",") if k.strip()]

# Zakaz izohidagi mahsulotlar (masalan «+ 5 ta fanta») otgruzka paytida AI tahlili bilan avtomatik qo'shiladi. O'chirish: COMMENT_ITEMS=0
COMMENT_ITEMS = os.getenv("COMMENT_ITEMS", "1").strip().lower() not in ("0", "false", "no", "off", "")

# Baza zaxirasi: har kuni shu vaqtda (Toshkent) bot.db adminlarga fayl qilib yuboriladi; bo'sh = o'chiq. Tiklash: faylga javob qilib /tiklash
BACKUP_AT = os.getenv("BACKUP_AT", "03:00").strip()

# Qarzdorlikni yopish (/qarz): 1 = to'lov hujjatlari haqiqatan yaratiladi, 0 = faqat ko'rsatadi (sinov)
DEBT_LIVE = os.getenv("DEBT_LIVE", "1").strip().lower() in ("1", "true", "yes")
# «Точка» qarz bosqichlari (/tochka_hisobot ...): har kuni shu vaqtda faqat o'qiladigan xulosa adminlarga (ish bo'lsa).
# Bo'sh = o'chiq. Chatda /tochka_kunlik on|off bilan ham o'chirib-yoqiladi.
TOCHKA_CLOSE_REPORT_AT = os.getenv("TOCHKA_CLOSE_REPORT_AT", "09:15").strip()

# Muddati o'tgan qarzdorlar haqida eslatma: «mon 09:00» (hafta kuni va Toshkent vaqti), bo'sh = o'chiq. Muddat: nakladnoy necha kundan oshsa «o'tgan» hisoblanadi
DEBT_REMIND = os.getenv("DEBT_REMIND", "mon 09:00").strip().lower()
DEBT_OVERDUE_DAYS = int(os.getenv("DEBT_OVERDUE_DAYS", "30"))
DEBT_LOOKBACK_DAYS = int(os.getenv("DEBT_LOOKBACK_DAYS", "730"))     # eslatma uchun nakladnoylar necha kun orqaga qarab tekshiriladi

# --- Qoldiq jadvali (Mini App → Qoldiq → Ko'rish) ---
# Ustun sarlavhalari: «ombor nomi=qisqa nom;...» (nomning bir qismi yetarli, katta-kichik harf farqsiz). Aks holda nom qisqartiriladi.
STORE_SHORT_NAMES = os.getenv("STORE_SHORT_NAMES", "green life=G.life;новый цех=Цех;сергили=Serg.").strip()
STOCK_LOW_CELL = float(os.getenv("STOCK_LOW_CELL", "10") or 10)      # bitta omborda shundan kam qolsa — sariq
STOCK_LOW_TOTAL = float(os.getenv("STOCK_LOW_TOTAL", "20") or 20)    # jami shundan kam qolsa — «Kam qolgan» filtri
# Kam qolgan / tugagan tovarlar haqida kunlik eslatma (Toshkent vaqti); bo'sh = o'chiq. Istalgan payt: /kamqoldi
STOCK_ALERT_AT = os.getenv("STOCK_ALERT_AT", "09:00").strip()
STOCK_ALERT_OUT = os.getenv("STOCK_ALERT_OUT", "1").strip().lower() not in ("0", "false", "no", "off", "")   # 0 = «Tugagan» qismi chiqmaydi

# --- Tochkalar nazorati (tochka_watch.py, /tochkalar, /zakazsiz, /tochka_ostatka) ---
# Ro'yxatdagi tochkalar (/tochkalar bilan beriladi) har kuni TOCHKA_WATCH_AT da tekshiriladi: so'nggi TOCHKA_WATCH_HOURS soatda
# zakaz (Заказ покупателя) bermaganlari to'liq ro'yxat bilan yuboriladi. Bo'sh = o'chiq.
TOCHKA_WATCH_AT = os.getenv("TOCHKA_WATCH_AT", "07:00").strip()
TOCHKA_WATCH_HOURS = float(os.getenv("TOCHKA_WATCH_HOURS", "24") or 24)
# Kimga: bo'sh = barcha ADMIN_IDS
TOCHKA_WATCH_IDS = _get_admin_ids(os.getenv("TOCHKA_WATCH_IDS", "")) or ADMIN_IDS
# Shu holatdagi zakazlar hisobga olinmaydi (bekor qilingan), «;» yoki «,» bilan
TOCHKA_SKIP_STATES = [x.strip() for x in re.split(r"[;,]", os.getenv("TOCHKA_SKIP_STATES", "Отменен;Отменён")) if x.strip()]
# Yordamchilarga qoldiq eslatmasi: tochkalar so'nggi TOCHKA_STOCK_DAYS kunda zakaz qilgan tovarlardan qoldig'i
# TOCHKA_STOCK_COVER kunlik ehtiyojdan kam qolganlari (va tugaganlari) — HAMMASI, to'liq nomi bilan. Bo'sh = o'chiq.
TOCHKA_STOCK_AT = os.getenv("TOCHKA_STOCK_AT", "07:00").strip()
TOCHKA_STOCK_DAYS = max(int(float(os.getenv("TOCHKA_STOCK_DAYS", "7") or 7)), 1)
TOCHKA_STOCK_COVER = float(os.getenv("TOCHKA_STOCK_COVER", "2") or 2)
# Kimga: bo'sh = yordamchilar (WORKER_IDS) va adminlar
TOCHKA_STOCK_IDS = _get_admin_ids(os.getenv("TOCHKA_STOCK_IDS", "")) or (WORKER_IDS | ADMIN_IDS)

# --- Sales Doctor (SalesDoc) qoldiq sinxroni (salesdoc_sync.py, /salesdoc) ---
# MoySklad qoldig'i (qoldiq − rezerv) agentlar ishlaydigan Sales Doctor omborlariga yoziladi.
# SALESDOC_LOGIN / SALESDOC_PASSWORD — Sales Doctor'da bot uchun ochilgan ALOHIDA API foydalanuvchisi (faqat Render Environment'da).
SALESDOC_URL = os.getenv("SALESDOC_URL", "").strip()                  # masalan https://mondo.salesdoc.io
SALESDOC_LOGIN = os.getenv("SALESDOC_LOGIN", "").strip()
SALESDOC_PASSWORD = os.getenv("SALESDOC_PASSWORD", "")
# off = faqat /salesdoc da ko'rsatadi; manual = /salesdoc da «Yuborish» tugmasi; auto = har SALESDOC_EVERY daqiqada o'zi yozadi
SALESDOC_MODE = os.getenv("SALESDOC_MODE", "off").strip().lower()
SALESDOC_EVERY = int(os.getenv("SALESDOC_EVERY", "10") or 10)
SALESDOC_QTY = os.getenv("SALESDOC_QTY", "available").strip().lower()      # available = qoldiq − rezerv; stock = faqat qoldiq
# «Sales Doctor ombori=MoySklad ombori, yana biri; ...» (nomning bir qismi yetarli). Bo'sh: nomi bir xil omborlar;
# Sales Doctor'da bitta ombor bo'lsa — MoySklad'ning hamma omborlari yig'indisi.
SALESDOC_STORES = os.getenv("SALESDOC_STORES", "").strip()
# Bir ombordagi moslangan tovarlarning shuncha ulushi birdan 0 ga tushsa — yozilmaydi (xato o'qishdan himoya)
SALESDOC_MAX_ZERO = float(os.getenv("SALESDOC_MAX_ZERO", "0.3") or 0.3)

# --- Sales Doctor savdosi -> MoySklad kunlik otgruzkasi (salesdoc_daily.py, /salesdoc_kun) ---
# Kun oxirida SalesDoc'da jo'natilgan buyurtmalar tovarlari bitta otgruzka (nakladnoy) bo'lib «Sales» kontragentiga yoziladi,
# MoySklad qoldig'i kamayadi. Har buyurtma faqat bir marta hisoblanadi (bazada belgilanadi).
# off = o'chiq (standart); preview = SALESDOC_DAILY_AT da adminlarga faqat ko'rinishini yuboradi, hech narsa yozmaydi;
# on = SALESDOC_DAILY_AT da otgruzka yaratadi. /salesdoc_kun har doim faqat ko'rsatadi.
SALESDOC_DAILY_MODE = os.getenv("SALESDOC_DAILY_MODE", "off").strip().lower()
SALESDOC_DAILY_AT = os.getenv("SALESDOC_DAILY_AT", "23:30").strip()               # Toshkent vaqti
SALESDOC_DAILY_AGENT = os.getenv("SALESDOC_DAILY_AGENT", "").strip()             # MoySklad kontragenti (to'liq nomi)
SALESDOC_DAILY_STORE = os.getenv("SALESDOC_DAILY_STORE", "").strip()             # MoySklad ombori (nomi yoki uning qismi)
SALESDOC_DAILY_ORG = os.getenv("SALESDOC_DAILY_ORG", "").strip()                 # MoySklad tashkiloti (nomi yoki qismi)
# Tovar firmaga qarab boshqa tashkilotdan chiqsa: «tovar nomidagi so'z=tashkilot nomidagi so'z;...» (bo'sh = hammasi bitta)
SALESDOC_DAILY_ORGS = os.getenv("SALESDOC_DAILY_ORGS", "").strip()
SALESDOC_DAILY_STATE = os.getenv("SALESDOC_DAILY_STATE", "").strip()             # otgruzka holati (bo'sh = holatsiz)
# Qaysi SalesDoc holatlari «chiqib ketgan» hisoblanadi: 1 Yangi, 2 Jo'natilgan, 3 Yetkazilgan, 4 Yopilgan, 5 Bekor
SALESDOC_DAILY_STATUSES = [int(x) for x in re.findall(r"\d+", os.getenv("SALESDOC_DAILY_STATUSES", "2,3,4"))
                           if 1 <= int(x) <= 4] or [2, 3, 4]
SALESDOC_DAILY_DAYS = int(os.getenv("SALESDOC_DAILY_DAYS", "7") or 7)            # necha kun orqaga qaraladi
# Shu sanadan (YYYY-MM-DD) oldingi buyurtmalar hech qachon olinmaydi. Bo'sh: birinchi yozilgan kundan boshlanadi.
SALESDOC_DAILY_FROM = os.getenv("SALESDOC_DAILY_FROM", "").strip()

# Zanjir (masalan «Теген») Excel zakazlari: fayl yuborilsa zakaz ochiladi va avtomatik otgruzka qilinadi.
# CHAIN_AUTO_SHIP=0 — faqat zakaz (zakaz pokupatelya) ochiladi, otgruzka qo'lda.
CHAIN_AUTO_SHIP = os.getenv("CHAIN_AUTO_SHIP", "1").strip().lower() not in ("0", "false", "no", "off", "")

# Izohdan qo'shiladigan mahsulot skladda yetmasa (minus qoldiq): allow = baribir qo'shadi va ogohlantiradi, skip = qo'shmaydi
COMMENT_MINUS = os.getenv("COMMENT_MINUS", "allow").strip().lower()

# --- Telegram guruhidagi buyurtmalar (group_orders.py, handlers/guruh.py) ---
# Guruhni bot emas, sizning shaxsiy profilingiz o'qiydi (user_reader.py); guruh botdagi /guruh_tanlash bilan tanlanadi.
# Rejim: test = faqat aniqlaydi va adminga xabar beradi (MoySklad'da hech narsa yaratilmaydi),
#        confirm = adminga qoralama keladi, «✅ Tasdiqlash» bosilganda zakaz yaratiladi,
#        auto = hamma narsa aniq topilsa zakaz o'zi yaratiladi, aks holda confirm kabi so'raladi.
GROUP_ORDER_MODE = os.getenv("GROUP_ORDER_MODE", "test").strip().lower()
if GROUP_ORDER_MODE not in ("test", "confirm", "auto"):
    GROUP_ORDER_MODE = "test"
# Qo'shimcha usul: guruh ID lari vergul bilan (masalan -1001234567890). /guruh_tanlash bilan tanlanganlari bazada saqlanadi.
GROUP_ORDER_CHATS = {int(x) for x in os.getenv("GROUP_ORDER_CHATS", "").replace(" ", "").split(",")
                     if x.lstrip("-").isdigit()}
# Xabar kimga boradi: bo'sh = barcha ADMIN_IDS
GROUP_NOTIFY_IDS = _get_admin_ids(os.getenv("GROUP_NOTIFY_IDS", "")) or ADMIN_IDS
# Zakaz shu holatda yaratiladi (MoySklad'dagi nomi, masalan «Новый»); bo'sh = MoySklad standarti
GROUP_ORDER_STATE = os.getenv("GROUP_ORDER_STATE", "").strip()
# 1 = raqam yoki miqdor so'zi (ta, dona, quti, шт...) bo'lmagan matnlar AI'ga yuborilmaydi (pul tejaladi)
GROUP_PREFILTER = os.getenv("GROUP_PREFILTER", "1").strip().lower() not in ("0", "false", "no", "off", "")
# 1 = adminlar va ishchilarning guruhdagi xabarlari buyurtma deb tekshirilmaydi («ok, yuboramiz» kabi javoblar)
GROUP_SKIP_STAFF = os.getenv("GROUP_SKIP_STAFF", "1").strip().lower() not in ("0", "false", "no", "off", "")
# Bir odamning ketma-ket xabarlari (2-3 xabar, bir nechta rasm) shuncha soniya jimlikdan keyin bitta zakaz qilib o'qiladi; 0 = darrov
GROUP_MERGE_SEC = max(0, int(os.getenv("GROUP_MERGE_SEC", "45") or 0))
# Xabar tahrirlansa shuncha soat ichida zakaz qayta tekshiriladi
GROUP_EDIT_HOURS = float(os.getenv("GROUP_EDIT_HOURS", "12") or 12)
# Kechki xulosa (guruh zakazlari + Snabjeniya) shu vaqtda, Toshkent; bo'sh = o'chiq. /xulosa — istalgan payt
GROUP_SUMMARY_AT = os.getenv("GROUP_SUMMARY_AT", "21:00").strip()
# Har necha soniyada guruhlardagi yangi xabarlar o'zi tekshiriladi (Telegram yangilanishi kelmay qolsa ham o'tkazib yuborilmaydi)
GROUP_POLL_SEC = max(20, int(os.getenv("GROUP_POLL_SEC", "60") or 60))
# Bot qayta ishga tushganda oradagi xabarlar shuncha soat ichidagisi o'qiladi (eskiroqlari o'tkazib yuboriladi)
GROUP_CATCHUP_HOURS = float(os.getenv("GROUP_CATCHUP_HOURS", "6") or 6)

# --- Snabjeniya: guruhga tashlangan postavshik nakladnoylari -> Оприходование (kirim.py, handlers/kirim.py) ---
# Guruhni shaxsiy profilingiz o'qiydi (user_reader.py); guruh botdagi /kirim_guruh bilan tanlanadi yoki shu yerda ID bilan.
# Nakladnoydagi tovar narxi oldingi tasdiqlangan narxdan shuncha foizdan ko'p farq qilsa kartochkada ko'rsatiladi
KIRIM_PRICE_ALERT_PCT = float(os.getenv("KIRIM_PRICE_ALERT_PCT", "5") or 5)
KIRIM_CHATS = {int(x) for x in os.getenv("KIRIM_CHATS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit()}
# Nakladnoy kartochkasi kimga boradi: bo'sh = barcha ADMIN_IDS (tugmalar faqat adminlarda ishlaydi)
KIRIM_NOTIFY_IDS = _get_admin_ids(os.getenv("KIRIM_NOTIFY_IDS", "")) or ADMIN_IDS
# Оприходование qaysi tashkilot / omborga: nomidagi kalit so'z (bo'sh = admin /setup da tanlagani)
KIRIM_ORG_KEYWORDS = [k.strip().lower() for k in os.getenv("KIRIM_ORG_KEYWORDS", "").split(",") if k.strip()]
KIRIM_STORE_KEYWORDS = [k.strip().lower() for k in os.getenv("KIRIM_STORE_KEYWORDS", "").split(",") if k.strip()]

# Guruhni SIZNING shaxsiy Telegram profilingiz o'qiydi (user_reader.py, faqat o'qish). Uchalasi bo'lsagina ishlaydi.
# TG_API_ID / TG_API_HASH — my.telegram.org → API development tools.
# TG_SESSION — telegram_login.py chiqargan satr. Bu profilingizga TO'LIQ kirish kaliti: faqat Render Environment'da saqlang.
_tg_api_id = os.getenv("TG_API_ID", "").strip()
TG_API_ID = int(_tg_api_id) if _tg_api_id.isdigit() else 0
TG_API_HASH = os.getenv("TG_API_HASH", "").strip()
TG_SESSION = os.getenv("TG_SESSION", "").strip()
# Ikkinchi (va uchinchi) profil: o'sha TG_API_ID / TG_API_HASH bilan, telegram_login.py ni boshqa raqam bilan
# qayta ishga tushirib olinadi. Har biri ham profilga TO'LIQ kirish kaliti.
TG_SESSION_2 = os.getenv("TG_SESSION_2", "").strip()
TG_SESSION_3 = os.getenv("TG_SESSION_3", "").strip()

# --- Excel buyurtmalar (do'kon zanjiri, masalan «Теген»): fayl -> kontragent -> zakaz -> otgruzka ---
EXCEL_ORG_KEYWORDS = [k.strip().lower() for k in os.getenv("EXCEL_ORG_KEYWORDS", "unigel").split(",") if k.strip()]   # «Поставщик» mos kelmasa
EXCEL_STORE_KEYWORD = os.getenv("EXCEL_STORE_KEYWORD", "").strip().lower()        # bo'sh = standart otgruzka ombori (SHIP_STORE_KEYWORD)
EXCEL_DEMAND_STATE = os.getenv("EXCEL_DEMAND_STATE", "").strip()                  # bo'sh = standart otgruzka holati
EXCEL_TAG = os.getenv("EXCEL_TAG", "").strip()                                    # yangi kontragentga qo'yiladigan teg; bo'sh = fayldagi «Компания»

# --- 6 oylik mahsulotlar («Птичье молоко», «Пробиотик»...): «свои» tochkalar zakazida ular alohida nakladnoyga ajratiladi ---
# Nomida shu so'zlardan biri bor tovar «uzoq muddatli» hisoblanadi. Alohida nakladnoy: LONG_SHELF_STATE holati («Не оплачено»),
# sana — otgruzka qilingan kun. O'chirish: LONG_SHELF_SPLIT=0
LONG_SHELF_SPLIT = os.getenv("LONG_SHELF_SPLIT", "1").strip().lower() not in ("0", "false", "no", "off", "")
LONG_SHELF_KEYWORDS = [k.strip().lower() for k in os.getenv("LONG_SHELF_KEYWORDS", "птичье молоко,пробиотик").split(",") if k.strip()]
LONG_SHELF_STATE = os.getenv("LONG_SHELF_STATE", "Не оплачено").strip()
# /ajrat: 6 oylik tovar qaysi tashkilot nomidan bo'ladi — «tovar so'zi=tashkilot nomidagi so'z;...». Bo'sh = tashkilot o'zgarmaydi.
LONG_SHELF_ORGS = [tuple(x.split("=", 1)) for x in
                   os.getenv("LONG_SHELF_ORGS", "пробиотик=hasanov goods;птичье молоко=unigel biznes").split(";")
                   if "=" in x and x.split("=", 1)[0].strip() and x.split("=", 1)[1].strip()]
# Bu tochkalarga (kontragent nomi yoki MoySklad id, «;» bilan) Птичье молоко / Пробиотик qoidasi qo'llanmaydi:
# alohida nakladnoy ham, tashkilot almashtirish ham yo'q — avto-otgruzkada ham, /ajrat'da ham.
LONG_SHELF_EXEMPT = [x.strip() for x in os.getenv(
    "LONG_SHELF_EXEMPT",
    "Аэропорт (Cono);Аэропорт Duty Free;Аэропорт Прилёт (Cono);Чиланзар (Cono) Integro;Чиланзар (Cono) Хокимият",
).split(";") if x.strip()]
