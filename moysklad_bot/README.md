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
- 💳 **/qarz** — kontragent qarzdorligini bot orqali yopish: bu hafta, o'tgan hafta, kerakli hafta yoki oy, so'nggi 1/3/6/12 oy, hammasi; davr ichida — hammasini, tanlab yoki summa bo'yicha; bitta to'lov hujjati (naqd «приходный ордер» yoki bank «входящий платёж») bir nechta nakladnoyni yopadi (`debts.py`, `handlers/qarz.py`). `DEBT_LIVE=0` — sinov rejimi.
- 🏪 **Tochkalar nazorati** (`tochka_watch.py`): har kuni `TOCHKA_WATCH_AT` (07:00) da `/tochkalar` ro'yxatidagi tochkalardan so'nggi `TOCHKA_WATCH_HOURS` (24) soatda zakaz bermaganlari adminlarga to'liq ro'yxat bilan keladi (bekor qilinganlar — `TOCHKA_SKIP_STATES` — hisobmas). Shu vaqtda yordamchilarga (`WORKER_IDS` + adminlar, yoki `TOCHKA_STOCK_IDS`) tochkalar so'nggi `TOCHKA_STOCK_DAYS` (7) kunda olgan tovarlardan qoldig'i `TOCHKA_STOCK_COVER` (2) kunlik ehtiyojdan kam qolganlari va tugaganlari — HAMMASI, qisqartirmasdan, kerak bo'lsa bir necha xabarda. Buyruqlar: `/tochkalar` (ro'yxat; buyruqdan keyingi qatorlarda nomlar — ro'yxatni almashtiradi), `/tochka_qosh`, `/tochka_ochir`, `/zakazsiz`, `/tochka_ostatka`. Boshlang'ich ro'yxat: `tochkalar_seed.json` (baza bo'sh bo'lsa birinchi ishga tushishda moslanadi). O'chirish: `TOCHKA_WATCH_AT=` / `TOCHKA_STOCK_AT=` (bo'sh).
- 🧊 **Vannalar** (`vanna.py`, Ilova → «Vanna», `/vannalar`): har kafedagi vannalar soni (dona). Kafe MoySklad kontragentiga bog'lanib, boshlang'ich son bilan qo'shiladi; kafega o'tkazilgan Отгрузка'lardagi vanna mahsulotlari o'zi qo'shiladi (nomida «ванна»/«vanna» bo'lgan tovarlar yoki admin ⚙️ da tanlagan tovarlar), qaytgan vannalarni yordamchi «↩️ Qaytdi» bilan, sanab chiqqan sonni «🔢 Sanab chiqdim» bilan yozadi. Son har safar qaytadan hisoblanadi, shuning uchun Отгрузка tahrirlansa yoki o'chirilsa ham ikki marta sanalmaydi. Kim nima kiritgani tarixda turadi; o'chirish, nomini o'zgartirish va sozlash faqat adminda.
- 📉 **Kam qolgan tovar eslatmasi:** har kuni `STOCK_ALERT_AT` (standart «09:00», Toshkent) da adminlarga jami `STOCK_LOW_TOTAL` (20) dan kam qolgan va tugagan tovarlar ro'yxati keladi; oldingi eslatmadan keyin yangi kamayganlar 🆕 bilan boshida; ro'yxat qisqartirilmaydi. Istalgan payt: `/kamqoldi`. O'chirish: `STOCK_ALERT_AT=` (bo'sh), «Tugagan» qismisiz: `STOCK_ALERT_OUT=0`. Hech narsa yaratilmaydi (`stock_alert.py`).
- 🔄 **Sales Doctor qoldig'i (agentlar uchun):** MoySklad'dagi «qoldiq − rezerv» Sales Doctor omborlariga yoziladi, agentlar faqat bor tovarga buyurtma oladi. Sozlash (Render → Environment): `SALESDOC_URL` (masalan https://mondo.salesdoc.io), `SALESDOC_LOGIN` / `SALESDOC_PASSWORD` (bot uchun alohida API foydalanuvchisi). `SALESDOC_MODE`: `off` (standart, faqat `/salesdoc` da solishtirish), `manual` (`/salesdoc` da «Yozish» tugmasi), `auto` (har `SALESDOC_EVERY`=10 daqiqada). Omborlar: `SALESDOC_STORES="Sales Doctor ombori=MoySklad ombori; ..."`. Tovarlar kod (1С kodi = MoySklad kodi/artikuli), so'ng nom bo'yicha moslanadi; topilmaganlariga tegilmaydi (`dont_zero_others`). Moslangan tovarlarning 30% dan ko'pi (`SALESDOC_MAX_ZERO`) birdan 0 ga tushsa yoki MoySklad bo'sh qaytarsa — yozilmaydi (`salesdoc_sync.py`).
- 🧾 **Sales Doctor savdosi → MoySklad otgruzkasi (kun oxirida):** Sales Doctor'da jo'natilgan buyurtmalar (holat 2,3,4 — `SALESDOC_DAILY_STATUSES`; bekor qilingani olinmaydi, qaytarilgani ayiriladi) har kuni `SALESDOC_DAILY_AT` (23:30) da jamlanib, `SALESDOC_DAILY_AGENT` kontragentiga bitta otgruzka bo'lib yoziladi — MoySklad qoldig'i kamayadi. Har buyurtma faqat bir marta hisoblanadi (bazada belgilanadi, otgruzkaning externalCode'i ham tekshiriladi). Tovar MoySklad'da topilmasa — o'sha buyurtma butunlay keyinga qoladi va ro'yxatda chiqadi. `/salesdoc_kun [kecha|YYYY-MM-DD]` — faqat ko'rinish, hech narsa yozmaydi. Sozlamalar: `SALESDOC_DAILY_MODE` = `off` (standart) / `preview` (vaqtida faqat ko'rinish yuboradi) / `on` (yozadi); `SALESDOC_DAILY_STORE` (ombor), `SALESDOC_DAILY_ORG` (tashkilot), `SALESDOC_DAILY_ORGS="мороженое=hasanov;йогурт=unigel"` (firmaga qarab alohida otgruzka), `SALESDOC_DAILY_STATE`, `SALESDOC_DAILY_DAYS`=7 (orqaga qarash), `SALESDOC_DAILY_FROM` (shu sanadan oldingilar olinmaydi; bo'sh — birinchi yozilgan kundan) (`salesdoc_daily.py`).
- ⏰ **Muddati o'tgan qarzdorlar:** har hafta (`DEBT_REMIND`, standart «mon 09:00» Toshkent) adminlarga ro'yxat + «💳 yopish» tugmalari; istalgan payt `/qarzlar`. Muddat: `DEBT_OVERDUE_DAYS` (30 kun).
- 📦 **`/quti Фанта 1.5 = 12`** — «1 quti = nechta dona» ni o'rgatish; izohdagi «3 quti fanta» shunda avtomatik qo'shiladi (tovar o'zi quti hisobida yoki MoySklad'da «упаковки» bor bo'lsa — o'rgatish shart emas).
- 📝 **Zakaz izohi** otgruzkada AI bilan tahlil qilinadi: aniq topilgan mahsulotlar nakladnoyga avtomatik qo'shiladi, noaniqlari adminga «tekshiring» deb aytiladi (`comment_ai.py`). Skladda qoldig'i yetmasa (minus): `COMMENT_MINUS=allow` (standart) — baribir qo'shadi va ogohlantiradi, `skip` — qo'shmaydi. MoySklad izohdan qo'shilgan mahsulotni rad etsa, asosiy otgruzka izohsiz saqlanadi. Mini App «💬 Izoh tekshiruvi»da har qator uchun skladdagi qoldiq va minus ogohlantirishi ko'rinadi. O'chirish: `COMMENT_ITEMS=0`.
- 👥 **Telegram guruhidagi buyurtmalar**: bot siz ulagan guruhdagi xabarlarni (matn va rasm) AI bilan o'qiydi, buyurtmani ajratadi, sizga xabar beradi va MoySklad'da «Заказ покупателя» yaratadi (`GROUP_ORDER_MODE`: test / confirm / auto). Pastdagi «Guruh buyurtmalari» bo'limiga qarang (`group_orders.py`, `handlers/guruh.py`).
- 📥 **Snabjeniya → Оприходование** (`kirim.py`, `handlers/kirim.py`): ta'minot guruhiga postavshik nakladnoyi rasmi tashlansa, shaxsiy profilingiz uni o'qiydi, AI (`OPENAI_MODEL`, masalan AnyModel orqali) postavshik, raqam, sana va qatorlarni chiqaradi, tovarlar MoySklad'ga moslanadi va sizga kartochka keladi. Tushunilmagan nom bir marta tugma bilan o'rgatiladi (keyin so'ralmaydi), «💬 Izoh» bilan nakladnoyni qanday tushunishni yozasiz — AI qayta o'qiydi, xohlasangiz izoh doimiy qoida bo'lib qoladi. **«✅ Tasdiqlash» bosilgandagina** Оприходование yaratiladi. Buyruqlar: `/kirim`, `/kirim_guruh`, `/kirim_izoh`, `/kirim_izohlar`, `/kirim_tarix` (nazorat), `/kirim_lugat`, `/kirim_unut`. Rasmni botga «kirim» izohi bilan yuborish ham mumkin. Sozlamalar: `KIRIM_CHATS`, `KIRIM_NOTIFY_IDS`, `KIRIM_ORG_KEYWORDS`, `KIRIM_STORE_KEYWORDS` (bo'sh — /setup dagi tanlov).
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
├── chain_orders.py     # zanjir (Excel) zakazlari: o'qish → kontragent → to'g'ridan-to'g'ri otgruzka (zakazsiz)
├── kirim.py            # Snabjeniya: nakladnoy rasmi → Оприходование (tasdiq bilan)
├── backup.py           # bazani Telegramga zaxiralash / tiklash (BACKUP_AT)
├── debt_report.py      # muddati o'tgan qarzdorlar (haftalik eslatma, /qarzlar)
├── handlers/
│   ├── common.py       # admin filtri, klaviaturalar, matn formatlash
│   ├── start.py        # /start, /help, menyu
│   ├── setup.py        # /setup — standart tashkilot/ombor
│   ├── chooser.py      # tashkilot / ombor / to'lov turini tanlash
│   ├── zaxira.py       # /zaxira va /tiklash — baza zaxirasi
│   ├── manual.py       # qo'lda hujjat, /search, /stock
│   ├── chain.py        # Excel zakaz fayli, /zanjir, «🔁 Qayta urinish»
│   ├── quti.py         # /quti — «1 quti = nechta dona»
│   ├── ship_cb.py      # avto-otgruzka: ✅/❌ tugmalari, /webhook buyruqlari
│   └── zakaz.py        # AVTOMATIK buyurtma oqimi + tasdiqlash
├── webapp/             # Mini App
│   ├── api.py          # aiohttp server: sahifa, /health va JSON API
│   ├── ship_api.py     # zakaz / otgruzka / mijozlar API + MoySklad webhook (/ms-webhook)
│   ├── auth.py         # Telegram initData imzosini tekshirish
│   └── static/         # ilovaning o'zi (build kerak emas)
│       ├── index.html  # faqat belgilash: fayllarni tartib bilan ulaydi
│       ├── app.css     # ko'rinish va ranglar (:root blokida)
│       └── js/         # 01-asos … 08-start: oddiy <script> fayllar, raqam tartibida yuklanadi
├── stock_alert.py      # kam qolgan / tugagan tovarlar: kunlik eslatma va /kamqoldi
├── tests/              # pytest testlar (internet va haqiqiy kalitlar kerak emas)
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

**Telegram tugmalari:** savatda mahsulot bo'lsa pastda Telegramning o'z **«Yaratish ✓»** tugmasi chiqadi; zakaz/mijoz tafsiloti, Feed Up va Viloyat oynasida tepadagi **«Orqaga»** ishlaydi; savat to'la bo'lsa ilovani yopishda tasdiq so'raladi; ☀/🌙 tanlovi Telegram bulutida ham saqlanadi (telefon va kompyuterda bir xil). Eski Telegram'da ilovadagi o'z tugmalari ishlaydi.

**Fayllar:** ilova `webapp/static/` da `index.html` + `app.css` + `js/01-…08-*.js` ga bo'lingan (build kerak emas). Hammasi oddiy `<script>` — umumiy o'zgaruvchilarni bo'lishadi va raqam tartibida yuklanadi, shuning uchun yangi faylni `index.html` ga to'g'ri joyga qo'shing. Server fayllarni `/static/...?v=<belgi>` bilan beradi: deploy'dan keyin Telegram yangi kodni darrov oladi.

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
>
> 💾 **Zaxira (muhim!):** viloyat lug'ati, filiallar, standartlar va izoh lug'ati ham shu bazada. Shu sababli bot har kuni
> `BACKUP_AT` (standart 03:00, Toshkent) da bazani adminlarga fayl qilib yuboradi, `/zaxira` — hoziroq yuboradi.
> Deploy'dan keyin baza bo'sh qolsa bot o'zi eslatadi: zaxira fayliga **javob qilib `/tiklash`** yozing → «✅ Ha, tiklash».
> Eng ishonchli yo'l — Render'da pullik **Disk** ulab, `DB_PATH=/data/bot.db` qilish.

### 🎨 Dizayn

Ilova yumaloq katta kartochkalar, yumshoq soyalar va pastdagi suzuvchi menyu bilan qurilgan:
- **Hujjat turi** (Kirim / Chiqim / Списание) — rangli plitkalar.
- **Mahsulot qidiruvi** — gorizontal kartochkalar (rasm bo'lmasa, nomning bosh harfi pastel fonda), "+" tugmasi bilan.
- **Savat** — miqdor tugmalari, summa va to'q "Jami" paneli.
- **Qoldiq** — yashil/qizil belgilar (0 va minus qizil).
- **Tarix** — hujjat turi belgisi, kim yaratgani va manba.
- Hujjat yaratilganda kichik animatsiya (qulay emas bo'lsa, tizim sozlamasi bilan o'chadi).

Ranglar `webapp/static/app.css` boshida (`:root` blokida) bitta joyda. 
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
oddiy tovarlar — odatdagi nakladnoy («Точка», zakaz sanasi), 6 oylik tovarlar — **alohida nakladnoy**: holati **«Не оплачено»** (izohga hech narsa yozilmaydi),
sanasi — **otgruzka qilingan kun**. Zakazda faqat 6 oylik tovar bo'lsa — bitta nakladnoy («Не оплачено»). Ikkalasi bir zakazga bog'langan.
Ikkinchi nakladnoy yaratilmasa, birinchisi ham o'chiriladi (qayta urinish toza bo'lsin); o'chirib bo'lmasa, qaysi nakladnoy qolgani xabarda aytiladi.
Mini App, Telegram tugmasi va avto-otgruzka — hammasida bir xil ishlaydi. Viloyat va Excel buyurtmalarga tegmaydi.
Tashkilot tovariga qarab (`LONG_SHELF_ORGS`): yogurt (Пробиотик) — **ЧП "HASANOV GOODS"**, птичье молоко — **ООО "UNIGEL BIZNES"**; ikkalasi bo'lsa — ikkita 6 oylik nakladnoy. Tashkilot topilmasa yoki MoySklad rad etsa — zakaz tashkiloti qoladi (izohda ogohlantirish).

Sozlamalar (ixtiyoriy): `LONG_SHELF_KEYWORDS` (`птичье молоко,пробиотик`), `LONG_SHELF_STATE` (`Не оплачено`), `LONG_SHELF_SPLIT=0` — o'chirish.
MoySklad'da otgruzka holatlari orasida «Не оплачено» bo'lishi kerak, aks holda xabar chiqadi.

### 📦 Excel buyurtmalar (do'kon zanjiri, masalan «Теген»)

Botga buyurtma faylini (.xls/.xlsx) yuboring — bir nechtasini birdan (albom) ham mumkin. Bot har fayl uchun:
1. **Kontragent** = fayldagi do'kon nomi («13 Наманган»). Topilmasa yaratiladi (manzil va «Компания» tegi bilan) va buyurtma **kutishda** qoladi.
2. Siz MoySklad'da kontragentga **narx turini** belgilaysiz, so'ng `/excel` → **▶️ Kutayotganlarni otgruzka qilish** (faylni qayta yuborish shart emas; qayta yuborsangiz ham bo'ladi).
3. **Narx** — fayldan emas (u har faylda har xil), kontragentning narx turi bo'yicha mahsulot narxi. Narx topilmasa otgruzka **qilinmaydi**.
4. Mahsulot **shtrix-kod** bo'yicha topiladi (keyin artikul/kod, keyin aniq nom). Topilmasa yoki ikkita chiqsa otgruzka qilinmaydi — yarim buyurtma yaratilmaydi.
5. **«Заказ покупателя» yaratilmaydi** — Feed Up kabi to'g'ridan-to'g'ri «Отгрузка» qilinadi (holat «Договор», «Тип оплаты» «Перечисление», yetkazish sanasi izohda). Miqdorlar aynan fayldagidek. Avval ochilib otgruzkasi chiqmagan eski zakazlar «🔁 Qayta urinish» bilan avvalgidek zakaz orqali otgruzka qilinadi. `CHAIN_AUTO_SHIP=0` — eski tartib: faqat zakaz ochiladi.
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

### 🎨 Ranglar: 10 ta mavzu
Ilova har ochilganda 10 ta mavzudan biri tasodifiy tanlanadi (oldingisi takrorlanmaydi): Lavanda, Zumrad, Okean,
Grafit + Laym, Anor, Quyosh, Osmon, Lola, Dengiz, Qahva. Har birida o'z ranglari, shrifti (Google Fonts), ikonka uslubi
va burchaklari bor. Sarlavhadagi **🎨 (palitra)** tugmasi navbatdagi mavzuga o'tkazadi, ☀/🌙 esa qorong'i rejimni
yoqadi (urg'u ranglari mavzudan olinadi). Asosiy (Lavanda) ranglar `webapp/static/app.css` boshidagi `--navy`, `--cream`,
`--coral`, `--vio` o'zgaruvchilarida, qolganlari `html[data-skin="..."]` bloklarida; ro'yxat `index.html` dagi `SKINS`.
`tests/test_palette.py` har bir mavzuda matn o'qilishini tekshiradi.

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

**Buyruqlar:** `/start`, `/help`, `/setup`, `/search nom`, `/stock nom` (ombor tanlash tugmalari chiqadi), `/kamqoldi` (kam qolgan tovarlar)

---

## 🧪 Testlar

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Testlar MoySklad, Claude va Telegram'ni soxta (mock) qiladi — internet va kalit kerak emas.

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

## 📑 Zanjir (Excel) zakazlari

Zanjir do'konlaridan (masalan «Теген») keladigan Excel zakazni (`.xls` / `.xlsx`) botga shunchaki yuborasiz — qolganini bot qiladi.

**Oqim:** fayl o'qiladi → kontragent topiladi: avval do'kon **raqami** bo'yicha (Excel'dagi «28 Чирчик микрорайон-1» ↔ MoySklad'dagi «T28 ТЕГЕН ВЕСНА»), so'ng nom bo'yicha; topilmasa «Компания + Название магазина» nomi bilan **yaratiladi** →
mahsulotlar shtrixkod bo'yicha topiladi → narx **faqat MoySklad'dagi kontragentning narx turidan** olinadi (fayldagi «Цена закупки» hisobga olinmaydi) →
zakaz pokupatelya ochiladi → mavjud avto-otgruzka mantig'i otgruzka yaratadi (tashkilot qoidasi, Green life ombori, «Точка» holati, «Тип оплаты»).

**Narx sozlash tartibi:** yangi do'kon birinchi marta kelganda bot kontragentni yaratadi, lekin zakazni OCHMAYDI.
MoySklad'da kontragent kartochkasiga «Тип цен» ni belgilang va mahsulotlarda shu narx turi bo'yicha narx qo'ying →
botdagi **«🔁 Qayta urinish»** tugmasini bosing (faylni qayta yuborish shart emas). `/zanjir` — kutayotgan va oxirgi zakazlar,
«Hammasini qayta urinish» tugmasi bilan hammasini birdan ishga tushirish mumkin.

**Qoldiq tenglashtirish (`/ostatka`):** «ОСТАТОК ...» sarlavhali ro'yxatni (`Клубника-34 дона`; sarlavhalar BOSH HARFDA) matn qilib yuboring. Bot MoySklad mahsulotlariga moslaydi, standart ombordagi qoldiq bilan solishtirib **reja ko'rsatadi** (hech narsa o'zgarmaydi). «✅ Tenglashtirish» bosilgach: ro'yxatdagi son ombordagidan kam bo'lsa — списание, ko'p bo'lsa — оприходование yaratiladi. Aniq emas/topilmagan/miqdorsiz qatorlar alohida ko'rsatiladi; «🧪 Sinab ko'rish» hujjat yaratmaydi.
>
> **ZIP:** ko'p zakaz faylini bitta ZIP qilib yuborish mumkin (60 tagacha .xls/.xlsx, 50 MB gacha): bot hammasini ketma-ket ishlaydi va oxirida bitta umumiy xabar beradi; buzilgan yoki takror fayl qolganlarini to'xtatmaydi.
>
> **Mahsulot topish:** eslab qolingan moslik → shtrixkod → SKU → nom (brend so'zi, masalan «UNIGEL», farqi hisobga olinmaydi: «UNIGEL ПТИЧЬЕ МОЛОКО БАНАН 160 ГР.» = «Птичье молоко Банан 160 гр.»). Nom bo'yicha topilsa shtrixkod eslab qolinadi — keyingi zakazlar (boshqa filiallar ham) darrov topadi. Bir nechta nomzod bo'lsa yoki ta'm/og'irlik farq qilsa — taxmin qilinmaydi.
>
> **Limit:** ko'p fayl bir vaqtda kelsa zakazlar navbat bilan ishlanadi; MoySklad 429 (so'rovlar limiti) bersa bot o'zi kutib qayta urinadi.
>
> **Himoya:** bir xil zakaz raqami ikki marta ochilmaydi; narxi yo'q, mahsuloti topilmagan yoki kontragenti noaniq zakaz ochilmaydi va sababi aytiladi;
otgruzka xato bersa zakaz saqlanadi va qayta urinishda takror ochilmaydi. Qoldig'i nol yoki minus mahsulot ham yuboriladi.

**Sozlama:** `CHAIN_AUTO_SHIP=0` — faqat zakaz ochiladi, otgruzka qo'lda (standart `1`).
Kod: `chain_orders.py` (mantiq), `handlers/chain.py` (Telegram), testlar: `tests/test_chain_orders.py`.
Eski `.xls` uchun `xlrd`, `.xlsx` uchun `openpyxl` kerak (`requirements.txt` da bor).


---

## 👷 Ishchilar (WORKER_IDS)

`WORKER_IDS` (vergul bilan) — faqat **Viloyat** nakladnoyi yozadigan ishchilar. Ular Mini App'da Viloyat, Otgruzka va Abarotni
ko'radi, lekin zakaz/otgruzkani o'zgartira olmaydi (server 403 qaytaradi). Telegramda zakaz xabarlari tugmasiz keladi.
Viloyat sozlamalari: `VILOYAT_PRICE_TYPE`, `VILOYAT_PAYMENT`, `VILOYAT_STATE`, `VILOYAT_STATE_KOND`, `VILOYAT_ORG_KEYWORDS`, `VILOYAT_STORE_KEYWORDS`.

## 🧹 Skladchi (xoztovarlar qoldig'i)

Skladchi Mini App'da faqat ikki bo'limni ko'radi: **Sanash** va **Abarot**. Narx, qarz, zakaz, hujjat va admin buyruqlari unga yopiq (server 403 qaytaradi).
- **Sanash**: o'z omborida, faqat ruxsat etilgan guruhdagi mahsulotlar. Haqiqiy sonni yozadi yoki **«Tugadi»** ni bosadi (0).
  **«📋 Guruhdagi tovarlar»** — ombordagi qoldig'i bor barcha guruh tovarlari ro'yxati. Saqlashdan oldin farq ko'rsatiladi,
  tasdiqlansa kunlik Списание / Оприходование hujjatiga yoziladi (`counting.py`). Boshqa skladdan Перемещение — faqat admin.
- **Abarot**: filiallar kun bo'yicha nima olgani (zakazni ochmaydi).

Sozlash botda (admin): `/skladchi` — holat; `/skladchi qosh ID`, `/skladchi ochir ID`, `/skladchi guruh Хозтовары`
(`/skladchi guruh` — MoySklad guruhlari ro'yxati), `/skladchi ombor NOM` (`-` — hammasi). ID: skladchi botga /start yozsa, bot ko'rsatadi.
`.env` dagi `SKLADCHI_IDS`, `SKLAD_GURUH`, `SKLAD_OMBOR` boshlang'ich qiymat; botda o'zgartirilgani ustun. Kod: `sklad.py`, `handlers/skladchi.py`.

## 💰 Mini App: qarzni yopish

Mijoz → mijoz sahifasi → **«💰 To'lov (qarzni yopish)»**: jami qarz va eski-yangi bo'yicha taqsimot ko'rinadi; 1/3/6 oy, 1 yil, hammasi yoki aniq summa
tanlanadi (eng eski nakladnoydan boshlab yopiladi), naqd (Приходный ордер) yoki bank (Входящий платёж). Faqat adminlar. `DEBT_LIVE=0` — sinov: hujjat yaratilmaydi.
Viloyat qoidalari (tashkilot, ombor, to'lov turi, holat) endi bitta joyda — `viloyat.py` (Mini App ham, chat ham shundan foydalanadi).

## 🏪 «Точка» qarzini bosqichma-bosqich yopish (`/tochka_hisobot`)

Faqat adminlar. Faqat «Точка» statusidagi otgruzkalar; «Не оплачено», «Оплачено» va boshqalarga tegilmaydi; har otgruzka alohida ПКО bilan.
Tartib: `/tochka_hisobot` → `/tochka_bolish` → `/tochka_ortiqcha` → `/tochka_taqsimlash` → `/tochka_yopish`.

- `/tochka_hisobot [2026-01-01]` — hech narsa o'zgartirmaydi: xulosa + CSV fayllar, har bosqich tugmasi bilan.
- Har yozuvchi bosqich avval rejani (soni, summasi, CSV) ko'rsatadi, «✅ Bajarish» bosilmaguncha ishlamaydi; o'chirish bor joyda ikkinchi tasdiq.
  Bosilganda MoySklad qayta o'qiladi: reja o'zgargan bo'lsa hech narsa qilinmaydi, yangi reja ko'rsatiladi.
- `/tochka_yopish hammasi` — tochkaning haqiqiy qarziga qaramay hammasi. `/tochka_qaytarish` — faqat «yopish» yaratgan ПКОlarni o'chiradi.
- Yaratilgan ПКОlarga izoh yozilmaydi: qaysi ПКОni bot yaratgani `tochka_pko` jadvalida (eski skriptnikilar `#tochka-yopish` / `#tochka-bolish` izohidan taniladi).
- O'chirilgan/o'zgartirilgan har hujjatning nusxasi `tochka_backup`, amallar `tochka_actions` jadvalida: `/tochka_tarix` fayl qilib yuboradi.
- Yozuvchi so'rov xato bersa takrorlanmaydi: MoySklad qayta o'qilib, natija tekshiriladi.
- Har kuni `TOCHKA_CLOSE_REPORT_AT` (09:15) da faqat xulosa keladi (ish bo'lsa); `/tochka_kunlik on|off`. `DEBT_LIVE=0` — sinov rejimi.

## 📅 Ostatka sanasi

Ostatka ro'yxatini yuborgach reja xabarida «📅 Hujjat sanasi» ko'rinadi. Standart — hozirgi vaqt. Kechagi ro'yxat bo'lsa
«📅 Kechagi sana bilan» tugmasini bosing yoki ro'yxat sarlavhasiga sana yozing («ОСТАТОК 12.12» yoki «ОСТАТОК кеча»):
списание/оприходование hujjatlari shu kunning 23:59 (Toshkent) vaqti bilan yaratiladi. Farq hozirgi qoldiqqa qarab hisoblanadi.

## 🍰 Viloyat: bitta yuk xati = bitta nakladnoy

Yuk xatida `VILOYAT_KOND_PRODUCTS` dagi tovar (standart: «Чизкейк (12-шт.)») bo'lsa — butun xat bitta **konditor** nakladnoyi («Не оплачено»).
Bo'lmasa — butun xat bitta **viloyat** nakladnoyi («Вилоят»). Ro'yxatga faqat nakladnoyni konditorga aylantiradigan tovarlarni yozing
(jem, topping kabilarni YOZMANG, aks holda ular bor xat ham konditorga ketadi).


## 👥 Guruh buyurtmalari (Telegram guruhidan MoySklad zakazi)

Guruhni bot emas, **sizning shaxsiy Telegram profilingiz** o'qiydi (guruhga hech kimni qo'shish shart emas).
Xabar buyurtma bo'lsa (kim, nima, qancha), mahsulot va kontragentni MoySklad'dan topadi, bot orqali sizga
xabar beradi va rejimga qarab zakaz yaratadi. Profilingiz guruhga **hech narsa yozmaydi**, xabarlarni
«o'qildi» qilmaydi, faqat o'qiydi (`user_reader.py`).

**Ulash:**
1. my.telegram.org → telefon raqamingiz bilan kiring → **API development tools** → ilova yarating
   (nomi ixtiyoriy). `api_id` va `api_hash` ni oling.
2. O'z kompyuteringizda: `pip install telethon` va `python telegram_login.py`. U api_id, api_hash,
   telefon va Telegram yuborgan kodni so'raydi va oxirida uzun **TG_SESSION** satrini chiqaradi.
3. Render → Environment: `TG_API_ID`, `TG_API_HASH`, `TG_SESSION` qo'shing va qayta deploy qiling.
4. Bot bilan shaxsiy chatda `/guruh_tanlash` — profilingizdagi guruhlardan keraklisini bosing (✅).
   `/guruhlar` — tanlangan guruhlar, rejim va profil ulanishi holati.

**Ikkinchi profil (ixtiyoriy):** `telegram_login.py` ni ikkinchi raqam bilan yana bir marta ishga tushiring
(o'sha api_id / api_hash bilan bo'ladi) va chiqqan satrni `TG_SESSION_2` ga qo'ying (uchinchisi — `TG_SESSION_3`).
`/guruh_tanlash` ikkala profildagi guruhlarni bitta ro'yxatda ko'rsatadi, `/guruhlar` har bir profil holatini.
Ikkala profil bitta guruhda bo'lsa, buyurtma ikki marta kelmaydi; profillaringizning o'z xabarlari tekshirilmaydi.

⚠️ **TG_SESSION profilingizga to'liq kirish kaliti.** Uni chatga, GitHub'ga, kodga yozmang, hech kimga bermang;
faqat Render Environment'da saqlang (`.gitignore` `.env` va `*.session` fayllarini chiqarmaydi).
Bekor qilish: Telegram → Sozlamalar → Qurilmalar → «MoySklad buyurtma o'quvchi» seansini tugating.
Telegram avtomatlashtirilgan shaxsiy profillarga ba'zan cheklov qo'yishi mumkin; shu sababli o'quvchi faqat o'qiydi.

**Sozlamalar (.env / Render Environment):**

| O'zgaruvchi | Standart | Ma'nosi |
|---|---|---|
| `TG_API_ID`, `TG_API_HASH` | — | my.telegram.org dan |
| `TG_SESSION` | — | `telegram_login.py` chiqargan satr (maxfiy!) |
| `TG_SESSION_2`, `TG_SESSION_3` | — | ixtiyoriy: 2- va 3-profil satri (maxfiy!) |
| `GROUP_ORDER_MODE` | `test` | `test` — faqat xabar beradi, hech narsa yaratilmaydi; `confirm` — sizga qoralama keladi, «✅ Tasdiqlash» bosilganda zakaz yaratiladi; `auto` — hammasi aniq topilsa zakaz o'zi yaratiladi, bo'lmasa `confirm` kabi so'raladi |
| `GROUP_ORDER_CHATS` | — | guruh ID lari vergul bilan (`/guruh_tanlash` o'rniga) |
| `GROUP_NOTIFY_IDS` | `ADMIN_IDS` | xabar kimga boradi (tasdiqlash tugmalari — ro'yxatdagi birinchi adminga) |
| `GROUP_ORDER_STATE` | — | zakaz holati (masalan `Новый`); bo'sh = MoySklad standarti |
| `GROUP_PREFILTER` | `1` | raqam yoki miqdor so'zi (ta, dona, quti, шт...) yo'q matnlar AI'ga yuborilmaydi |
| `GROUP_SKIP_STAFF` | `1` | adminlar va ishchilarning guruhdagi xabarlari tekshirilmaydi (sizning o'z xabarlaringiz ham) |

**Kontragent qanday topiladi:** xabarda yozilgan do'kon/mijoz nomi → shu odam uchun avval eslab qolingan
kontragent → yozgan odamning Telegram ismi. Topilmasa sizdan «➕ Kontragent yaratish» bilan so'raladi.
Zakaz bir marta yaratilgach, o'sha odam keyingi safar nomini yozmasa ham kontragenti eslab qolingan bo'ladi.

Zakaz izohiga guruh nomi, yozgan odam va xabarning boshi yoziladi.
## ✂️ Eski nakladnoylarni 6 oylik tovar bo'yicha ajratish (`/ajrat`)

MoySklad'da allaqachon yaratilgan nakladnoylar ichidagi «Птичье молоко» / «Пробиотик» tovarlarni alohida nakladnoyga chiqaradi (adminlar uchun).

```
/ajrat Межик сити 01.10.2026 15.12.2026
```

1. Bot kontragentni topadi (bir nechta bo'lsa — aniqroq yozishni so'raydi) va davrdagi (Toshkent sanasi bilan) nakladnoylarni tekshiradi. Sanalar berilmasa — oxirgi 6 oy.
2. **Ko'rib chiqish** chiqadi (hech narsa o'zgarmaydi): qaysi nakladnoyda qaysi tovar ajraladi. «✅ Ajratish» bosilgandagina ishlaydi.
3. Har bir nakladnoy uchun: asl nakladnoyda faqat qolgan tovarlar qoladi (raqam, holat, sana o'zgarmaydi); 6 oylik tovarlar uchun **yangi nakladnoy** — xuddi shu sana-vaqt, shu zakazga bog'langan, holati `LONG_SHELF_STATE` («Не оплачено»), izoh bo'sh.

**Tashkilot** (`LONG_SHELF_ORGS`, standart `пробиотик=hasanov goods;птичье молоко=unigel biznes`): yangi nakladnoy tovariga qarab shu tashkilot nomidan, uning asosiy hisob raqami bilan yaratiladi; ikkala tovar bo'lsa — ikkita nakladnoy. Faqat 6 oylik tovarli nakladnoyda (🔄) holat «Не оплачено» ga, tashkilot tovariga moslab o'zgartiriladi (ikki tashkilot tovari bo'lsa — ajratiladi; eski tashkilot shartnomasi mos kelmasa olib tashlanadi). Tashkilot topilmasa hech narsa o'zgartirilmaydi.

**Istisno tochkalar** (`LONG_SHELF_EXEMPT`, «;» bilan, nom yoki MoySklad id; standart: Аэропорт (Cono); Аэропорт Duty Free; Аэропорт Прилёт (Cono); Чиланзар (Cono) Integro; Чиланзар (Cono) Хокимият): bu tochkalarda Птичье молоко / Пробиотик ajratilmaydi va tashkiloti o'zgartirilmaydi — avto-otgruzkada ham, `/ajrat`da ham.

Xavfsizlik: to'langan nakladnoy (Оплачено > 0) tegilmaydi; faqat 6 oylik tovarli nakladnoy ajratilmaydi; yangi nakladnoy yaratilmasa asl nakladnoy tovarlari qaytariladi; qayta ishga tushirish xavfsiz (ikkinchi marta ajratilmaydi). Tovar ro'yxati — `LONG_SHELF_KEYWORDS`.
