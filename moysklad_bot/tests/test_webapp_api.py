"""Mini App API: aiohttp test mijozi bilan, MoySklad soxta."""
import asyncio

import pytest

import config
from aiohttp.test_utils import TestClient, TestServer

import moysklad_api
import services
from tests.helpers import make_init_data, ms_row
from webapp import api as wapi
from webapp import ship_api

TOKEN = "123:secret-token"


def run(coro):
    return asyncio.run(coro)


def auth(uid=1):
    return {"Authorization": "tma " + make_init_data(TOKEN, user_id=uid)}


@pytest.fixture
def ms(fake_ms, monkeypatch):
    """fake_ms (katalog, to'lov turi) + webapp ishlatadigan qidiruv/yaratish funksiyalari."""
    state = fake_ms
    state["created"] = []
    state["cps_created"] = []

    async def products(q, limit=5): return state["products"].get(q, [])
    async def cps(q, limit=5): return state["counterparties"].get(q, [])

    async def create(**kw):
        state["created"].append(kw)
        await asyncio.sleep(0.01)
        return {"id": "DOC1", "name": "00099"}

    async def make_cp(name):
        state["cps_created"].append(name)
        return ms_row("counterparty", "CNEW", name)

    async def get_stock(product_id=None, store_id=None):
        return [{"stock": 5 if store_id == "S1" else 12}]

    monkeypatch.setattr(wapi, "search_products", products)
    monkeypatch.setattr(wapi, "search_counterparty", cps)
    monkeypatch.setattr(wapi, "create_document", create)
    monkeypatch.setattr(wapi, "create_counterparty", make_cp)
    monkeypatch.setattr(services, "search_products", products)
    monkeypatch.setattr(services, "get_stock", get_stock)
    return state


def call(method, path, **kw):
    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        async with TestClient(TestServer(app)) as c:
            resp = await c.request(method, path, **kw)
            try:
                body = await resp.json()
            except Exception:
                body = await resp.text()
            return resp.status, body
    return run(go())


def doc_body(**over):
    body = {"request_id": "r1", "direction": "demand", "organization_id": "O1", "store_id": "S1",
            "counterparty_id": "C1", "payment_id": "v3", "comment": " izoh ",
            "items": [{"product_id": "P1", "quantity": 2, "price": 5000}]}
    body.update(over)
    return body


# ---------- sahifa va xavfsizlik ----------
def test_index_and_health(ms):
    status, html = call("GET", "/")
    assert status == 200 and "telegram-web-app.js" in html
    assert call("GET", "/health") == (200, "ok")


@pytest.mark.parametrize("path", ["/api/bootstrap", "/api/products?q=ab", "/api/stock?q=ab", "/api/stock-matrix?q=ab"])
def test_api_requires_auth(ms, path):
    assert call("GET", path)[0] == 401
    assert call("GET", path, headers={"Authorization": "tma garbage"})[0] == 401
    assert call("GET", path, headers={"Authorization": "Bearer x"})[0] == 401


def test_api_rejects_non_admin(ms):
    status, body = call("GET", "/api/bootstrap", headers=auth(uid=777))
    assert status == 403


def test_post_endpoints_require_auth(ms):
    assert call("POST", "/api/documents", json=doc_body())[0] == 401
    assert call("POST", "/api/counterparties", json={"name": "x"})[0] == 401
    assert call("POST", "/api/settings", json={})[0] == 401
    assert ms["created"] == []


# ---------- bootstrap / settings ----------
def test_bootstrap_has_everything(ms):
    status, b = call("GET", "/api/bootstrap", headers=auth())
    assert status == 200
    assert [o["id"] for o in b["organizations"]] == ["O1", "O2"]
    assert [s["id"] for s in b["stores"]] == ["S1", "S2"]
    assert b["organization_id"] is None and b["store_id"] is None   # 2 tadan — avtomatik tanlanmaydi
    assert [o["name"] for o in b["payments"]["demand"]["options"]] == [
        "Без оплаты", "Оплата на карту", "Оплата наличными", "Оплачено", "Перечисление"]
    assert b["payments"]["demand"]["required"] is True and b["payments"]["demand"]["default"] == "v0"
    assert "supply" not in b["payments"] and "loss" not in b["payments"]
    assert "meta" not in str(b["payments"])        # ichki meta mijozga chiqmaydi


