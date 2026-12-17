"""Skladchi roli: faqat «Sanash» (o'z ombori, o'z guruhi, «Tugadi» = 0) va «Abarot»."""
import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

import config
import counting
import moysklad_api
import sklad
from tests.helpers import make_init_data, ms_row
from webapp import api as wapi

TOKEN = "123:secret-token"
SK = 5                     # skladchi ID


def auth(uid=SK):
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
    return asyncio.run(go())


@pytest.fixture
def env(fake_ms, monkeypatch):
    """Skladchi 5: «Хозтовары» guruhi, faqat «Second» ombori."""
    monkeypatch.setattr(config, "SKLADCHI_IDS", {SK})
    monkeypatch.setattr(config, "SKLAD_GURUH", ["Хозтовары"])
    monkeypatch.setattr(config, "SKLAD_OMBOR", ["second"])
    sklad._PATH_CACHE.clear()
    paths = {"P1": "Хозтовары/Порошок", "P2": "Мороженое", "P3": "Хозтовары"}
    rows = [ms_row("product", pid, f"Tovar {pid}", pathName=paths[pid]) for pid in paths]
    state = {"applied": [], "previewed": []}

    async def search(q, limit=5):
        return rows[:limit]

    async def get_stock(product_id=None, store_id=None):
        return [{"stock": 4}]

    async def request(method, path, params=None, json_body=None, **kw):
        if path.startswith("/entity/product/"):
            pid = path.rsplit("/", 1)[-1]
            return {"id": pid, "pathName": paths.get(pid, "")}
        if path == "/entity/productfolder":
            return {"rows": [ms_row("productfolder", "F1", "Хозтовары", pathName=""),
                             ms_row("productfolder", "F2", "Порошок", pathName="Хозтовары"),
                             ms_row("productfolder", "F3", "Мороженое", pathName="")]}
        if path == "/report/stock/all":
            state.setdefault("report", []).append(params)
            return {"rows": [{"meta": {"href": "https://api/entity/product/P3"}, "name": "Sovun", "stock": 7},
                             {"meta": {"href": "https://api/entity/variant/V1"}, "name": "Modifikatsiya", "stock": 2},
                             {"meta": {"href": "https://api/entity/product/P1"}, "name": "Kukun", "stock": -1}]}
        raise AssertionError(path)

    async def preview(store_id, items):
        state["previewed"].append((store_id, items))
        return [{"product_id": i["product_id"], "kind": "loss"} for i in items]

    async def apply(store_id, store_name, org_id, items, user_id, names=None):
        state["applied"].append((store_id, items, user_id))
        return {"docs": [], "changed": len(items), "unchanged": 0}

    monkeypatch.setattr(moysklad_api, "search_products", search)
    monkeypatch.setattr(moysklad_api, "get_stock", get_stock)
    monkeypatch.setattr(moysklad_api, "_request", request)
    monkeypatch.setattr(counting, "preview", preview)
    monkeypatch.setattr(counting, "apply", apply)
    return state


# ---------- birlik ----------
def test_group_ok_and_stores():
    assert sklad.group_ok("Хозтовары/Порошок", ["хозтовары"])
    assert sklad.group_ok("Товары/Хозтовары", ["Хозтовары"])
    assert not sklad.group_ok("Мороженое", ["Хозтовары"])
    assert not sklad.group_ok("", ["Хозтовары"])
    assert sklad.group_ok("Мороженое", [])                       # guruh berilmagan — hammasi
    stores = [{"id": "S1", "name": "Main"}, {"id": "S2", "name": "Second sklad"}]
    assert sklad.allowed_stores(stores, ["second"]) == [stores[1]]
    assert sklad.allowed_stores(stores, ["S1"]) == [stores[0]]
    assert sklad.allowed_stores(stores, []) == stores


def test_ids_add_remove(monkeypatch):
    monkeypatch.setattr(config, "SKLADCHI_IDS", {7})
    monkeypatch.setattr(config, "WORKER_IDS", {8})
    assert sklad.ids() == {7}
    sklad.add_id(9)
    sklad.add_id(1)                                              # admin — rolga kirmaydi
    assert sklad.ids() == {7, 9}
    sklad.remove_id(7)                                           # .env dagisi ham o'chadi
    assert sklad.ids() == {9}
    sklad.add_id(7)
    assert sklad.ids() == {7, 9}


def test_settings_db_overrides_env(monkeypatch):
    monkeypatch.setattr(config, "SKLAD_GURUH", ["A"])
    assert sklad.groups() == ["A"]
    sklad.set_groups(["Хозтовары", "Химия"])
    assert sklad.groups() == ["Хозтовары", "Химия"]
    sklad.set_stores([])
    assert sklad.store_rules() == []


