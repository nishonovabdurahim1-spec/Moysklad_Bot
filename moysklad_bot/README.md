# 🤖 MoySklad Telegram Bot

MoySklad'ni Telegram orqali boshqarish uchun bot. Kirim (Приёмка), chiqim
(Накладная/Отгрузка) va списание hujjatlarini yaratadi. Eng muhimi — kelgan
buyurtmani (matn, skrinshot yoki forward) avtomatik tahlil qilib, kim va nima
ekanini aniqlab, tayyor hujjat qoralamasini chiqaradi. Yakuniy qaror har doim
sizda — bot tasdiqsiz hech narsa yaratmaydi.

---

## ✨ Imkoniyatlar

- 📥 **Kirim / Приёмка**, 📤 **Chiqim / Накладная (Отгрузка)**, ➖ **Списание** yaratish
- 🧠 **Avtomatik buyurtma tahlili** (Claude, Gemini yoki istalgan OpenAI-mos AI): matn, rasm/skrinshot, forward
- 📱 **Mini App** (Telegram ichidagi ilova): hujjat yaratish va qoldiqni ombor bo'yicha ko'rish
- 🏢🏬 **Tashkilot va ombor tanlash** — har bir hujjatda tugma bilan; oxirgi tanlov eslab qolinadi
- 💳 **«Тип оплаты»** tanlash — MoySklad'dagi barcha variantlar (Без оплаты, Оплата на карту,
  Оплата наличными, Оплачено, Перечисление va boshqalar) avtomatik o'qiladi
- ➕ Bazada yo'q kontragentni bir tugma bilan yaratish
- 🔎 Mahsulot qidirish, 📦 qoldiqni ko'rish (chatda `/stock` qaysi ombordan qarashni so'raydi)
- 📋 **Viloyat yuk xati rasmi** chatda: lug'at bo'yicha o'qiladi, faqat tushunilmagan tovarlar so'raladi va bir marta o'rgatilsa eslab qolinadi (`handlers/viloyat_chat.py`)
- 💳 **/qarz** — kontragent qarzdorligini bot orqali yopish: so'nggi 1/3/6/12 oy, hammasi, tanlab yoki summa bo'yicha; bitta to'lov hujjati (naqd «приходный ордер» yoki bank «входящий платёж») bir nechta nakladnoyni yopadi (`debts.py`, `handlers/qarz.py`). `DEBT_LIVE=0` — sinov rejimi.
- 📝 **Zakaz izohi** otgruzkada AI bilan tahlil qilinadi: aniq topilgan mahsulotlar nakladnoyga avtomatik qo'shiladi, noaniqlari adminga «tekshiring» deb aytiladi (`comment_ai.py`). O'chirish: `COMMENT_ITEMS=0`.
- 🔐 Faqat adminlar uchun (xabar va tugmalar ham)
- 🛡 Tasdiqlash tugmasini ikki marta bossangiz ham hujjat bitta yaratiladi

---

## 📁 Loyiha tuzilishi