def test_settings_shared_with_chat(ms):
    assert call("POST", "/api/settings", headers=auth(),
                json={"organization_id": "O2", "store_id": "S2"})[0] == 200
    _, b = call("GET", "/api/bootstrap", headers=auth())
    assert (b["organization_id"], b["store_id"]) == ("O2", "S2")
    assert call("POST", "/api/settings", headers=auth(), json={"store_id": "NOPE"})[0] == 400


# ---------- qidiruv ----------
def test_products_search(ms):
    ms["products"]["fanta"] = [ms_row("product", "P1", "Fanta 0.5", article="F-1",
                                      salePrices=[{"value": 500000}])]
    _, rows = call("GET", "/api/products?q=fanta", headers=auth())
    assert rows == [{"id": "P1", "name": "Fanta 0.5", "article": "F-1", "price": 5000, "image": False}]
    assert call("GET", "/api/products?q=f", headers=auth())[1] == []        # juda qisqa


def test_counterparty_search_and_create(ms):
    ms["counterparties"]["akmal"] = [ms_row("counterparty", "C1", "Akmal")]
    assert call("GET", "/api/counterparties?q=akmal", headers=auth())[1] == [{"id": "C1", "name": "Akmal"}]
    status, cp = call("POST", "/api/counterparties", headers=auth(), json={"name": "  Yangi  "})
    assert (status, cp["id"]) == (200, "CNEW") and ms["cps_created"] == ["Yangi"]
    assert call("POST", "/api/counterparties", headers=auth(), json={"name": " "})[0] == 400


# ---------- qoldiq ----------
def test_stock_by_store(ms):
    ms["products"]["fanta"] = [ms_row("product", "P1", "Fanta")]
    assert call("GET", "/api/stock?q=fanta&store_id=S1", headers=auth())[1][0]["stock"] == 5
    assert call("GET", "/api/stock?q=fanta", headers=auth())[1][0]["stock"] == 12


def test_stock_matrix_all_stores_side_by_side(ms):
    import services
    services._STOCK_CACHE.clear()
    import services
    services._STOCK_CACHE.clear()
    ms["products"]["fanta"] = [ms_row("product", "P1", "Fanta")]
    status, rows = call("GET", "/api/stock-matrix?q=fanta", headers=auth())
    assert status == 200 and rows
    r = rows[0]
    by_id = {st["id"]: st["stock"] for st in r["stores"]}
    assert by_id["S1"] == 5 and len(r["stores"]) >= 2          # har ombor alohida ustun
    assert r["stock_total"] == sum(by_id.values())
    assert r["available"] == r["stock_total"] - r["reserve_total"]
    assert call("GET", "/api/stock-matrix?q=f", headers=auth())[1] == []   # juda qisqa so'rov


# ---------- hujjat yaratish ----------
def test_create_document_ok(ms):
    status, out = call("POST", "/api/documents", headers=auth(), json=doc_body())
    assert (status, out["name"], out["direction"]) == (200, "00099", "demand")
    kw = ms["created"][0]
    assert (kw["organization_id"], kw["store_id"], kw["agent_id"]) == ("O1", "S1", "C1")
    assert kw["description"] == "izoh" and kw["items"][0]["quantity"] == 2
    attr = kw["attributes"][0]
    assert attr["meta"]["type"] == "attributemetadata" and attr["value"]["meta"]["href"].endswith("/v3")


def test_double_submit_creates_once(ms):
    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        async with TestClient(TestServer(app)) as c:
            rs = await asyncio.gather(*(c.post("/api/documents", headers=auth(), json=doc_body())
                                        for _ in range(3)))
            await asyncio.sleep(0.05)
            again = await c.post("/api/documents", headers=auth(), json=doc_body())
            return [r.status for r in rs], again.status, (await again.json())["name"]
    statuses, again_status, name = run(go())
    assert len(ms["created"]) == 1
    assert 200 in statuses and set(statuses) <= {200, 409}
    assert (again_status, name) == (200, "00099")        # qayta yuborish — o'sha natija


def test_different_request_ids_create_separately(ms):
    call("POST", "/api/documents", headers=auth(), json=doc_body(request_id="a"))
    call("POST", "/api/documents", headers=auth(), json=doc_body(request_id="b"))
    assert len(ms["created"]) == 2


