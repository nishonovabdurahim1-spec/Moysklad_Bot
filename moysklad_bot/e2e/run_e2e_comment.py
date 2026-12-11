"""Izoh lug'ati (Zakaz → Izoh tekshiruvi → O'rgatish) ni haqiqiy brauzerda sinash.

    python e2e/run_e2e_comment.py [loyiha_yo'li] [skrinshotlar_papkasi]
"""
import asyncio, json, os, sys, tempfile, threading, time
from pathlib import Path

PROJECT = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parent.parent)
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "e2e_shots")
OUT.mkdir(parents=True, exist_ok=True)
TOKEN = "123:e2e-token"
os.environ.update(TELEGRAM_BOT_TOKEN=TOKEN, MOYSKLAD_TOKEN="x", ANTHROPIC_API_KEY="x", ADMIN_IDS="1",
                  DB_PATH=str(Path(tempfile.mkdtemp()) / "e2e.db"))
sys.path.insert(0, PROJECT)
from aiohttp import web
from tests.helpers import make_init_data, ms_row
import abarot, database, draft_store, moysklad_api, services
from webapp import api as wapi
database.init_db()

CATALOG = [ms_row("product", "P1", "Горилла 12 шт", salePrices=[{"value": 1500000}]),
           ms_row("product", "P2", "Кола 0.5 л", salePrices=[{"value": 600000}])]

def _key(s): return s.lower().replace("ё", "е")
async def search_products(q, limit=5):
    import feedup
    kq = feedup.to_cyr(_key(q))
    return [r for r in CATALOG if kq in feedup.to_cyr(_key(r["name"])) or _key(q) in _key(r["name"])][:limit]
async def no_uoms(): return {}
async def orgs(): return [ms_row("organization", "O1", "Org One")]
async def stores(): return [ms_row("store", "S1", "Main ombor")]
async def noattrs(dt): return []
for mod, name, fn in [(moysklad_api, "search_products", search_products), (wapi, "search_products", search_products),
                      (services, "search_products", search_products), (abarot, "_uoms", no_uoms),
                      (draft_store, "list_organizations", orgs), (draft_store, "list_stores", stores),
                      (draft_store, "list_attributes", noattrs)]:
    setattr(mod, name, fn)

loop = asyncio.new_event_loop()
def serve():
    asyncio.set_event_loop(loop)
    runner = web.AppRunner(wapi.create_app(bot_token=TOKEN, admin_ids={1}))
    loop.run_until_complete(runner.setup())
    loop.run_until_complete(web.TCPSite(runner, "127.0.0.1", 8766).start())
    loop.run_forever()
threading.Thread(target=serve, daemon=True).start(); time.sleep(0.7)

from playwright.sync_api import sync_playwright
def tg_js(init):
    return ("window.Telegram={WebApp:{initData:%r,ready(){},expand(){},showConfirm(t,cb){window.__confirm=t;cb(true)},"
            "HapticFeedback:{notificationOccurred(){},impactOccurred(){}}}};" % init)

ok = lambda cond, msg: (print(("PASS " if cond else "FAIL ") + msg), cond or sys.exit(1))
with sync_playwright() as p:
    exe = os.environ.get('E2E_CHROMIUM') or None
    b = p.chromium.launch(executable_path=exe, args=json.loads(os.environ.get('E2E_CHROMIUM_ARGS', '[]')) if exe else [])
    ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
    page = ctx.new_page(); errors = []
    page.on("pageerror", lambda e: errors.append(str(e))); page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.route("https://telegram.org/js/telegram-web-app.js",
               lambda r: r.fulfill(body=tg_js(make_init_data(TOKEN, 1)), content_type="application/javascript"))
    page.route("https://fonts.googleapis.com/**", lambda r: r.fulfill(body="", content_type="text/css"))
    page.route("https://fonts.gstatic.com/**", lambda r: r.abort())
    page.goto("http://127.0.0.1:8766/"); page.wait_for_selector(".nav")

    page.locator(".nav .tab", has_text="Zakaz").click()
    page.get_by_role("button", name="💬 Izoh tekshiruvi").click()
    page.wait_for_selector('[data-k="cmtext"]')
    page.fill('[data-k="cmtext"]', "Gorila 2 блок\nКола 0.5 24шт")
    page.click("#cmcheck"); page.wait_for_timeout(1500); page.wait_for_selector(".cmitem")
    items = page.locator(".cmitem")
    ok(items.count() == 2, "2 ta qator tekshirildi")
    ok("❌" in items.nth(0).inner_text() and "🎓 O'rgatish" in items.nth(0).inner_text(), "noma'lum «Gorila» ❌ va O'rgatish tugmasi")
    ok("✅" in items.nth(1).inner_text() and "Кола 0.5 л" in items.nth(1).inner_text(), "«Кола 0.5» o'zi topildi")
    page.screenshot(path=str(OUT / "c1_tekshiruv.png"))

    items.nth(0).locator(".cmteach").click(); page.wait_for_selector('[data-k="cmq"]')
    ok(page.locator('[data-k="cmphrase"]').input_value() == "Gorila", "o'rgatish: so'z oldindan to'ldirildi")
    page.fill('[data-k="cmq"]', "горилла"); page.wait_for_selector(".cmitem .row")
    page.screenshot(path=str(OUT / "c2_orgatish.png"))
    page.locator(".cmitem .row").first.click()
    ok("Горилла 12 шт ✕" in page.locator(".cmitem").nth(0).inner_text(), "mahsulot tanlandi")
    page.fill('[data-k="cmper"]', "12")
    page.click("#cmsave"); page.wait_for_selector(".toast")
    page.wait_for_function("document.querySelectorAll('.cmitem')[0].innerText.includes('Lug')")
    first = page.locator(".cmitem").nth(0).inner_text()
    ok("✅" in first and "📚 Lug'atdan: Горилла 12 шт" in first and "24 dona" in first, "o'rgatilgach: lug'atdan topildi, 2 blok = 24 dona")
    page.screenshot(path=str(OUT / "c3_orgatilgan.png"))
    ok(database.comment_aliases_all()[0]["per"] == 12.0, "bazada saqlandi (per=12)")

    page.click("#cmlist"); page.wait_for_selector(".card .row .name")
    ok("Gorila" in page.locator("#cmlist ~ div").first.inner_text() or "Gorila" in page.inner_text("#app"), "lug'at ro'yxatida ko'rinadi")
    page.screenshot(path=str(OUT / "c4_royxat.png"))
    page.locator('button[aria-label="Gorila ni o\'chirish"]').click()
    page.wait_for_function("document.querySelectorAll('.cmitem')[0].innerText.includes('❌')")
    ok(database.comment_aliases_all() == [] and "O'rgatilmagan" not in page.inner_text("#app") and "Hali hech narsa o'rgatilmagan" in page.inner_text("#app"), "o'chirildi: lug'at bo'sh, qator yana ❌")
    ok("null" not in page.inner_text("#app") and "undefined" not in page.inner_text("#app"), "'null'/'undefined' yo'q")
    real_errors = [e for e in errors if not any(c in e for c in ("403", "401", "502"))]    # 502: MoySklad (sinov muhitida tarmoq yo'q) — Zakaz ro'yxati
    ok(not real_errors, f"brauzer konsolida xato yo'q {real_errors}")
    b.close()
print("E2E COMMENT OK")
