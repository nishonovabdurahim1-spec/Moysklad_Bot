"""vanna.py: kafelardagi vannalar hisobi (boshlang'ich son + Отгрузка'dagi vannalar − qaytganlar), Mini App API va /vannalar."""
import asyncio
import os
import sqlite3

import pytest
from aiohttp.test_utils import TestClient, TestServer

import config
import moysklad_api as api
import vanna
from tests.helpers import make_init_data
from webapp import api as wapi

BASE = "https://api.moysklad.ru/api/remap/1.2"
TOKEN = "123:secret-token"
T0 = vanna.parse_moment("2026-12-17 10:00:00.000")        # kafe qo'shilgan payt (Moskva vaqti bo'yicha)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean():
    with sqlite3.connect(os.environ["DB_PATH"]) as c:
        c.execute("DELETE FROM vanna_cafes")
        c.execute("DELETE FROM vanna_events")
        c.execute("DELETE FROM vanna_meta")
    vanna._CACHE.clear()
    vanna._NAMES.clear()
    yield


def pos(pid, name, qty, expanded=True):
    asr = {"meta": {"href": f"{BASE}/entity/product/{pid}", "type": "product"}}
    if expanded:
        asr["name"] = name
    return {"assortment": asr, "quantity": qty}


def demand(did, agent, moment, positions, applicable=True):
    return {"id": did, "name": did.upper(), "applicable": applicable, "moment": moment,
            "meta": {"href": f"{BASE}/entity/demand/{did}"},
            "agent": {"meta": {"href": f"{BASE}/entity/counterparty/{agent}"}},
            "positions": {"rows": positions}}


class FakeMS:
    def __init__(self, demands=(), names=None):
        self.demands, self.names, self.calls = list(demands), dict(names or {}), []

    async def __call__(self, method, path, *, params=None, json_body=None):
        assert method == "GET"
        p = path.replace(BASE, "")
        self.calls.append((p, dict(params or {})))
        if p == "/entity/demand":
            off, lim = params.get("offset", 0), params.get("limit", 100)
            return {"rows": self.demands[off:off + lim]}
        if p.startswith("/entity/product/"):
            return {"name": self.names[p.rsplit("/", 1)[-1]]}
        raise AssertionError(p)


@pytest.fixture
def ms(monkeypatch):
    fake = FakeMS()
    monkeypatch.setattr(api, "_request", fake)
    return fake


def cafe(agent="c1", label="Bahor kafe", qty=5, now=T0, **kw):
    return vanna.add_cafe(agent, "Бахор", label, qty, user_id=1, user_name="Ali", now=now, **kw)


# ---------- hisob ----------
def test_current_is_start_plus_shipped_minus_returned(ms):
    c = cafe()
    ms.demands = [
        demand("d0", "c1", "2026-12-17 09:00:00.000", [pos("p1", "Ванна пластик", 9)]),         # kafe qo'shilishidan oldin — hisobmas
        demand("d1", "c1", "2026-12-17 12:00:00.000", [pos("p1", "Ванна пластик", 3), pos("p2", "Пломбир 1кг", 10)]),
        demand("d2", "c1", "2026-12-17 13:00:00.000", [pos("p1", "Ванна пластик", 2)], applicable=False),   # o'tkazilmagan
        demand("d3", "c2", "2026-12-17 13:00:00.000", [pos("p1", "Ванна пластик", 7)]),         # boshqa kafe
    ]
    vanna.add_event(c["id"], "return", 2, user_id=2, user_name="Vali", now=T0 + 4 * 3600)
    d = run(vanna.detail(c["id"]))
    assert (d["base"], d["given"], d["returned"], d["current"]) == (5, 3, 2, 6)
    assert [h["type"] for h in d["history"]] == ["event", "ship", "event"]          # eng yangisi tepada
    ship = d["history"][1]
    assert ship["name"] == "D1" and ship["items"] == [{"name": "Ванна пластик", "qty": 3}]   # muzqaymoq qatori hisobmas
    assert d["history"][0]["user"] == "Vali"


def test_recount_starts_over(ms):
    c = cafe()
    ms.demands = [demand("d1", "c1", "2026-12-17 11:00:00.000", [pos("p1", "Ванна", 4)]),
                  demand("d2", "c1", "2026-12-17 15:00:00.000", [pos("p1", "Ванна", 1)])]
    vanna.add_event(c["id"], "return", 3, user_id=2, now=T0 + 2 * 3600)
    vanna.add_event(c["id"], "set", 7, user_id=2, now=T0 + 3 * 3600)               # 13:00 da sanab chiqildi: 7 ta
    d = run(vanna.detail(c["id"]))
    assert (d["base"], d["given"], d["returned"], d["current"]) == (7, 1, 0, 8)