@pytest.mark.parametrize("over,fragment", [
    ({"request_id": ""}, "request_id"),
    ({"direction": "hack"}, "turi"),
    ({"items": []}, "mahsulot"),
    ({"items": [{"product_id": "P", "quantity": 0}]}, "Miqdor"),
    ({"items": [{"product_id": "P", "quantity": -1}]}, "Miqdor"),
    ({"items": [{"product_id": "P", "quantity": "abc"}]}, "Miqdor"),
    ({"items": [{"product_id": "P", "quantity": 1, "price": -5}]}, "Narx"),
    ({"items": [{"quantity": 1}]}, "Mahsulot"),
    ({"items": "x"}, "mahsulot"),
    ({"organization_id": "NOPE"}, "Tashkilot"),
    ({"store_id": ""}, "Ombor"),
    ({"counterparty_id": None}, "Kontragent"),
    ({"payment_id": None}, "Тип оплаты"),
    ({"payment_id": "zzz"}, "Тип оплаты"),
])
def test_create_document_validation(ms, over, fragment):
    status, body = call("POST", "/api/documents", headers=auth(), json=doc_body(**over))
    assert status == 400 and fragment.lower() in body["error"].lower()
    assert ms["created"] == []


def test_loss_needs_no_counterparty_or_payment(ms):
    status, _ = call("POST", "/api/documents", headers=auth(),
                     json=doc_body(direction="loss", counterparty_id=None, payment_id=None))
    assert status == 200 and ms["created"][0]["attributes"] is None and ms["created"][0]["agent_id"] is None


def test_moysklad_error_becomes_502_with_message(ms, monkeypatch):
    async def boom(**kw): raise moysklad_api.MoySkladError("MoySklad xatosi (412): maydon bo'sh")
    monkeypatch.setattr(wapi, "create_document", boom)
    status, body = call("POST", "/api/documents", headers=auth(), json=doc_body())
    assert status == 502 and "maydon bo'sh" in body["error"]
    # xatodan keyin xuddi shu request_id bilan qayta urinish mumkin
    monkeypatch.setattr(wapi, "create_document", lambda **kw: asyncio.sleep(0, {"id": "D", "name": "1"}))
    assert call("POST", "/api/documents", headers=auth(), json=doc_body())[0] == 200


def test_bad_json_body(ms):
    status, _ = call("POST", "/api/documents", headers={**auth(), "Content-Type": "application/json"}, data="{not json")
    assert status == 400


def test_unexpected_error_hides_details(ms, monkeypatch):
    async def boom(*a, **k): raise RuntimeError("secret internal path /etc/x")
    monkeypatch.setattr(wapi, "search_products", boom)
    status, body = call("GET", "/api/products?q=fanta", headers=auth())
    assert status == 500 and "secret" not in str(body)


def test_bootstrap_survives_payment_failure(ms, monkeypatch):
    """Bitta hujjat turining to'lov turlari xato bersa ham ilova ochiladi (oldin butun bootstrap yiqilardi)."""
    from moysklad_api import MoySkladNotFound

    async def boom(href): raise MoySkladNotFound("404")
    monkeypatch.setattr("draft_store.list_custom_entity_values", boom)
    status, b = call("GET", "/api/bootstrap", headers=auth())
    assert status == 200
    assert len(b["organizations"]) == 2 and b["payments"] == {}


def test_bootstrap_reports_transient_payment_error(ms, monkeypatch):
    from moysklad_api import MoySkladError

    async def down(href): raise MoySkladError("503")
    monkeypatch.setattr("draft_store.list_custom_entity_values", down)
    status, b = call("GET", "/api/bootstrap", headers=auth())
    assert status == 200 and b["warnings"] == ["payments:demand"]


def test_bootstrap_still_fails_without_orgs(ms, monkeypatch):
    from moysklad_api import MoySkladError

    async def down(): raise MoySkladError("MoySklad 503")
    monkeypatch.setattr("draft_store.list_organizations", down)
    status, _ = call("GET", "/api/bootstrap", headers=auth())
    assert status == 502


def test_products_report_image_flag(ms):
    ms["products"]["fanta"] = [ms_row("product", "P1", "Fanta", images={"meta": {"size": 2}}),
                               ms_row("product", "P2", "Cola", images={"meta": {"size": 0}})]
    _, rows = call("GET", "/api/products?q=fanta", headers=auth())
    assert [r["image"] for r in rows] == [True, False]