```
moysklad_bot/
├── bot.py              # ishga tushirish nuqtasi
├── config.py           # .env dan sozlamalar
├── database.py         # SQLite (loglar, hujjatlar tarixi, foydalanuvchi tanlovi)
├── moysklad_api.py     # MoySklad JSON API 1.2
├── services.py         # chat va ilova uchun umumiy mantiq (qoldiq hisoboti)
├── ai.py               # AI provayderlari (Claude / Gemini / OpenAI-mos) + zaxira zanjiri
├── order_parser.py     # AI orqali matn/rasm tahlili
├── draft_store.py      # qoralama + moslashtirish mantig'i
├── autoship.py         # avto-otgruzka: «Собран» buyurtma -> otgruzka («Точка»)
├── appdata.py          # zakazlar: ro'yxat, tafsilot, holat, izoh, kunlik xulosa
├── customers.py        # mijozlar statistikasi: hafta / oy / yil bo'yicha buyurtmalar soni
├── handlers/
│   ├── common.py       # admin filtri, klaviaturalar, matn formatlash
│   ├── start.py        # /start, /help, menyu
│   ├── setup.py        # /setup — standart tashkilot/ombor
│   ├── select.py       # tashkilot / ombor / to'lov turini tanlash
│   ├── manual.py       # qo'lda hujjat, /search, /stock
│   ├── ship_cb.py      # avto-otgruzka: ✅/❌ tugmalari, /webhook buyruqlari
│   └── zakaz.py        # AVTOMATIK buyurtma oqimi + tasdiqlash
├── webapp/             # Mini App
│   ├── api.py          # aiohttp server: sahifa, /health va JSON API
│   ├── ship_api.py     # zakaz / otgruzka / mijozlar API + MoySklad webhook (/ms-webhook)
│   ├── auth.py         # Telegram initData imzosini tekshirish
│   └── static/index.html  # ilovaning o'zi (bitta fayl, build kerak emas)
├── tests/              # pytest testlar (internet va haqiqiy kalitlar kerak emas)
├── e2e/run_e2e.py      # ixtiyoriy: ilovani haqiqiy brauzerda sinash (Playwright)
├── requirements.txt
├── requirements-dev.txt
└── .env.example
```

---

## ⚙️ O'rnatish

1. **Python 3.11+** (`python --version`)
2. Virtual muhit va kutubxonalar:
   ```bash
   python -m venv venv
   source venv/bin/activate        # Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. `.env` tayyorlang: `cp .env.example .env`, so'ng to'ldiring:

   | O'zgaruvchi | Qayerdan olinadi |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | Telegramdagi **@BotFather** dan |
   | `MOYSKLAD_TOKEN` | MoySklad → Profil → Sozlamalar → **API token** |
   | `ANTHROPIC_API_KEY` | console.anthropic.com → API Keys (yoki quyidagi **AI provayderlari** dan boshqasi) |
   | `ADMIN_IDS` | O'z Telegram ID ingiz (**@userinfobot** dan). Bir nechta bo'lsa vergul bilan |
   | `DEFAULT_ORGANIZATION_ID` | *Ixtiyoriy.* Odatda kerak emas — botda tugma bilan tanlanadi |
   | `DEFAULT_STORE_ID` | *Ixtiyoriy.* Xuddi shunday |
   | `PAYMENT_ATTR_NAME` | *Ixtiyoriy.* «Тип оплаты» maydoni nomi (standart: `Тип оплаты`). Boshqacha nomlangan bo'lsa MoySklad'dagi nomni aynan yozing |
   | `WEBAPP_URL` | Mini App uchun servisning **https** manzili, masalan `https://moysklad-bot.onrender.com` (oxirida `/` siz). Bo'sh bo'lsa ilova tugmalari chiqmaydi |
   | `PORT` | Render o'zi beradi. Lokal ishga tushirishda standart `8080` |
   | `ANTHROPIC_MODEL` | *Ixtiyoriy.* Tahlil modeli (standart: `claude-sonnet-4-6`) |

### 🧠 AI provayderlari (rasm / matn buyurtmani o'qish)

