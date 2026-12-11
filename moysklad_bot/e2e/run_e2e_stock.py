"""Qoldiq jadvali + yorug'/qorong'i mavzuni haqiqiy brauzerda sinash.

    python e2e/run_e2e_stock.py [loyiha_yo'li] [skrinshotlar_papkasi]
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
import abarot, database, draft_store, moysklad_api
from webapp import api as wapi
database.init_db()

def row(pid, name, stock, reserve=0):
    return {"meta": {"href": f"https://x/entity/product/{pid}", "type": "product"}, "name": name, "stock": stock, "reserve": reserve}
DATA = {"S1": [row("a", "Смесь Ванильная 1 кг", 120, 20), row("b", "Смесь Шоколадная 1 кг", 80), row("c", "Фанта 1.5 л", 4), row("d", "Сироп Мята", 18), row("e", "Какао 1 кг", 9), row("f", "Лимон", 0)],
        "S2": [row("a", "Смесь Ванильная 1 кг", 0), row("b", "Смесь Шоколадная 1 кг", 30), row("c", "Фанта 1.5 л", 10), row("d", "Сироп Мята", 0), row("e", "Какао 1 кг", 3), row("f", "Лимон", 0)],
        "S3": [row("a", "Смесь Ванильная 1 кг", 45), row("b", "Смесь Шоколадная 1 кг", 12), row("c", "Фанта 1.5 л", 0), row("d", "Сироп Мята", 0), row("e", "Какао 1 кг", 0), row("f", "Лимон", 0)]}
async def req(method, path, *, params=None, json_body=None):
    if path == "/report/stock/all":
        return {"rows": DATA.get(params["filter"].rsplit("/", 1)[-1], [])}
    raise moysklad_api.MoySkladError("tarmoq yo'q (sinov)")
moysklad_api._request = req
async def orgs(): return [ms_row("organization", "O1", "Org One")]
async def stores(): return [ms_row("store", "S1", "Green life Склад"), ms_row("store", "S2", "Новый цех Склад"), ms_row("store", "S3", "Сергили Склад")]
async def noattrs(dt): return []
async def nouoms(): return {}
for mod, name, fn in [(draft_store, "list_organizations", orgs), (draft_store, "list_stores", stores),
                      (draft_store, "list_attributes", noattrs), (abarot, "_uoms", nouoms)]:
    setattr(mod, name, fn)

loop = asyncio.new_event_loop()
def serve():
    asyncio.set_event_loop(loop)
    runner = web.AppRunner(wapi.create_app(bot_token=TOKEN, admin_ids={1}))
    loop.run_until_complete(runner.setup())
    loop.run_until_complete(web.TCPSite(runner, "127.0.0.1", 8767).start())
    loop.run_forever()
threading.Thread(target=serve, daemon=True).start(); time.sleep(0.7)

from playwright.sync_api import sync_playwright
def tg_js(init):
    return ("window.Telegram={WebApp:{initData:%r,ready(){},expand(){},showConfirm(t,cb){cb(true)},"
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
    page.goto("http://127.0.0.1:8767/"); page.wait_for_selector(".nav")
    page.locator(".nav .tab", has_text="Qoldiq").click()
    page.wait_for_selector(".stt .tr")

    hd = page.locator(".stt .hd").inner_text()
    ok(all(x in hd for x in ("G.life", "Цех", "Serg.", "Jami")), "ustun sarlavhalari: G.life / Цех / Serg. / Jami")
    ok(page.locator(".stt .tr").count() == 6, "6 ta mahsulot jadvalda (qidiruvsiz ham)")
    ok(page.locator(".seg2.plain button").all_inner_texts() == ["Ko'rish", "Sanash", "Ko'chirish"], "rejim tugmalari emoji'siz")
    first = page.locator(".stt .tr", has_text="Ванильная").inner_text().split()
    ok(first[-4:] == ["120", "0", "45", "165"], f"Ванильная qatori: 120 / 0 / 45 / 165 {first}")
    ok(page.locator(".stt .tr .z").count() >= 5 and page.locator(".stt .tr .lo").count() >= 3, "0 — qizil, kam — sariq")
    page.screenshot(path=str(OUT / "s1_yorug_yopiq.png"))

    page.locator(".stt .tr", has_text="Ванильная").click(); page.wait_for_selector(".stt .row2.open .sbar")
    op = page.locator(".stt .row2.open")
    t = op.inner_text()
    ok("Rezerv: 20" in t and "Mavjud: 145" in t, "ochilgan qator: Rezerv 20, Mavjud 145")
    ok(op.locator(".sbar").count() == 3 and "Green life" in t and "Новый цех" in t and "Сергили" in t, "3 ta ombor bar'i (nomi bilan)")
    ok(op.locator(".trk i").nth(0).evaluate("e=>e.style.width") == "100%" and op.locator(".trk i").nth(1).evaluate("e=>e.style.width") == "0%", "bar uzunligi: eng ko'pi 100%, nol — 0%")
    page.screenshot(path=str(OUT / "s2_yorug_ochiq.png"))

    page.click(".themebtn"); page.wait_for_function("document.documentElement.dataset.theme==='dark'")
    ok(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()") == "#1C1A2E", "qorong'i mavzu yoqildi (--bg qorong'i)")
    ok(page.locator(".stt .row2.open").count() == 1, "mavzu almashganda ochiq qator saqlandi")
    page.screenshot(path=str(OUT / "s3_qorongi_ochiq.png"))
    page.reload(); page.wait_for_selector(".nav")
    ok(page.evaluate("document.documentElement.dataset.theme") == "dark", "mavzu eslab qolindi (reload)")
    page.locator(".nav .tab", has_text="Qoldiq").click(); page.wait_for_selector(".stt .tr")

    page.fill('[data-k="stock"]', "фанта"); page.wait_for_function("document.querySelectorAll('.stt .tr').length===1")
    ok("Фанта" in page.locator(".stt .tr").inner_text(), "qidiruv: faqat Фанта")
    page.fill('[data-k="stock"]', ""); page.wait_for_function("document.querySelectorAll('.stt .tr').length===6")
    page.get_by_role("button", name="Tugagan").click(); page.wait_for_function("document.querySelectorAll('.stt .tr').length===1")
    ok("Лимон" in page.locator(".stt .tr").inner_text(), "«Tugagan» filtri: Лимон")
    page.get_by_role("button", name="Kam qolgan").click(); page.wait_for_function("document.querySelectorAll('.stt .tr').length===3")
    ok(sorted(x.split("\n")[0] for x in page.locator(".stt .tr").all_inner_texts()) == ["Какао 1 кг", "Сироп Мята", "Фанта 1.5 л"], "«Kam qolgan» filtri (jami ≤ 20): Какао, Сироп, Фанта")
    page.screenshot(path=str(OUT / "s4_qorongi_kam.png"))
    page.get_by_role("button", name="Hammasi").click(); page.wait_for_function("document.querySelectorAll('.stt .tr').length===6")

    page.locator(".stt .tr", has_text="Фанта").click(); page.wait_for_selector(".stt .row2.open")
    page.locator(".stt .sacts button", has_text="Ko'chirish").click()
    page.wait_for_selector("select")
    ok(page.locator(".seg2.plain button.on").inner_text() == "Ko'chirish", "«Ko'chirish» tugmasi → Ko'chirish rejimi")
    ok(page.evaluate("S.stockStore") == "S2" and page.evaluate("S.cnt.mvTo") == "S3", "qayerdan: eng ko'p qoldiqli (Цех), qayerga: eng kami (Сергили)")
    ok(page.evaluate("S.stockQ") == "Фанта 1.5 л", "mahsulot nomi qidiruvga qo'yildi")
    page.screenshot(path=str(OUT / "s5_kochirish.png"))
    page.locator(".seg2.plain button", has_text="Ko'rish").click(); page.wait_for_selector(".stt .tr")

    ok("null" not in page.inner_text("#app") and "undefined" not in page.inner_text("#app"), "'null'/'undefined' yo'q")
    real = [e for e in errors if not any(c in e for c in ("403", "401", "502"))]
    ok(not real, f"brauzer konsolida xato yo'q {real}")
    b.close()
print("E2E STOCK OK")