def test_product_image_proxy(ms, monkeypatch):
    """Rasm serverdan beriladi (token brauzerga chiqmaydi), keshlanadi; yo'q bo'lsa 404."""
    from webapp import api as wapi
    wapi._IMG_CACHE.clear()
    calls = []

    async def fake_fetch(pid):
        calls.append(pid)
        return (b"PNGdata", "image/png") if pid == "P1xx" else None

    monkeypatch.setattr(wapi, "fetch_product_image", fake_fetch)
    assert call("GET", "/api/product-image/P1xx")[0] == 401                       # tokensiz — ruxsat yo'q
    status, _ = call("GET", "/api/product-image/P1xx", headers=auth())
    assert status == 200
    call("GET", "/api/product-image/P1xx", headers=auth())
    assert calls == ["P1xx"]                                                        # ikkinchisi keshdan
    assert call("GET", "/api/product-image/NOIMG", headers=auth())[0] == 404
    assert call("GET", "/api/product-image/bad id!", headers=auth())[0] in (400, 404)


def test_invoice_link_and_public_pdf(ms, monkeypatch):
    """Chop etish: ilovadan imzolangan havola olinadi; havola auth'siz PDF beradi, noto'g'risi 403."""
    import re
    import invoice

    async def fake_build(oid): return (b"%PDF-1.4 fake", "Nakladnaya_1.pdf")
    monkeypatch.setattr(invoice, "build_invoice", fake_build)
    assert call("POST", "/api/orders/aaaaaaaa-1111-2222-3333-444444444444/invoice/link")[0] == 401           # auth kerak
    status, body = call("POST", "/api/orders/aaaaaaaa-1111-2222-3333-444444444444/invoice/link", headers=auth())
    assert status == 200
    path = re.sub(r"^https?://[^/]+", "", body["url"])
    assert path.startswith("/invoice/aaaaaaaa-1111-2222-3333-444444444444/nakladnaya.pdf?e=")
    status, _ = call("GET", path)                                                   # auth sarlavhasiz — havola yetarli
    assert status == 200
    assert call("GET", path.replace("aaaaaaaa-1111-2222-3333-444444444444", "bbbbbbbb-1111-2222-3333-444444444444"))[0] == 403            # boshqa zakazga ishlamaydi
    assert call("GET", path[:-3] + "000")[0] == 403                                 # imzo buzilgan
    assert call("GET", "/invoice/aaaaaaaa-1111-2222-3333-444444444444/nakladnaya.pdf")[0] == 403               # imzosiz


def test_invoice_send_needs_bot(ms):
    assert call("POST", "/api/orders/aaaaaaaa-1111-2222-3333-444444444444/invoice/send", headers=auth())[0] == 503


def test_demands_list(ms, monkeypatch):
    async def fake(q=None, limit=30, **kw): return [{"id": "d1", "name": "1"}]
    monkeypatch.setattr(ship_api.appdata, "list_demands", fake)
    status, body = call("GET", "/api/demands", headers=auth())
    assert status == 200 and isinstance(body["demands"], list)


def test_doc_invoice_link_and_public(ms, monkeypatch):
    import re
    from webapp import ship_api as sa

    async def fake_build(t, i): return b"%PDF-x", "Nakladnaya_supply_1.pdf"
    monkeypatch.setattr(sa.invoice, "build_doc_invoice", fake_build)
    did = "aaaaaaaa-1111-2222-3333-444444444444"
    status, body = call("POST", f"/api/docs/supply/{did}/invoice/link", headers=auth())
    assert status == 200
    path = re.sub(r"^https?://[^/]+", "", body["url"])
    assert path.startswith(f"/invoice-doc/supply/{did}/nakladnaya.pdf?e=")
    assert call("GET", path)[0] == 200
    assert call("GET", path.replace("/supply/", "/demand/"))[0] == 403            # boshqa tur — imzo mos kelmaydi
    assert call("GET", path[:-3] + "000")[0] == 403
    assert call("POST", f"/api/docs/loss/{did}/invoice/link", headers=auth())[0] == 400