def test_edited_or_deleted_shipment_not_double_counted(ms):
    c = cafe(qty=0)
    ms.demands = [demand("d1", "c1", "2026-12-17 11:00:00.000", [pos("p1", "Ванна", 4)])]
    assert run(vanna.overview())["rows"][0]["current"] == 4
    assert run(vanna.overview())["rows"][0]["current"] == 4                           # qayta ochilsa ham 4 (ikki marta emas)
    ms.demands = [demand("d1", "c1", "2026-12-17 11:00:00.000", [pos("p1", "Ванна", 6)])]   # otgruzka tahrirlandi
    assert run(vanna.overview(refresh=True))["rows"][0]["current"] == 6
    ms.demands = []                                                                    # otgruzka o'chirildi
    assert run(vanna.overview(refresh=True))["rows"][0]["current"] == 0
    assert c["id"]


def test_shipment_query_filters_agents_and_time(ms):
    cafe("c1")
    cafe("c2", label="Chilonzor", now=T0 + 60)
    run(vanna.overview())
    path, params = ms.calls[0]
    assert path == "/entity/demand"
    assert f"agent={BASE}/entity/counterparty/c1" in params["filter"]
    assert f"agent={BASE}/entity/counterparty/c2" in params["filter"]
    assert "moment>2026-12-17 10:00:00" in params["filter"]
    assert params["expand"] == "positions.assortment" and params["limit"] == 100


def test_product_name_fetched_when_not_expanded(ms):
    c = cafe(qty=1)
    ms.names = {"p9": "Vanna 5L"}
    ms.demands = [demand("d1", "c1", "2026-12-17 11:00:00.000", [pos("p9", "", 2, expanded=False)])]
    assert run(vanna.detail(c["id"]))["current"] == 3


def test_selected_products_override_keywords(ms):
    c = cafe(qty=0)
    ms.demands = [demand("d1", "c1", "2026-12-17 11:00:00.000",
                         [pos("p1", "Ванна пластик", 2), pos("p7", "Контейнер 5л", 5)])]
    assert run(vanna.detail(c["id"]))["current"] == 2
    vanna.save_settings([], [{"id": "p7", "name": "Контейнер 5л"}])
    assert run(vanna.detail(c["id"]))["current"] == 5
    vanna.save_settings("контейнер, ванна", [])
    assert run(vanna.detail(c["id"]))["current"] == 7
    with pytest.raises(vanna.VannaError):
        vanna.save_settings("", [])


def test_moysklad_down_still_shows_list(monkeypatch):
    async def boom(*a, **kw):
        raise api.MoySkladError("503")
    monkeypatch.setattr(api, "_request", boom)
    cafe(qty=4)
    ov = run(vanna.overview())
    assert ov["rows"][0]["current"] == 4 and ov["error"]


# ---------- kiritish ----------
def test_add_cafe_validation_and_duplicates(ms):
    cafe(rid="r1")
    assert len(vanna.cafes_all()) == 1
    cafe(rid="r1")                                    # tugma ikki marta bosildi — bitta kafe
    assert len(vanna.cafes_all()) == 1
    with pytest.raises(vanna.VannaError, match="ro'yxatda bor"):
        cafe(label="Boshqa nom")
    for bad in ("", "abc", -1, 2.5):
        with pytest.raises(vanna.VannaError):
            vanna.add_cafe("c9", "X", "X", bad, user_id=1)
    with pytest.raises(vanna.VannaError):
        vanna.add_cafe("", "X", "X", 1, user_id=1)


def test_events_idempotent_and_delete(ms):
    c = cafe()
    e1 = vanna.add_event(c["id"], "return", 2, user_id=2, rid="x1")
    e2 = vanna.add_event(c["id"], "return", 2, user_id=2, rid="x1")
    assert e1["id"] == e2["id"] and len(vanna.events_of([c["id"]])) == 2
    with pytest.raises(vanna.VannaError):
        vanna.add_event(c["id"], "return", 0, user_id=2)
    with pytest.raises(vanna.VannaError):
        vanna.add_event(c["id"], "oops", 1, user_id=2)
    first = vanna.events_of([c["id"]])[0]
    with pytest.raises(vanna.VannaError, match="Boshlang'ich"):
        vanna.delete_event(first["id"])
    assert vanna.delete_event(e1["id"])["qty"] == 2
    assert run(vanna.detail(c["id"]))["current"] == 5


def test_format_overview(ms):
    assert "hali yo'q" in vanna.format_overview(run(vanna.overview()))
    cafe(qty=3)
    ms.demands = [demand("d1", "c1", "2026-12-17 11:00:00.000", [pos("p1", "Ванна", 2)])]
    text = vanna.format_overview(run(vanna.overview()))
    assert "jami 5 ta" in text and "Bahor kafe: <b>5</b> ta" in text and "+2 berildi" in text


# ---------- Mini App API ----------
def auth(uid=1):
    return {"Authorization": "tma " + make_init_data(TOKEN, user_id=uid)}