Kamida bittasining kaliti kerak. Hammasi rasm o'qiy oladi (vision).

   | Provayder | O'zgaruvchilar |
   |---|---|
   | `anthropic` (Claude) | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` |
   | `gemini` (Google AI Studio) | `GEMINI_API_KEY`, `GEMINI_MODEL` (standart `gemini-flash-latest`) |
   | `openai` (**istalgan OpenAI-mos xizmat**: OpenAI, AnyModel, OpenRouter, Groq...) | `OPENAI_API_KEY`, `OPENAI_BASE_URL` (masalan `https://anymodel.org/v1`), `OPENAI_MODEL` (xizmat katalogidagi **rasm qabul qiladigan** model nomi) |
   | tanlash | `AI_PROVIDER=anthropic\|gemini\|openai` (bo'sh = kaliti bor birinchisi) |
   | zaxira | `AI_FALLBACK=auto` — asosiy ishlamasa (kalit, limit, tarmoq) kaliti bor keyingisiga o'tadi; yoki `AI_FALLBACK=gemini,openai`. Bo'sh = o'chiq |

Sinash: botga `/ai_test` yozing, har bir provayder alohida ✅/❌ bilan ko'rsatiladi.
Rasm oddiy rasm yoki «Файл» sifatida (JPG/PNG/WEBP) yuborilishi mumkin; rasm tagiga yozilgan izoh ham AI'ga beriladi.

4. Ishga tushirish: `python bot.py`

---

## 📱 Mini App

Bot ishga tushganda o'zi veb-serverni ham ochadi (`PORT`), `WEBAPP_URL` berilgan bo'lsa
chatning chap pastida **«📱 Ilova»** menyu tugmasi va `/start` menyusida **«📱 Ilovani ochish»** paydo bo'ladi.

**Ilovada:** hujjat turi (Kirim / Chiqim / Списание) → tashkilot → ombor → Тип оплаты →
kontragent (qidirish yoki yangi yaratish) → mahsulotlar (qidirish, miqdor, narx) → **Hujjatni yaratish**.
**Qoldiq** tabida ombor tanlab (yoki «Barcha omborlar») mahsulot qoldig'ini ko'rasiz.
Tanlagan tashkilot va omboringiz chat bilan umumiy eslab qolinadi.

**Xavfsizlik:** har bir so'rovda Telegram `initData` imzosi tekshiriladi va foydalanuvchi
`ADMIN_IDS` da bo'lishi shart. Ilovani oddiy brauzerda ochib bo'lmaydi.

**Chat ham qoladi:** tayyor matn/skrinshot yuborsangiz oldingidek tahlil qilinadi.

### Render'da joylashtirish
1. Servis turi: **Web Service**. Build: `pip install -r requirements.txt`. Start: `python bot.py`.
2. Environment'ga majburiy 4 ta kalitni va `WEBAPP_URL` ni yozing
   (`WEBAPP_URL` = Render bergan servis manzili, `https://...onrender.com`).
3. Deploy qiling. Logda `Veb-server ishga tushdi` va `Bot ishga tushdi ✅` chiqishi kerak.
4. **Bepul rejada uxlab qolmasligi uchun:** [UptimeRobot](https://uptimerobot.com) (bepul) da
   «HTTP(s)» monitor yarating: URL `https://...onrender.com/health`, har 5 daqiqada.

---

### 🕘 Tarix

Mini App'dagi **«Tarix»** bo'limida ikkita ko'rinish bor:

- **📱 Bot va ilova** — shu bot orqali yaratilgan hujjatlar: kim yaratgan, qachon, qayerdan (chat yoki ilova),
  kontragent va summa. «Faqat meniki» tugmasi bilan o'zingiznikini ajratib ko'rasiz.
- **☁️ MoySklad** — MoySklad'dagi oxirgi kirim, chiqim va списание hujjatlari (sana bo'yicha birga).

Ikkalasida ham turi bo'yicha filtr va «Yana yuklash» bor.

> ⚠️ **«Bot va ilova» tarixi `bot.db` (SQLite) faylida saqlanadi.** Render'ning bepul rejasida doimiy disk yo'q,
> shuning uchun bot qayta ishga tushganda yoki yangilanganda bu tarix tozalanadi. Doimiy saqlash kerak bo'lsa —
> pullik disk yoki tashqi baza (masalan Supabase) ulanadi. «MoySklad» tarixi MoySklad'ning o'zidan olinadi,
> shuning uchun yo'qolmaydi.

### 🎨 Dizayn

Ilova yumaloq katta kartochkalar, yumshoq soyalar va pastdagi suzuvchi menyu bilan qurilgan:
- **Hujjat turi** (Kirim / Chiqim / Списание) — rangli plitkalar.
- **Mahsulot qidiruvi** — gorizontal kartochkalar (rasm bo'lmasa, nomning bosh harfi pastel fonda), "+" tugmasi bilan.
- **Savat** — miqdor tugmalari, summa va to'q "Jami" paneli.
- **Qoldiq** — yashil/qizil belgilar (0 va minus qizil).
- **Tarix** — hujjat turi belgisi, kim yaratgani va manba.
- Hujjat yaratilganda kichik animatsiya (qulay emas bo'lsa, tizim sozlamasi bilan o'chadi).

Ranglar yuqorida (`:root` blokida) bitta joyda. Haqiqiy brauzerda to'liq sinash (ixtiyoriy):
`pip install playwright && playwright install chromium && python e2e/run_e2e.py`.

### ⚡ Tezlik (nega ilova tez ochiladi)

- **Parallel so'rovlar:** ilova ochilganda tashkilot, ombor va to'lov turlari MoySklad'dan bir vaqtda olinadi (oldin ketma-ket 8 tagacha so'rov edi).
- **Kesh:** bu ma'lumotnomalar 15 daqiqa saqlanadi, ikkinchi ochilishda MoySklad'ga umuman murojaat qilinmaydi. `/api/bootstrap?refresh=1` majburan yangilaydi.
- **Oldindan isitish:** bot yonganda va har 10 daqiqada kesh fonda yangilanadi, foydalanuvchi ochganda ma'lumot tayyor turadi.
- **Bitta ulanish:** MoySklad bilan aloqa bitta umumiy sessiyada ishlaydi (har so'rovda yangi xavfsiz aloqa o'rnatilmaydi).
- Yangi tashkilot/ombor qo'shsangiz va u ilovada darhol ko'rinmasa: 10 daqiqagacha kuting yoki botni qayta ishga tushiring.

**Kodda hal bo'lmaydigan narsalar (hosting):** Render bepul servisi 15 daqiqa so'rovsiz qolsa uxlaydi va uyg'onishi 30–60 soniya oladi
(`/health` ni har 5 daqiqada tekshiradigan UptimeRobot monitori buni oldini oladi). Server MoySklad (Rossiya) va foydalanuvchilarga (O'zbekiston)
qanchalik yaqin bo'lsa, shunchalik tez: Render'da **Frankfurt** mintaqasi Oregon'dan yaxshiroq.

## 🧾 Zakaz, 🚚 avto-otgruzka va 👥 mijozlar

**Ilova pastki menyusi:** 📝 Hujjat · 🧾 Zakaz · 👥 Mijoz · 📦 Qoldiq · 🕘 Tarix.

**🧾 Yangi zakaz yozish** — «Zakaz» bo'limidagi katta **＋ Yangi zakaz yozish** tugmasi (yoki mijoz sahifasidagi
«Shu mijozga zakaz yozish»). Kontragent, mahsulot, miqdor, narx, izoh. Tashkilot avtomatik tanlanadi:
«Аэропорт (Cono)», «Аэропорт Duty Free», «Аэропорт Прилёт (Cono)» → **HASANOV GOODS**, qolganlari → **UNIGEL BIZNES**
(qo'lda o'zgartirsa ham bo'ladi). **Darhol «Собран»** belgisi zakazni otgruzkaga tayyor qiladi.

**🚚 Avto-otgruzka.** Moysklad'da buyurtma holati **«Собран»** bo'lsa, botga xabar keladi (kontragent, tashkilot,
ombor, mahsulotlar, izoh). **✅ Otgruzka qilish** bosilsa — otgruzka yaratiladi, o'tkaziladi (Проведено), holati
**«Точка»**, ombor **Green life**, «Тип оплаты» = «Без оплаты». Qoldiq tekshirilmaydi (0 yoki minusda ham
otgruzka qilinadi). Buyurtmaning o'z holati o'zgarmaydi. Xuddi shu ishni ilovadagi «Zakaz → Jo'natish» ham bajaradi.
Buyurtma izohi bo'sh bo'lmasa, u ham xabarda ko'rinadi (izohda qo'shimcha zakaz bo'lishi mumkin).

*Yoqish:* Render → Environment ga `WEBHOOK_SECRET` (uzun harf-raqamli maxfiy so'z) qo'shing, qayta deploy qiling,
botda `/webhook_on` yuboring (tekshirish: `/webhook`, to'xtatish: `/webhook_off`). Servis uxlab qolmasligi kerak
(cron-ping qo'yilgan bo'lsin) — aks holda MoySklad signali kech yetadi.

**👥 Mijozlar statistikasi.** «Mijoz» bo'limi: har bir kontragent oxirgi **7 / 30 / 365 kunda** necha marta buyurtma
bergani, summasi, oxirgi buyurtma sanasi va o'rtacha oralig'i («har 1,7 kunda»). Mijozni bossangiz — hafta/oy/yil
raqamlari, oxirgi 8 hafta va 12 oy grafigi, oxirgi buyurtmalar. «Отменен» holatidagi buyurtmalar hisobga olinmaydi.
Hisob 5 daqiqa keshda turadi (↻ tugmasi yangilaydi). Vaqt MoySklad vaqti (Moskva, UTC+3) bo'yicha.
Juda ko'p buyurtma bo'lsa (20 000 dan oshsa) oxirgisi bo'yicha hisoblanadi va ilova buni aytib turadi.

### 🎓 Izoh lug'ati (tochka izohini botga o'rgatish)

Tochkadagilar bir mahsulotni har xil yozadi («gorila», «горилла 1 блок»). Admin buni bir marta o'rgatadi:

1. Mini App → **Zakaz** → **💬 Izoh tekshiruvi** → izohni yozing → **Tekshirish**.
2. ❌/❓ chiqqan qatorda **🎓 O'rgatish** → MoySklad'dan mahsulotni qidirib tanlang (bir nechtasini ham mumkin) →
   **«1 blok/quti = necha dona»** ni yozing (oddiy mahsulot uchun 1) → **Eslab qol**.
3. Shu so'z keyingi zakazlarda avto-otgruzkaga **aynan shu mahsulot** sifatida qo'shiladi. Ro'yxat: **📚 Lug'at** (o'chirish ham shu yerda).

Qoidalar: moslash faqat aniq (katta-kichik harf, kirill/lotin farqsiz; 1 harflik xatoga ruxsat); «nechta dona» faqat izohda
blok/quti/коробка/пачка yozilganda ko'paytiriladi (`gorila 2 блок` → 24, `gorila 24 шт` → 24); AI ishlamasa ham lug'at ishlaydi;
lug'atda yo'q va aniq topilmagan narsa taxmin qilinmaydi — otgruzka izohida «o'zingiz qo'shing» deb yoziladi.
Admin izohga «=», «->», «aslida» bilan tuzatish yozsa (`gorila 1 блок = Горилла 12 шт`), AI faqat tuzatilgan variantni oladi.
API (faqat admin): `GET/POST/DELETE /api/comment-aliases`.

### 📦 6 oylik mahsulotlar — alohida nakladnoy

«свои» guruhidagi tochkalar zakazida nomida **«Птичье молоко»** yoki **«Пробиотик»** bor tovar (Торт Птичье молоко ham) bo'lsa, otgruzka avtomatik **ikkiga bo'linadi**:
oddiy tovarlar — odatdagi nakladnoy («Точка», zakaz sanasi), 6 oylik tovarlar — **alohida nakladnoy**: holati **«Не оплачено»**, izohi «6 oylik tovar»,
sanasi — **otgruzka qilingan kun**. Zakazda faqat 6 oylik tovar bo'lsa — bitta nakladnoy («Не оплачено»). Ikkalasi bir zakazga bog'langan.
Ikkinchi nakladnoy yaratilmasa, birinchisi ham o'chiriladi (qayta urinish toza bo'lsin); o'chirib bo'lmasa, qaysi nakladnoy qolgani xabarda aytiladi.
Mini App, Telegram tugmasi va avto-otgruzka — hammasida bir xil ishlaydi. Viloyat va Excel buyurtmalarga tegmaydi.
Sozlamalar (ixtiyoriy): `LONG_SHELF_KEYWORDS` (`птичье молоко,пробиотик`), `LONG_SHELF_STATE` (`Не оплачено`), `LONG_SHELF_SPLIT=0` — o'chirish.
MoySklad'da otgruzka holatlari orasida «Не оплачено» bo'lishi kerak, aks holda xabar chiqadi.

### 📦 Excel buyurtmalar (do'kon zanjiri, masalan «Теген»)

Botga buyurtma faylini (.xls/.xlsx) yuboring — bir nechtasini birdan (albom) ham mumkin. Bot har fayl uchun:
1. **Kontragent** = fayldagi do'kon nomi («13 Наманган»). Topilmasa yaratiladi (manzil va «Компания» tegi bilan) va buyurtma **kutishda** qoladi.
2. Siz MoySklad'da kontragentga **narx turini** belgilaysiz, so'ng `/excel` → **▶️ Kutayotganlarni otgruzka qilish** (faylni qayta yuborish shart emas; qayta yuborsangiz ham bo'ladi).
3. **Narx** — fayldan emas (u har faylda har xil), kontragentning narx turi bo'yicha mahsulot narxi. Narx topilmasa otgruzka **qilinmaydi**.
4. Mahsulot **shtrix-kod** bo'yicha topiladi (keyin artikul/kod, keyin aniq nom). Topilmasa yoki ikkita chiqsa otgruzka qilinmaydi — yarim buyurtma yaratilmaydi.
5. «Заказ покупателя» (holat «Собран») yaratiladi va darrov «Отгрузка» qilinadi. Miqdorlar aynan fayldagidek (standartga yaxlitlash va izoh AI'si o'chirilgan).
6. Tashkilot — fayldagi «Поставщик» bo'yicha. Bir xil buyurtma raqami ikki marta otgruzka bo'lmaydi.

Oxirida bitta xulosa: ✅ otgruzka, 🆕 yangi kontragent, ⏳ narx/mahsulot muammosi, ❌ xato, ↩️ avval qilingan.
Sozlamalar (ixtiyoriy): `EXCEL_ORG_KEYWORDS` (unigel), `EXCEL_STORE_KEYWORD` (bo'sh = standart otgruzka ombori), `EXCEL_DEMAND_STATE`, `EXCEL_TAG`.
Kutubxonalar: `xlrd` (.xls), `openpyxl` (.xlsx) — requirements.txt'da bor.

### 📦 Qoldiq jadvali va qorong'i mavzu

**Qoldiq → Ko'rish**: qidiruvsiz ham barcha mahsulotlar jadvalda, har ombor alohida ustunda (`G.life | Цех | Serg. | Jami`).
0 — qizil, kam — sariq. Qatorni bossangiz ochiladi: ombor bo'yicha chiziqlar, Rezerv/Mavjud, **Sanash** va **Ko'chirish** tugmalari
(eng ko'p qoldiqli ombor va shu mahsulot bilan tayyor ochiladi). Filtrlar: **Hammasi / Tugagan** (jami ≤ 0) / **Kam qolgan** (jami ≤ `STOCK_LOW_TOTAL`).
Ma'lumot MoySklad'dan olinib 60 soniya eslab qolinadi; hujjat, sanash, ko'chirish, otgruzkadan keyin darrov yangilanadi.
Sozlamalar (Render → Environment, ixtiyoriy): `STORE_SHORT_NAMES` (`green life=G.life;новый цех=Цех;сергили=Serg.`),
`STOCK_LOW_CELL` (10 — bitta omborda shundan kam bo'lsa sariq), `STOCK_LOW_TOTAL` (20). API: `GET /api/stock-table?q=&filter=all|out|low` (faqat admin).

**☀/🌙 tugmasi** (tepada o'ngda) yorug' va qorong'i mavzuni almashtiradi; tanlov telefonda eslab qolinadi (birinchi marta — Telegram mavzusi bo'yicha).

### 🎨 Ranglar (Smart Diller binafsha + apelsin)
Standart mavzu: chuqur indigo + och lavanda + apelsin tugmalar + binafsha statistika. Sarlavhadagi **🎨** tugmasi
**Apelsin** mavzusiga almashtiradi (tanlov telefonda saqlanadi). Ranglar `webapp/static/index.html` boshidagi
`--navy`, `--cream`, `--coral`, `--vio` o'zgaruvchilarida; `tests/test_palette.py` har ikki mavzuda matn o'qilishini tekshiradi.

## 🚀 Birinchi ishga tushirish

1. `.env` ga to'rtta majburiy qiymatni yozing va `python bot.py` ni yoqing.
2. Telegramda botga `/setup` yozing → standart **tashkilot** va **ombor**ni tanlang.
3. Tayyor! Har bir hujjat qoralamasida 🏢 / 🏬 / 💳 tugmalari bor — shu hujjat
   uchun boshqasini tanlash mumkin.

---

## 💬 Qanday ishlatiladi

**Avtomatik:** botga buyurtma yuboring —
> «Akmal akaga 10 dona coca-cola 0.5, 5 ta fanta jo'natamiz»

yoki skrinshot / forward. Bot qoralama chiqaradi; kerak bo'lsa tashkilot, ombor,
to'lov turini o'zgartirasiz, keyin **✅ Tasdiqlash** — hujjat MoySklad'da yaratiladi.

**Qo'lda:** `/start` → hujjat turi → kontragent → mahsulotlar (`nom x miqdor`, har biri yangi qatorda).

**Buyruqlar:** `/start`, `/help`, `/setup`, `/search nom`, `/stock nom` (ombor tanlash tugmalari chiqadi)

---

## 🧪 Testlar

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Testlar MoySklad, Claude va Telegram'ni soxta (mock) qiladi — internet va kalit kerak emas.

Ilovani haqiqiy brauzerda sinash (ixtiyoriy): `pip install playwright && playwright install chromium && python e2e/run_e2e.py`

---

## 🔒 Xavfsizlik

- `.env` ni hech qachon GitHub'ga yuklamang (`.gitignore` da bor).
- Botdan faqat `ADMIN_IDS` dagilar foydalana oladi (buyruq va tugmalar uchun).
- Bot hech qachon tasdiqsiz hujjat yaratmaydi.
- Qoralamalar xotirada saqlanadi va 6 soatdan keyin tozalanadi; bot qayta yoqilsa, eski
  qoralamalar yo'qoladi (yangisini yuborish kifoya).

---

## 🛠 Kengaytirish g'oyalari

- Ovozli buyurtma (voice → matn → tahlil)
- Tahrirlash rejimi (miqdor/mahsulotni tugma orqali o'zgartirish)
- Hujjatlarni avtomatik «provesti» qilish
- Rasm sifatida yuborilgan hujjat (file) larni ham tahlil qilish

## ✂️ Eski nakladnoylarni 6 oylik tovar bo'yicha ajratish (`/ajrat`)

MoySklad'da allaqachon yaratilgan nakladnoylar ichidagi «Птичье молоко» / «Пробиотик» tovarlarni alohida nakladnoyga chiqaradi (adminlar uchun).

```
/ajrat Межик сити 01.10.2026 15.12.2026
```

1. Bot kontragentni topadi (bir nechta bo'lsa — aniqroq yozishni so'raydi) va davrdagi (Toshkent sanasi bilan) nakladnoylarni tekshiradi. Sanalar berilmasa — oxirgi 90 kun.
2. **Ko'rib chiqish** chiqadi (hech narsa o'zgarmaydi): qaysi nakladnoyda qaysi tovar ajraladi. «✅ Ajratish» bosilgandagina ishlaydi.
3. Har bir nakladnoy uchun: asl nakladnoyda faqat qolgan tovarlar qoladi (raqam, holat, sana o'zgarmaydi); 6 oylik tovarlar uchun **yangi nakladnoy** — xuddi shu sana-vaqt, shu zakazga bog'langan, holati `LONG_SHELF_STATE` («Не оплачено»), izohi «6 oylik tovar».

Xavfsizlik: to'langan nakladnoy (Оплачено > 0) tegilmaydi; faqat 6 oylik tovarli nakladnoy ajratilmaydi; yangi nakladnoy yaratilmasa asl nakladnoy tovarlari qaytariladi; qayta ishga tushirish xavfsiz (ikkinchi marta ajratilmaydi). Tovar ro'yxati — `LONG_SHELF_KEYWORDS`.