def _stub_demand_state(monkeypatch):
    import autoship

    async def gm(name=None):
        if name != "Договор":
            raise autoship.ShippingError(f"Otgruzka holati «{name}» topilmadi.")
        return {"href": "st/dog"}

    async def pa():
        return {"meta": {"href": "attr"}, "value": {"meta": {"href": "v"}}}
    import feedup
    import moysklad_api as msapi

    async def apt(agent_id): return "Feed Up"

    async def req(method, path, **kw):
        return {"name": "Эскимо", "salePrices": [
            {"value": 800000, "priceType": {"name": "Цена продажи"}}, {"value": 680000, "priceType": {"name": "Feed Up"}}]}
    monkeypatch.setattr(feedup, "agent_price_type", apt)
    monkeypatch.setattr(msapi, "_request", req)
    monkeypatch.setattr(autoship, "get_demand_state_meta", gm)
    monkeypatch.setattr(autoship, "get_payment_attribute", pa)


def test_feedup_creates_demand_directly(ms, monkeypatch):
    _stub_demand_state(monkeypatch)
    monkeypatch.setattr(config, "FEEDUP_ORG_KEYWORDS", ["org two"])      # «Vertuno» o'rnida
    status, out = call("POST", "/api/documents", headers=auth(),
                       json=doc_body(direction="demand", comment="", state_name="Договор", payment_id=None))
    assert status == 200, out
    created = ms["created"][0]
    assert created["description"] == ""
    assert created["organization_id"] == "O2"                  # frontend O1 yuborsa ham — Vertuno
    assert created["attributes"]                                # «Перечисление»
    assert created["state_meta"] == {"href": "st/dog"}
    assert created["moment"]                                   # zakaz kuni qoidasi bo'yicha sana
    assert created["items"][0]["price"] == 6800                # «Feed Up» narx turi, «Цена продажи» (8000) emas


def test_feedup_unknown_state_is_400(ms, monkeypatch):
    _stub_demand_state(monkeypatch)
    monkeypatch.setattr(config, "FEEDUP_ORG_KEYWORDS", ["org two"])
    status, out = call("POST", "/api/documents", headers=auth(),
                       json=doc_body(direction="demand", comment="", state_name="Yo'q holat", payment_id=None))
    assert status == 400


def test_feedup_without_vertuno_org_is_400(ms, monkeypatch):
    _stub_demand_state(monkeypatch)
    monkeypatch.setattr(config, "FEEDUP_ORG_KEYWORDS", ["yo'q-tashkilot"])
    status, out = call("POST", "/api/documents", headers=auth(),
                       json=doc_body(direction="demand", comment="", state_name="Договор", payment_id=None))
    assert status == 400 and "tashkilot" in out["error"].lower()


def test_standards_crud(ms):
    status, out = call("GET", "/api/standards", headers=auth())
    assert status == 200 and any(x["name"] == "Frozen 500мл." for x in out["standards"])     # standards.json dan to'ldirilgan
    status, _ = call("POST", "/api/standards", headers=auth(), json={"name": "Yangi mahsulot", "step": 12, "min": 24, "up": 0.4})
    assert status == 200
    import standards
    assert standards.adjust("Yangi mahsulot", 5)[0] == 24                  # kesh yangilandi, darrov ishlaydi
    status, _ = call("POST", "/api/standards", headers=auth(), json={"name": "Yangi mahsulot", "step": 0})
    assert status == 400
    status, _ = call("DELETE", "/api/standards?name=Yangi%20mahsulot", headers=auth())
    assert status == 200 and standards.adjust("Yangi mahsulot", 5) == (5, False)