def test_allowlist_unit():
    ok = wapi.sklad_allowed
    for m, p in [("GET", "/api/bootstrap"), ("GET", "/api/stock"), ("GET", "/api/sklad/list"), ("GET", "/api/abarot"),
                 ("GET", "/api/count/history"), ("GET", "/api/product-image/abc"),
                 ("POST", "/api/count/preview"), ("POST", "/api/count/apply")]:
        assert ok(m, p), (m, p)
    for m, p in [("GET", "/api/orders/abc"), ("GET", "/api/demands"), ("GET", "/api/customers"), ("GET", "/api/products"),
                 ("GET", "/api/stock-matrix"), ("GET", "/api/stock-table"), ("GET", "/api/history/own"), ("GET", "/api/summary"),
                 ("POST", "/api/documents"), ("POST", "/api/move/apply"), ("POST", "/api/settings"), ("POST", "/api/orders/abc/ship")]:
        assert not ok(m, p), (m, p)


# ---------- HTTP ----------
def test_bootstrap_role_and_own_store(env):
    status, out = call("GET", "/api/bootstrap", headers=auth())
    assert status == 200 and out["role"] == "sklad"
    assert [s["id"] for s in out["stores"]] == ["S2"]
    assert out["store_id"] == "S2" and out["sklad"]["groups"] == ["Хозтовары"]
    assert call("GET", "/api/bootstrap", headers=auth(1))[1]["role"] == "admin"
    assert "sklad" not in call("GET", "/api/bootstrap", headers=auth(1))[1]


def test_closed_sections(env):
    assert call("GET", "/api/orders/abc", headers=auth())[0] == 403
    assert call("GET", "/api/customers", headers=auth())[0] == 403
    assert call("POST", "/api/documents", headers=auth(), json={})[0] == 403
    assert call("POST", "/api/move/apply", headers=auth(), json={})[0] == 403


def test_stock_search_only_group_and_own_store(env):
    status, out = call("GET", "/api/stock?q=tovar&store_id=S2", headers=auth())
    assert status == 200 and [r["id"] for r in out] == ["P1", "P3"]
    assert call("GET", "/api/stock?q=tovar&store_id=S1", headers=auth())[0] == 403
    assert call("GET", "/api/stock?q=tovar", headers=auth())[0] == 403


def test_count_foreign_product_or_store_denied(env):
    body = {"store_id": "S2", "org_id": "O1", "items": [{"product_id": "P2", "name": "Muzqaymoq", "counted": 0}]}
    status, out = call("POST", "/api/count/apply", headers=auth(), json=body)
    assert status == 403 and "Muzqaymoq" in out["error"]
    body = {"store_id": "S1", "org_id": "O1", "items": [{"product_id": "P1", "counted": 0}]}
    assert call("POST", "/api/count/preview", headers=auth(), json=body)[0] == 403
    assert not env["applied"] and not env["previewed"]


def test_count_zero_allowed_without_move(env):
    items = [{"product_id": "P1", "name": "Kukun", "counted": 0, "from_store": "S1"}]
    status, _ = call("POST", "/api/count/preview", headers=auth(), json={"store_id": "S2", "items": items})
    assert status == 200
    status, out = call("POST", "/api/count/apply", headers=auth(), json={"store_id": "S2", "org_id": "O1", "items": items})
    assert status == 200 and out["changed"] == 1
    store_id, sent, uid = env["applied"][0]
    assert store_id == "S2" and uid == SK and "from_store" not in sent[0]       # skladchi Перемещение qila olmaydi


def test_admin_keeps_move_source(env):
    items = [{"product_id": "P2", "name": "x", "counted": 3, "from_store": "S1"}]
    status, _ = call("POST", "/api/count/apply", headers=auth(1), json={"store_id": "S1", "org_id": "O1", "items": items})
    assert status == 200 and env["applied"][0][1][0]["from_store"] == "S1"      # admin uchun hech narsa o'zgarmadi


def test_group_list(env):
    status, out = call("GET", "/api/sklad/list?store_id=S2", headers=auth())
    assert status == 200 and [r["id"] for r in out] == ["P1", "P3"]              # modifikatsiya tashlandi, nom bo'yicha
    assert len(env["report"]) == 1 and "F1" in env["report"][0]["filter"]         # ichki guruh alohida so'ralmaydi
    assert env["report"][0]["limit"] == 200
    assert call("GET", "/api/sklad/list?store_id=S1", headers=auth())[0] == 403


def test_history_only_own_store(env):
    import database
    database.count_log_add(SK, "S2", "Second", "P1", "Kukun", 4, 0, -4, "loss", "001")
    database.count_log_add(1, "S1", "Main", "P2", "Boshqa", 4, 0, -4, "loss", "002")
    status, out = call("GET", "/api/count/history", headers=auth())
    assert status == 200 and {r["store_id"] for r in out} == {"S2"}


def test_start_filter(monkeypatch):
    from handlers.common import IsSkladchi

    class U:
        id = SK

    class Ev:
        from_user = U()
    monkeypatch.setattr(config, "SKLADCHI_IDS", {SK})
    assert asyncio.run(IsSkladchi()(Ev()))
    monkeypatch.setattr(config, "SKLADCHI_IDS", set())
    assert not asyncio.run(IsSkladchi()(Ev()))