def call(*reqs):
    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1})
        out = []
        async with TestClient(TestServer(app)) as c:
            for method, path, kw in reqs:
                resp = await c.request(method, path, **kw)
                out.append((resp.status, await resp.json()))
        return out
    return run(go())


def test_api_admin_flow(ms):
    body = {"agent_id": "c1", "agent_name": "Бахор", "label": "Bahor kafe", "qty": 5, "rid": "a1"}
    (s1, d1), (s2, ov) = call(("POST", "/api/vanna/cafes", {"json": body, "headers": auth()}),
                              ("GET", "/api/vanna", {"headers": auth()}))
    assert s1 == 200 and d1["current"] == 5 and d1["history"][0]["user"] == "Test"
    assert s2 == 200 and ov["total"] == 5 and ov["role"] == "admin"
    cid = d1["cafe"]["id"]
    (s3, d3), (s4, d4), (s5, _) = call(
        ("POST", f"/api/vanna/cafes/{cid}/events", {"json": {"kind": "return", "qty": 2, "rid": "e1"}, "headers": auth()}),
        ("POST", f"/api/vanna/cafes/{cid}/rename", {"json": {"label": "Bahor (yangi)"}, "headers": auth()}),
        ("POST", "/api/vanna/settings", {"json": {"keywords": ["ванна"], "products": []}, "headers": auth()}))
    assert s3 == 200 and d3["current"] == 3
    assert s4 == 200 and d4["cafe"]["label"] == "Bahor (yangi)"
    assert s5 == 200
    (s6, err), = call(("POST", "/api/vanna/cafes", {"json": body | {"rid": "a2"}, "headers": auth()}))
    assert s6 == 400 and "ro'yxatda bor" in err["error"]
    ev = [h for h in d3["history"] if h["type"] == "event" and h["kind"] == "return"][0]
    (s7, d7), (s8, _), (s9, _) = call(("DELETE", f"/api/vanna/events/{ev['id']}", {"headers": auth()}),
                                      ("DELETE", f"/api/vanna/cafes/{cid}", {"headers": auth()}),
                                      ("GET", f"/api/vanna/cafes/{cid}", {"headers": auth()}))
    assert s7 == 200 and d7["current"] == 5 and s8 == 200 and s9 == 404


def test_api_worker_can_add_and_record_but_not_admin_actions(ms, monkeypatch):
    monkeypatch.setattr(config, "WORKER_IDS", {2})
    body = {"agent_id": "c1", "agent_name": "Бахор", "label": "Bahor kafe", "qty": 4}
    (s1, d1), = call(("POST", "/api/vanna/cafes", {"json": body, "headers": auth(2)}))
    assert s1 == 200
    cid = d1["cafe"]["id"]
    res = call(("GET", "/api/vanna", {"headers": auth(2)}),
               ("GET", f"/api/vanna/cafes/{cid}", {"headers": auth(2)}),
               ("POST", f"/api/vanna/cafes/{cid}/events", {"json": {"kind": "set", "qty": 6}, "headers": auth(2)}),
               ("POST", f"/api/vanna/cafes/{cid}/rename", {"json": {"label": "X"}, "headers": auth(2)}),
               ("DELETE", f"/api/vanna/cafes/{cid}", {"headers": auth(2)}),
               ("POST", "/api/vanna/settings", {"json": {"keywords": ["x"]}, "headers": auth(2)}),
               ("GET", "/api/vanna/products?q=van", {"headers": auth(2)}))
    assert [s for s, _ in res] == [200, 200, 200, 403, 403, 403, 403]
    assert res[2][1]["current"] == 6 and res[0][1]["role"] == "worker"


def test_api_skladchi_and_strangers_blocked(ms, monkeypatch):
    import sklad
    monkeypatch.setattr(sklad, "ids", lambda: {5})
    res = call(("GET", "/api/vanna", {"headers": auth(5)}), ("GET", "/api/vanna", {"headers": auth(9)}))
    assert [s for s, _ in res] == [403, 403]


def test_worker_allowlist():
    ok = wapi.worker_allowed
    assert ok("GET", "/api/vanna") and ok("GET", "/api/vanna/cafes/3") and ok("POST", "/api/vanna/cafes")
    assert ok("POST", "/api/vanna/cafes/3/events")
    for method, path in [("POST", "/api/vanna/settings"), ("GET", "/api/vanna/products"), ("DELETE", "/api/vanna/cafes/3"),
                         ("POST", "/api/vanna/cafes/3/rename"), ("DELETE", "/api/vanna/events/3"), ("POST", "/api/vanna/cafes/3/events/x")]:
        assert not ok(method, path), (method, path)


def test_static_includes_vanna_script():
    from pathlib import Path
    html = (Path(wapi.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
    assert "/static/js/06b-vanna.js" in html
    assert "js/06b-vanna.js" in wapi._assets()