def test_viloyat_crud_and_seed(ms):
    status, out = call("GET", "/api/viloyat", headers=auth())
    assert status == 200 and len(out["items"]) > 500 and len(out["branches"]) > 250          # Excel'dan boshlang'ich lug'at
    status, _ = call("POST", "/api/viloyat/items", headers=auth(), json={"alias": "YANGI", "product": "Tovar X", "per": 3, "price": "12 500"})
    assert status == 200
    status, out = call("GET", "/api/viloyat", headers=auth())
    it = next(i for i in out["items"] if i["alias"] == "YANGI")
    assert it["per"] == 3 and it["price"] == 12500
    status, _ = call("POST", "/api/viloyat/items", headers=auth(), json={"alias": "YANGI2", "old": "YANGI", "product": "Tovar X", "per": 1})
    assert status == 200
    names = [i["alias"] for i in call("GET", "/api/viloyat", headers=auth())[1]["items"]]
    assert "YANGI2" in names and "YANGI" not in names                       # nomi o'zgartirildi
    assert call("POST", "/api/viloyat/items", headers=auth(), json={"alias": "", "product": "x"})[0] == 400
    assert call("POST", "/api/viloyat/items", headers=auth(), json={"alias": "BOSH", "product": ""})[0] == 200       # nomi hali yozilmagan ham saqlanadi
    assert call("POST", "/api/viloyat/items", headers=auth(), json={"alias": "A", "product": "x", "per": 0})[0] == 400
    assert call("DELETE", "/api/viloyat/items?alias=YANGI2", headers=auth())[0] == 200
    assert call("POST", "/api/viloyat/branches", headers=auth(), json={"alias": "NUKUS", "agent": "Нукус филиал"})[0] == 200
    assert any(b["alias"] == "NUKUS" for b in call("GET", "/api/viloyat", headers=auth())[1]["branches"])
    assert call("DELETE", "/api/viloyat/branches?alias=NUKUS", headers=auth())[0] == 200


def test_viloyat_demand_uses_given_prices_and_settings(ms, monkeypatch):
    _stub_demand_state(monkeypatch)
    import autoship
    asked = []

    async def gm(name=None):
        asked.append(name)
        return {"href": "st/" + name}
    monkeypatch.setattr(autoship, "get_demand_state_meta", gm)
    monkeypatch.setattr(config, "VILOYAT_ORG_KEYWORDS", ["org two"])
    monkeypatch.setattr(config, "VILOYAT_STORE_KEYWORDS", ["second"])
    monkeypatch.setattr(config, "VILOYAT_STATE", "Вилоят")
    monkeypatch.setattr(config, "VILOYAT_STATE_KOND", "Не оплачено")
    body = doc_body(direction="demand", comment="", payment_id=None)
    body["viloyat"] = True
    body["items"][0]["price"] = 31000
    status, out = call("POST", "/api/documents", headers=auth(), json=body)
    assert status == 200, out
    created = ms["created"][0]
    assert created["organization_id"] == "O2" and created["store_id"] == "S2"     # frontend O1/S1 yuborsa ham — sozlamadagi
    assert created["items"][0]["price"] == 31000                                  # tayyor narx (lug'atdan) — qayta hisoblanmaydi
    assert created["state_meta"] == {"href": "st/Вилоят"} and created["moment"] and asked == ["Вилоят"]
    body2 = dict(body, vgroup="kond", request_id="22222222-aaaa-bbbb-cccc-000000000001")
    assert call("POST", "/api/documents", headers=auth(), json=body2)[0] == 200
    assert ms["created"][1]["state_meta"] == {"href": "st/Не оплачено"}            # konditor — alohida holat


def test_viloyat_org_not_found_is_400(ms, monkeypatch):
    _stub_demand_state(monkeypatch)
    monkeypatch.setattr(config, "VILOYAT_ORG_KEYWORDS", ["yo'q-tashkilot"])
    body = doc_body(direction="demand", comment="", payment_id=None)
    body["viloyat"] = True
    status, out = call("POST", "/api/documents", headers=auth(), json=body)
    assert status == 400 and "tashkilot" in out["error"].lower()


# ---------- ishchi (WORKER_IDS): faqat Viloyat yozadi, qolganini ko'radi ----------
def test_worker_allowlist_unit():
    ok = wapi.worker_allowed
    assert ok("GET", "/api/demands") and ok("GET", "/api/abarot") and ok("GET", "/api/docs/demand/abc") and ok("GET", "/api/orders/abc")
    assert ok("GET", "/api/viloyat") and ok("POST", "/api/viloyat/parse") and ok("POST", "/api/documents")
    for method, path in [("POST", "/api/orders/abc/ship"), ("POST", "/api/orders/abc/items"), ("POST", "/api/orders/abc/state"),
                         ("POST", "/api/orders/abc/comment"), ("POST", "/api/docs/demand/abc/items"), ("POST", "/api/docs/demand/abc/moment"),
                         ("POST", "/api/viloyat/items"), ("DELETE", "/api/viloyat/items"), ("POST", "/api/viloyat/branches"),
                         ("GET", "/api/viloyat/check"), ("GET", "/api/standards"), ("POST", "/api/standards"), ("POST", "/api/settings"),
                         ("GET", "/api/stock"), ("GET", "/api/customers"), ("GET", "/api/history/own"), ("POST", "/api/feedup/parse"),
                         ("POST", "/api/counterparties"), ("POST", "/api/comment-check"), ("GET", "/api/comment-aliases"), ("POST", "/api/comment-aliases"), ("DELETE", "/api/comment-aliases"), ("POST", "/api/orders/abc/invoice/send")]:
        assert not ok(method, path), (method, path)


