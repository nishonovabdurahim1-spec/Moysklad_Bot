"""Tezlik: parallel so'rovlar, kesh, bir vaqtdagi so'rovlarni birlashtirish, oldindan isitish."""
import asyncio
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

import draft_store as ds
from moysklad_api import MoySkladError
from tests.helpers import PAYMENT_NAMES, make_init_data, ms_row
from webapp import api as wapi

TOKEN = "123:secret-token"


def run(coro):
    return asyncio.run(coro)


def auth(uid=1):
    return {"Authorization": "tma " + make_init_data(TOKEN, user_id=uid)}


@pytest.fixture
def slow_ms(monkeypatch):
    """Har bir MoySklad chaqiruvi 0.2 soniya oladigan soxta ma'lumotnomalar (haqiqiy tarmoqni taqlid qiladi)."""
    st = {"calls": [], "active": 0, "max_active": 0, "delay": 0.2, "fail": set()}

    async def tick(name):
        st["calls"].append(name)
        st["active"] += 1
        st["max_active"] = max(st["max_active"], st["active"])
        try:
            await asyncio.sleep(st["delay"])
            if name in st["fail"]:
                raise MoySkladError(f"{name} xatosi")
        finally:
            st["active"] -= 1

    async def orgs():
        await tick("orgs")
        return [ms_row("organization", "O1", "Org One")]

    async def stores():
        await tick("stores")
        return [ms_row("store", "S1", "Main")]

    async def attrs(doc_type):
        await tick(f"attrs:{doc_type}")
        if doc_type == "demand":
            return [{"name": "Тип оплаты", "type": "customentity", "required": False,
                     "meta": {"href": "https://api/attr/1", "type": "attributemetadata"},
                     "customEntityMeta": {"href": "https://api/ctx/customEntities/CE1"}}]
        return []

    async def values(href):
        await tick("values")
        return [ms_row("customentity", f"v{i}", n) for i, n in enumerate(PAYMENT_NAMES)]

    monkeypatch.setattr(ds, "list_organizations", orgs)
    monkeypatch.setattr(ds, "list_stores", stores)
    monkeypatch.setattr(ds, "list_attributes", attrs)
    monkeypatch.setattr(ds, "list_custom_entity_values", values)
    return st


def call(method, path, **kw):
    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        async with TestClient(TestServer(app)) as c:
            resp = await c.request(method, path, **kw)
            return resp.status, await resp.json()
    return run(go())


# ---------- ilova ochilishi (bootstrap) ----------
def test_bootstrap_requests_run_in_parallel(slow_ms):
    t0 = time.perf_counter()
    status, body = call("GET", "/api/bootstrap", headers=auth())
    took = time.perf_counter() - t0
    assert status == 200 and body["organizations"][0]["name"] == "Org One"
    assert "demand" in body["payments"]
    assert slow_ms["max_active"] >= 5, "so'rovlar bir vaqtda ketishi kerak"
    # ketma-ket bo'lsa: orgs, stores, 3 attrs, values = 6 ta chaqiruv x 0.2 = 1.2 soniya+
    assert took < 0.9, f"juda sekin: {took:.2f}s (parallel bo'lsa ~0.4s)"


def test_second_open_uses_cache_and_refresh_param_bypasses_it(slow_ms):
    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        async with TestClient(TestServer(app)) as c:
            await c.get("/api/bootstrap", headers=auth())
            first = len(slow_ms["calls"])
            t0 = time.perf_counter()
            r2 = await c.get("/api/bootstrap", headers=auth())
            fast = time.perf_counter() - t0
            after_cached = len(slow_ms["calls"])
            await c.get("/api/bootstrap?refresh=1", headers=auth())
            return first, after_cached, len(slow_ms["calls"]), fast, r2.status
    first, after_cached, after_refresh, fast, status = run(go())
    assert status == 200 and first == 6
    assert after_cached == first, "ikkinchi ochilish MoySklad'ga umuman murojaat qilmasligi kerak"
    assert fast < 0.1, f"keshdan darhol javob berishi kerak ({fast:.2f}s)"
    assert after_refresh == first + 6, "?refresh=1 hammasini yangidan olishi kerak"


# ---------- bir vaqtdagi so'rovlarni birlashtirish ----------
def test_concurrent_cold_requests_share_one_moysklad_call(slow_ms):
    async def go():
        return await asyncio.gather(*(ds.get_catalog("org") for _ in range(5)))
    results = run(go())
    assert slow_ms["calls"].count("orgs") == 1
    assert all(r == results[0] for r in results)


def test_failed_fetch_is_not_cached_and_can_be_retried(slow_ms):
    slow_ms["delay"] = 0.01
    slow_ms["fail"].add("orgs")

    async def go():
        with pytest.raises(MoySkladError):
            await ds.get_catalog("org")
        slow_ms["fail"].clear()
        return await ds.get_catalog("org")
    assert run(go())[0]["name"] == "Org One"


# ---------- oldindan isitish ----------
def test_warm_catalogs_fills_cache_in_parallel_and_survives_errors(slow_ms):
    slow_ms["fail"].add("stores")

    async def go():
        t0 = time.perf_counter()
        await ds.warm_catalogs(("supply", "demand", "loss"))   # xatoga qaramay ko'tarilmaydi
        return time.perf_counter() - t0
    took = run(go())
    assert took < 0.9 and slow_ms["max_active"] >= 5
    assert "org" in ds._catalog and "store" not in ds._catalog, "faqat muvaffaqiyatlilari keshlanadi"
    assert set(ds._pay_cache) == {"supply", "demand", "loss"}


def test_app_warms_cache_on_startup_when_enabled(slow_ms):
    slow_ms["delay"] = 0.01

    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1}, warm_cache=True)
        async with TestClient(TestServer(app)):
            await asyncio.sleep(0.2)          # fon vazifasi ishlashga ulgursin
            warmed = "org" in ds._catalog and "demand" in ds._pay_cache
            task = app[wapi.WARMER]
        return warmed, task.cancelled() or task.done()
    warmed, stopped = run(go())
    assert warmed, "server yonishi bilan kesh to'lishi kerak"
    assert stopped, "server to'xtaganda fon vazifasi ham to'xtashi kerak"


def test_cache_not_warmed_by_default(slow_ms):
    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        async with TestClient(TestServer(app)):
            await asyncio.sleep(0.05)
    run(go())
    assert slow_ms["calls"] == [], "testlar va oddiy ishga tushirishda MoySklad'ga o'z-o'zidan murojaat bo'lmasin"


# ---------- ikki marta bosishdan himoya (kesh sovuq bo'lganda ham) ----------
def test_double_submit_is_safe_even_when_catalogs_are_not_cached(slow_ms, monkeypatch):
    slow_ms["delay"] = 0.1
    created = []

    async def create(**kw):
        created.append(kw)
        await asyncio.sleep(0.05)
        return {"id": "DOC", "name": "00001"}

    monkeypatch.setattr(wapi, "create_document", create)
    body = {"request_id": "r1", "direction": "demand", "organization_id": "O1", "store_id": "S1",
            "counterparty_id": "C1", "payment_id": "v0", "items": [{"product_id": "P1", "quantity": 1, "price": 100}]}

    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        async with TestClient(TestServer(app)) as c:
            rs = await asyncio.gather(*(c.post("/api/documents", headers=auth(), json=body) for _ in range(4)))
            return [r.status for r in rs]
    statuses = run(go())
    assert len(created) == 1, f"{len(created)} ta hujjat yaratildi — faqat 1 ta bo'lishi kerak"
    assert 200 in statuses and set(statuses) <= {200, 409}
