"""Mini App ni haqiqiy brauzerda (Playwright) sinash: butun foydalanuvchi oqimi + skrinshotlar.

Ishlatish (ixtiyoriy, faqat dasturchi uchun):
    pip install playwright && playwright install chromium
    python e2e/run_e2e.py
"""
import asyncio, os, sys, tempfile, threading, time
from pathlib import Path

PROJECT = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent.parent)
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "e2e_shots")
OUT.mkdir(parents=True, exist_ok=True)
TOKEN = "123:e2e-token"
os.environ.update(TELEGRAM_BOT_TOKEN=TOKEN, MOYSKLAD_TOKEN="x", ANTHROPIC_API_KEY="x", ADMIN_IDS="1",
                  DB_PATH=str(Path(tempfile.mkdtemp()) / "e2e.db"))
sys.path.insert(0, PROJECT)
from aiohttp import web
from tests.helpers import make_init_data, ms_row, PAYMENT_NAMES
import database, draft_store, services
from webapp import api as wapi
database.init_db()

created = []
PRODUCTS = {
    "fanta": [ms_row("product", "P1", "Fanta 0.5 L", article="F-05", salePrices=[{"value": 650000}]),
              ms_row("product", "P2", "Fanta 1.5 L", article="F-15", salePrices=[{"value": 1200000}])],
    "evil": [ms_row("product", "P9", "<img src=x onerror=window.__xss=1>", salePrices=[{"value": 100}])],
}
CPS = {"akmal": [ms_row("counterparty", "C1", "Akmal Savdo")]}

async def orgs(): return [ms_row("organization", "O1", "Org One"), ms_row("organization", "O2", "Org Two")]
async def stores(): return [ms_row("store", "S1", "Main ombor"), ms_row("store", "S2", "Second ombor")]
async def attrs(dt):
    return [{"name": "Тип оплаты", "type": "customentity", "required": True, "meta": {"href": "a", "type": "attributemetadata"},
             "customEntityMeta": {"href": "https://x/ce/CE1"}}] if dt == "demand" else []
async def values(h): return [ms_row("customentity", f"v{i}", n) for i, n in enumerate(PAYMENT_NAMES)]
async def products(q, limit=5): return PRODUCTS.get(q, [])
async def cps(q, limit=5): return CPS.get(q, [])
async def mkcp(name): return ms_row("counterparty", "CNEW", name)
async def create(**kw):
    created.append(kw); return {"id": "D1", "name": "00123"}
async def get_stock(product_id=None, store_id=None): return [{"stock": {"S1": 3, "S2": 40}.get(store_id, 43)}]
for mod, name, fn in [(draft_store, "list_organizations", orgs), (draft_store, "list_stores", stores),
                      (draft_store, "list_attributes", attrs), (draft_store, "list_custom_entity_values", values),
                      (wapi, "search_products", products), (wapi, "search_counterparty", cps),
                      (wapi, "create_counterparty", mkcp), (wapi, "create_document", create),
                      (services, "search_products", products), (services, "get_stock", get_stock)]:
    setattr(mod, name, fn)

loop = asyncio.new_event_loop()
def serve():
    asyncio.set_event_loop(loop)
    runner = web.AppRunner(wapi.create_app(bot_token=TOKEN, admin_ids={1}))
    loop.run_until_complete(runner.setup())
    loop.run_until_complete(web.TCPSite(runner, "127.0.0.1", 8765).start())
    loop.run_forever()
threading.Thread(target=serve, daemon=True).start(); time.sleep(0.7)

from playwright.sync_api import sync_playwright
def tg_js(init):
    return ("window.Telegram={WebApp:{initData:%r,ready(){},expand(){},showConfirm(t,cb){window.__confirm=t;cb(true)},"
            "HapticFeedback:{notificationOccurred(){},impactOccurred(){}}}};" % init)