def test_worker_http_roles(ms, monkeypatch):
    monkeypatch.setattr(config, "WORKER_IDS", {2})
    status, out = call("GET", "/api/bootstrap", headers=auth(2))
    assert status == 200 and out["role"] == "worker"
    assert call("GET", "/api/bootstrap", headers=auth(1))[1]["role"] == "admin"
    assert call("GET", "/api/bootstrap", headers=auth(3))[0] == 403                   # ro'yxatda yo'q
    assert call("POST", "/api/settings", headers=auth(2), json={"organization_id": "O1"})[0] == 403
    assert call("POST", "/api/viloyat/items", headers=auth(2), json={"alias": "X", "product": "Y"})[0] == 403
    assert call("DELETE", "/api/viloyat/items?alias=X", headers=auth(2))[0] == 403
    assert call("GET", "/api/standards", headers=auth(2))[0] == 403
    assert call("POST", "/api/orders/abc/ship", headers=auth(2), json={})[0] == 403
    assert call("GET", "/api/viloyat", headers=auth(2))[0] == 200                     # filiallar ro'yxati kerak
    # oddiy hujjat yaratish — taqiqlangan, Viloyat nakladnoyi — mumkin
    assert call("POST", "/api/documents", headers=auth(2), json=doc_body())[0] == 403
    assert call("POST", "/api/documents", headers=auth(2), json=doc_body(direction="supply", viloyat=True))[0] == 403
    assert not ms["created"]


def test_worker_can_create_viloyat_demand(ms, monkeypatch):
    import autoship

    async def gm(name=None):
        return {"href": "st/x"}
    monkeypatch.setattr(autoship, "get_demand_state_meta", gm)
    monkeypatch.setattr(config, "WORKER_IDS", {2})
    monkeypatch.setattr(config, "VILOYAT_ORG_KEYWORDS", ["org two"])
    monkeypatch.setattr(config, "VILOYAT_STORE_KEYWORDS", ["second"])
    body = doc_body(direction="demand", comment="", payment_id=None)
    body["viloyat"] = True
    status, out = call("POST", "/api/documents", headers=auth(2), json=body)
    assert status == 200, out
    assert ms["created"][0]["organization_id"] == "O2"          # ishchi tashkilot/omborni o'zgartira olmaydi — sozlamadan


def test_worker_notified_without_buttons(monkeypatch):
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, reply_markup=None, **kw):
            sent.append((chat_id, reply_markup))

    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    monkeypatch.setattr(config, "WORKER_IDS", {2})
    asyncio.run(ship_api._notify(Bot(), "Yangi zakaz", "ORD1"))
    by = dict(sent)
    assert by[1] is not None and by[2] is None                    # admin — tugmalar bor, ishchi — faqat xabar


