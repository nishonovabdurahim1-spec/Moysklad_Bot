"""Avto-otgruzka / zakazlar / mijozlar API: aiohttp test mijozi bilan, MoySklad soxta."""
import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

import appdata
import autoship
import config
import customers
import database
from tests.helpers import make_init_data
from webapp import api as wapi
from webapp import ship_api

TOKEN = "123:secret-token"
OID = "a0000001-0000-0000-0000-000000000000"


@pytest.fixture(autouse=True)
def clean_ship():
    with database._conn() as c:
        c.execute("DELETE FROM ship_orders")
    yield


def run(coro):
    return asyncio.run(coro)


def auth(uid=1):
    return {"Authorization": "tma " + make_init_data(TOKEN, user_id=uid)}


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


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/ship-orders"), ("GET", "/api/orders"), ("GET", f"/api/orders/{OID}"),
    ("POST", f"/api/orders/{OID}/ship"), ("POST", f"/api/orders/{OID}/state"),
    ("POST", f"/api/orders/{OID}/comment"), ("GET", "/api/summary"),
    ("GET", "/api/customers"), ("GET", f"/api/customers/{OID}"),
])
def test_new_endpoints_require_auth(method, path):
    assert call(method, path)[0] == 401
    assert call(method, path, headers=auth(uid=777))[0] == 403


def test_ship_creates_shipment_once(monkeypatch):
    made = []

    async def create(order_id):
        made.append(order_id)
        return {"id": "D1", "name": "18813"}

    monkeypatch.setattr(autoship, "create_shipment", create)
    status, body = call("POST", f"/api/orders/{OID}/ship", headers=auth())
    assert status == 200 and body["name"] == "18813" and body["state"] == config.SHIP_DEMAND_STATE
    assert made == [OID] and database.ship_get(OID)["status"] == "done"
    status, body = call("POST", f"/api/orders/{OID}/ship", headers=auth())      # ikkinchi marta — yaratilmaydi
    assert status == 409 and made == [OID]


def test_ship_errors_are_readable(monkeypatch):
    async def skip(order_id):
        raise autoship.ShippingSkip("has_demand")

    async def bad(order_id):
        raise autoship.ShippingError("Buyurtmada pozitsiyalar yo'q.")

    monkeypatch.setattr(autoship, "create_shipment", skip)
    status, body = call("POST", f"/api/orders/{OID}/ship", headers=auth())
    assert status == 409 and "allaqachon" in body["error"]
    monkeypatch.setattr(autoship, "create_shipment", bad)
    status, body = call("POST", f"/api/orders/{OID}/ship", headers=auth())
    assert status == 400 and "pozitsiyalar" in body["error"]


def test_bad_order_id_rejected():
    status, _ = call("GET", "/api/orders/not%20an%20id!", headers=auth())
    assert status == 400


def test_state_and_comment_endpoints(monkeypatch):
    seen = []

    async def set_state(oid, state):
        seen.append(("state", oid, state)); return state

    async def set_comment(oid, text):
        seen.append(("comment", oid, text)); return text.strip()

    monkeypatch.setattr(appdata, "set_order_state", set_state)
    monkeypatch.setattr(appdata, "set_order_comment", set_comment)
    assert call("POST", f"/api/orders/{OID}/state", headers=auth(), json={"state": "Собран"})[1]["state"] == "Собран"
    assert call("POST", f"/api/orders/{OID}/comment", headers=auth(), json={"text": " izoh "})[1]["comment"] == "izoh"
    assert call("POST", f"/api/orders/{OID}/state", headers=auth(), data="not json")[0] == 400
    assert seen == [("state", OID, "Собран"), ("comment", OID, " izoh ")]


def test_orders_list_passes_filters(monkeypatch):
    got = {}

    async def lst(state, q, limit=30):
        got.update(state=state, q=q); return [{"id": OID, "name": "1"}]

    async def names():
        return ["Новый", "Собран"]

    monkeypatch.setattr(appdata, "list_orders", lst)
    monkeypatch.setattr(appdata, "state_names", names)
    status, body = call("GET", "/api/orders?state=%D0%A1%D0%BE%D0%B1%D1%80%D0%B0%D0%BD&q=feed", headers=auth())
    assert status == 200 and body["states"] == ["Новый", "Собран"] and got == {"state": "Собран", "q": "feed"}


def test_customers_endpoints(monkeypatch):
    seen = {}

    async def lst(days, q="", refresh=False):
        seen["list"] = (days, q, refresh); return {"days": days, "rows": []}

    async def det(agent_id, refresh=False):
        seen["detail"] = agent_id; return {"id": agent_id, "name": "Feed Up"}

    monkeypatch.setattr(customers, "customers_list", lst)
    monkeypatch.setattr(customers, "customer_detail", det)
    assert call("GET", "/api/customers?days=7&q=fe&refresh=1", headers=auth())[1]["days"] == 7
    assert call("GET", "/api/customers?days=abc", headers=auth())[0] == 200
    assert call("GET", f"/api/customers/{OID}", headers=auth())[1]["name"] == "Feed Up"
    assert seen["detail"] == OID


# ---------- MoySklad webhook ----------
def test_webhook_rejects_wrong_secret(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "s3cret")
    assert call("POST", "/ms-webhook", json={"events": []})[0] == 403
    assert call("POST", "/ms-webhook?secret=wrong", json={"events": []})[0] == 403
    assert call("POST", "/ms-webhook?secret=s3cret", json={"events": []})[0] == 200
    assert call("POST", "/ms-webhook?secret=s3cret", data="not json")[0] == 400


def test_webhook_disabled_without_secret(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "")
    assert call("POST", "/ms-webhook?secret=", json={"events": []})[0] == 403


OID2 = "b0000002-0000-0000-0000-000000000000"


def test_webhook_checks_each_order(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "s3cret")
    checked = []

    async def handle(bot, order_id):
        checked.append(order_id)

    monkeypatch.setattr(ship_api, "handle_order", handle)
    monkeypatch.setattr(ship_api, "BATCH_EVERY", 0.01)
    brief = {OID: {"collected": True, "has_demand": False}, OID2: {"collected": False, "has_demand": False}}
    asked = []

    async def fake_brief(ids):
        asked.append(list(ids))
        return {i: brief[i] for i in ids if i in brief}
    monkeypatch.setattr(ship_api.autoship, "orders_state_brief", fake_brief)
    monkeypatch.setattr(ship_api.database, "ship_forget", lambda oid: None)
    payload = {"events": [
        {"meta": {"type": "customerorder", "href": "https://x/entity/customerorder/" + OID}, "action": "UPDATE", "uid": "a@b"},
        {"meta": {"type": "customerorder", "href": "https://x/entity/customerorder/" + OID}, "action": "UPDATE", "uid": "a@b"},
        {"meta": {"type": "customerorder", "href": "https://x/entity/customerorder/" + OID2}, "action": "UPDATE", "uid": "app"},
        {"meta": {"type": "demand", "href": "https://x/entity/demand/ddd"}, "action": "UPDATE"},
    ]}

    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        async with TestClient(TestServer(app)) as c:
            resp = await c.post("/ms-webhook?secret=s3cret", json=payload)
            await asyncio.sleep(0.2)                # navbat (batch) ishlashi uchun
            return resp.status

    assert run(go()) == 200 and checked == [OID]      # faqat «Собран» zakaz to'liq tekshiriladi
    assert len(asked) == 1 and sorted(asked[0]) == sorted([OID, OID2])   # bitta so'rov bilan
    assert dict(ship_api.webhook_stats(10)["who"])["a@b"] >= 2