ok = lambda cond, msg: (print(("PASS " if cond else "FAIL ") + msg), cond or sys.exit(1))
with sync_playwright() as p:
    # E2E_CHROMIUM — tizimdagi tayyor brauzer yo'li (ixtiyoriy); E2E_CHROMIUM_ARGS — JSON ro'yxat
    import json
    exe = os.environ.get('E2E_CHROMIUM') or None
    b = p.chromium.launch(executable_path=exe, args=json.loads(os.environ.get('E2E_CHROMIUM_ARGS', '[]')) if exe else [])
    ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
    page = ctx.new_page(); errors = []
    page.on("pageerror", lambda e: errors.append(str(e))); page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.route("https://telegram.org/js/telegram-web-app.js",
               lambda r: r.fulfill(body=tg_js(make_init_data(TOKEN, 1)), content_type="application/javascript"))
    page.goto("http://127.0.0.1:8765/"); page.wait_for_selector(".nav")
    ok(page.locator(".tile.on b").inner_text() == "Chiqim", "ilova ochildi, standart: Chiqim")
    page.screenshot(path=str(OUT / "1_bosh.png"))

    sels = page.locator("select")
    ok(sels.nth(0).locator("option").all_inner_texts() == ["Tanlang...", "Org One", "Org Two"], "tashkilotlar ro'yxati")
    ok(sels.nth(1).locator("option").all_inner_texts() == ["Tanlang...", "Main ombor", "Second ombor"], "omborlar ro'yxati")
    ok(sels.nth(2).locator("option").all_inner_texts() == ["Tanlang...", *PAYMENT_NAMES], "Тип оплаты: barcha 5 variant")
    ok(sels.nth(2).input_value() == "v0", "Тип оплаты standart: Без оплаты")

    # bo'sh holatda yuborish -> xato
    page.click("#submit"); page.wait_for_selector(".toast")
    ok("Tashkilot" in page.locator(".toast").inner_text(), "tashkilot tanlanmasa ruxsat yo'q")

    sels.nth(0).select_option(label="Org Two"); sels.nth(1).select_option(label="Second ombor"); sels.nth(2).select_option(label="Оплачено")
    page.click("#submit"); page.wait_for_selector(".toast")
    ok("Kontragent" in page.locator(".toast").inner_text(), "kontragent tanlanmasa ruxsat yo'q")

    page.fill('[data-k="cp"]', "akmal"); page.wait_for_selector(".list .row")
    page.screenshot(path=str(OUT / "2_kontragent.png"))
    page.click(".list .row"); ok(page.locator(".chip").inner_text().startswith("Akmal Savdo"), "kontragent tanlandi")

    page.fill('[data-k="prod"]', "fanta"); page.wait_for_selector(".list .row")
    page.screenshot(path=str(OUT / "3_mahsulot_qidiruv.png"))
    page.locator(".list .row").first.click()
    page.locator(".item .stepper button").nth(1).click(); page.locator(".item .stepper button").nth(1).click()
    ok(page.locator(".item .stepper input").input_value() == "3", "miqdor + tugmasi (1 -> 3)")
    ok(page.locator("#total").inner_text().replace("\xa0", " ").startswith("19 500"), "jami = 3 x 6 500 = 19 500")
    page.fill('[data-k="prod"]', "evil"); page.wait_for_selector(".list .row")
    ok(page.evaluate("window.__xss") is None and "<img" in page.locator(".list .row .pname").inner_text(), "XSS: HTML matn sifatida ko'rsatildi")
    page.locator(".list .row").first.click()
    page.locator(".item").nth(1).locator(".del").click()
    ok(page.locator(".item").count() == 1, "mahsulotni o'chirish")
    page.fill('[data-k="comment"]', "e2e izoh")
    page.screenshot(path=str(OUT / "4_tayyor_hujjat.png"), full_page=True)

    page.click("#submit"); page.wait_for_selector(".done")
    ok("Second ombor" in page.evaluate("window.__confirm") and "Org Two" in page.evaluate("window.__confirm"), "tasdiqlash oynasi tashkilot/ombor ko'rsatdi")
    ok("00123" in page.locator(".done").inner_text(), "hujjat yaratildi (00123)")
    page.screenshot(path=str(OUT / "5_yaratildi.png"))
    kw = created[0]
    ok((kw["organization_id"], kw["store_id"], kw["agent_id"], kw["description"]) == ("O2", "S2", "C1", "e2e izoh"), "serverga to'g'ri ma'lumot ketdi")
    ok(kw["items"] == [{"product_id": "P1", "quantity": 3, "price": 6500.0}], "mahsulot/miqdor/narx to'g'ri")
    ok(kw["attributes"][0]["value"]["meta"]["href"].endswith("/v3"), "Тип оплаты = Оплачено yuborildi")
    ok(len(created) == 1, "bitta hujjat yaratildi")

    page.click(".done button"); page.wait_for_selector(".tiles")
    ok(page.locator(".empty").inner_text() == "Mahsulot qo'shilmagan", "yangi hujjat: savat bo'sh")
    ok(page.locator("select").nth(0).input_value() == "O2", "tashkilot tanlovi saqlanib qoldi")

    # yangi kontragent yaratish
    page.fill('[data-k="cp"]', "newguy"); page.wait_for_selector(".row.create"); page.click(".row.create")
    ok(page.locator(".chip").inner_text().startswith("newguy"), "yangi kontragent yaratildi")

    # Списание: kontragent ham, to'lov turi ham yo'q
    page.click(".tile:nth-child(3)")
    ok(page.locator('[data-k="cp"]').count() == 0 and page.locator(".chip").count() == 0, "Списание: kontragent bo'limi yo'q")
    ok(page.locator("select").count() == 2, "Списание: Тип оплаты yo'q")

    # qoldiq
    page.click(".nav .tab:nth-child(2)"); page.select_option("select", label="Second ombor"); page.fill('[data-k="stock"]', "fanta")
    page.wait_for_selector(".row"); page.screenshot(path=str(OUT / "6_qoldiq.png"))
    ok(page.locator(".row .end").first.inner_text() == "40", "qoldiq: Second ombor = 40")
    ok("null" not in page.inner_text("#app") and "undefined" not in page.inner_text("#app"), "ekranda 'null'/'undefined' matni yo'q")
    page.select_option("select", label="Barcha omborlar"); page.wait_for_function("(document.querySelector('.row .end')||{}).innerText === '43'")
    ok(True, "qoldiq: barcha omborlar = 43")

    # sozlamalar server tomonida saqlandi (chat bilan umumiy)
    time.sleep(0.6)
    page2 = ctx.new_page()
    page2.route("https://telegram.org/js/telegram-web-app.js", lambda r: r.fulfill(body=tg_js(make_init_data(TOKEN, 1)), content_type="application/javascript"))
    page2.goto("http://127.0.0.1:8765/"); page2.wait_for_selector(".nav")
    ok((page2.locator("select").nth(0).input_value(), page2.locator("select").nth(1).input_value()) == ("O2", "S2"), "qayta ochilganda tanlov esda")

    # Telegramsiz ochilsa
    page3 = ctx.new_page()
    page3.route("https://telegram.org/js/telegram-web-app.js", lambda r: r.fulfill(body=tg_js(""), content_type="application/javascript"))
    page3.goto("http://127.0.0.1:8765/"); page3.wait_for_selector(".center")
    ok("Telegram ichida" in page3.locator(".center").inner_text(), "Telegramsiz ochilsa tushuntirish chiqadi")
    # begona foydalanuvchi
    page4 = ctx.new_page()
    page4.route("https://telegram.org/js/telegram-web-app.js", lambda r: r.fulfill(body=tg_js(make_init_data(TOKEN, 777)), content_type="application/javascript"))
    page4.goto("http://127.0.0.1:8765/"); page4.wait_for_selector(".center")
    ok("ruxsat" in page4.locator(".center").inner_text().lower(), "begona foydalanuvchiga ruxsat yo'q")
    real_errors = [e for e in errors if "403" not in e and "401" not in e]
    ok(not real_errors, f"brauzer konsolida xato yo'q {real_errors}")
    b.close()
print("E2E OK")