# ---------- Qarz (💰 To'lov) ----------
def test_debts_api(ms, monkeypatch):
    import datetime as _dt
    import debts
    monkeypatch.setattr(config, "WORKER_IDS", {2})
    AID = "aaaaaaaa-1111-2222-3333-444444444444"
    dems = [{"id": "d1", "name": "001", "day": _dt.date.today(), "sum": 1000000, "due": 600000},
            {"id": "d2", "name": "002", "day": _dt.date.today(), "sum": 500000, "due": 500000}]
    calls = []

    async def unpaid(agent_id): return list(dems)

    async def pay(agent, alloc, doc_type="cashin", live=None):
        calls.append((doc_type, [(d["id"], a) for d, a in alloc]))
        return {"docs": [{"id": "P1", "name": "77", "sum": sum(a for _, a in alloc), "n": len(alloc)}],
                "paid": sum(a for _, a in alloc), "skipped": [], "unverified": [], "live": True}

    monkeypatch.setattr(debts, "unpaid_demands", unpaid)
    monkeypatch.setattr(debts, "pay", pay)

    st, info = call("GET", "/api/debts/" + AID, headers=auth(1))
    assert st == 200 and info["count"] == 2 and info["total"] == 11000.0 and info["demands"][0]["due"] == 6000.0
    # ishchi qarzni ko'ra olmaydi ham, to'lay olmaydi ham
    assert call("GET", "/api/debts/" + AID, headers=auth(2))[0] == 403
    assert call("POST", "/api/debts/pay", headers=auth(2), json={"agent_id": AID, "mode": "all", "request_id": "x"})[0] == 403
    # summa bo'yicha: eng eskidan boshlab taqsimlanadi
    st, out = call("POST", "/api/debts/pay", headers=auth(1), json={"agent_id": AID, "mode": "amount", "amount": "7 000", "request_id": "r1"})
    assert st == 200 and out["paid"] == 7000.0 and calls[-1] == ("cashin", [("d1", 600000), ("d2", 100000)])
    st, _ = call("POST", "/api/debts/pay", headers=auth(1), json={"agent_id": AID, "mode": "all", "doc_type": "paymentin", "request_id": "r2"})
    assert st == 200 and calls[-1][0] == "paymentin" and len(calls[-1][1]) == 2
    # noto'g'ri so'rovlar
    for bad in ({"mode": "amount", "amount": "abc"}, {"mode": "amount", "amount": "-5"}, {"mode": 5}, {"mode": "zzz"}):
        assert call("POST", "/api/debts/pay", headers=auth(1), json={"agent_id": AID, "request_id": "b", **bad})[0] == 400
    assert call("POST", "/api/debts/pay", headers=auth(1), json={"agent_id": "x", "mode": "all", "request_id": "b"})[0] == 400
    assert call("POST", "/api/debts/pay", headers=auth(1), json={"agent_id": AID, "mode": "all"})[0] == 400


# ---------- ilova fayllari (index.html + app.css + js/*.js) ----------
def test_index_links_versioned_assets_that_are_served(ms):
    import re
    status, html = call("GET", "/")
    assert status == 200 and "__V__" not in html
    links = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
    assert links[0].startswith("/static/app.css?v=") and len(links) >= 5
    v = links[0].split("?v=")[1]
    assert all(link.endswith("?v=" + v) for link in links)                      # bitta umumiy versiya
    js = [link for link in links if link.startswith("/static/js/")]
    assert js == sorted(js) and js[-1].startswith("/static/js/08-start.js")      # tartib: ishga tushirish eng oxirida
    for link in links:
        st, body = call("GET", link)
        assert st == 200 and body
    assert "const S = {" in call("GET", "/static/js/01-asos.js")[1]


def test_static_rejects_unknown_and_traversal(ms):
    for path in ["/static/../api.py", "/static/js/../../auth.py", "/static/index.html", "/static/js/nope.js", "/static/x.py"]:
        assert call("GET", path)[0] == 404, path


def test_static_cache_headers(ms):
    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        async with TestClient(TestServer(app)) as c:
            r1 = await c.get("/static/app.css?v=1")
            r2 = await c.get("/static/app.css", headers={"If-None-Match": r1.headers["ETag"]})
            return r1.headers["Cache-Control"], r1.headers["Content-Type"], r2.status
    cc, ct, st304 = run(go())
    assert "immutable" in cc and ct.startswith("text/css") and st304 == 304


def test_split_scripts_join_into_one_valid_program():
    """Fayllar bitta umumiy dastur: har biri «use strict» bilan boshlanadi, nomlar ikki marta e'lon qilinmaydi."""
    import re
    from pathlib import Path
    names: dict[str, str] = {}
    for f in sorted((Path(wapi.__file__).parent / "static" / "js").glob("*.js")):
        text = f.read_text(encoding="utf-8")
        assert '"use strict";' in text.split("\n", 3)[-2] or '"use strict";' in text[:400], f.name
        for n in re.findall(r"^(?:async )?(?:function|const|let|class) ([A-Za-z_$][\w$]*)", text, re.M):
            assert n not in names, f"{n}: {names.get(n)} va {f.name}"
            names[n] = f.name
