"""Qoldiq jadvali: barcha mahsulotlar × omborlar (Mini App → Qoldiq → Ko'rish)."""
import pytest

import config
import moysklad_api as api
import services
from tests.test_webapp_api import auth, call, ms  # noqa: F401  (ms — fixture)


def row(pid, name, stock, reserve=0, article=""):
    return {"meta": {"href": f"https://x/entity/product/{pid}", "type": "product"}, "name": name, "article": article,
            "stock": stock, "reserve": reserve}


DATA = {   # ombor id -> qatorlar (MoySklad har ombor uchun alohida qaytaradi)
    "S1": [row("a", "Смесь Ванильная 1 кг", 120, 20), row("b", "Фанта 1.5 л", 4), row("c", "Какао 1 кг", 9, article="K-1")],
    "S2": [row("a", "Смесь Ванильная 1 кг", 0), row("b", "Фанта 1.5 л", 10), row("c", "Какао 1 кг", 3), row("d", "Сироп Мята", 0)],
}


@pytest.fixture
def table(ms, monkeypatch):  # noqa: F811
    services._TABLE_CACHE.clear()
    calls = []

    async def req(method, path, *, params=None, json_body=None):
        sid = params["filter"].rsplit("/", 1)[-1]
        calls.append((sid, params.get("offset")))
        return {"rows": DATA.get(sid, [])[params.get("offset", 0):]}
    monkeypatch.setattr(api, "_request", req)
    return calls


def test_table_merges_stores_into_columns(table):
    st, out = call("GET", "/api/stock-table", headers=auth())
    assert st == 200 and [s["id"] for s in out["stores"]] == ["S1", "S2"]
    by = {r["name"]: r for r in out["rows"]}
    v = by["Смесь Ванильная 1 кг"]
    assert v["stock"] == [120, 0] and v["total"] == 120 and v["reserve"] == 20 and v["available"] == 100
    assert by["Сироп Мята"]["stock"] == [0, 0]                         # faqat bitta omborda ko'ringan mahsulot ham bor
    assert [r["name"] for r in out["rows"]] == sorted((r["name"] for r in out["rows"]), key=str.lower)
    assert out["low_cell"] == config.STOCK_LOW_CELL


def test_table_filters_and_search(table):
    names = lambda path: [r["name"] for r in call("GET", path, headers=auth())[1]["rows"]]  # noqa: E731
    assert names("/api/stock-table?filter=out") == ["Сироп Мята"]
    assert names("/api/stock-table?filter=low") == ["Какао 1 кг", "Фанта 1.5 л"]          # 0 < jami ≤ 20
    assert names("/api/stock-table?q=фанта") == ["Фанта 1.5 л"]
    assert names("/api/stock-table?q=k-1") == ["Какао 1 кг"]                               # artikul bo'yicha
    assert len(names("/api/stock-table?filter=nonsense")) == 4                            # noto'g'ri filtr → hammasi
    assert call("GET", "/api/stock-table?filter=low", headers=auth())[1]["count"] == 2


def test_table_is_cached_and_requires_admin(table, monkeypatch):
    call("GET", "/api/stock-table", headers=auth())
    n = len(table)
    call("GET", "/api/stock-table?q=фанта", headers=auth())
    assert len(table) == n                                                                # 60 soniya ichida MoySklad'ga qayta bormaydi
    assert call("GET", "/api/stock-table")[0] == 401
    assert call("GET", "/api/stock-table", headers=auth(uid=777))[0] == 403
    monkeypatch.setattr(config, "WORKER_IDS", {2})
    assert call("GET", "/api/stock-table", headers=auth(uid=2))[0] == 403               # ishchi qoldiqni ko'rmaydi


def test_table_paginates_over_1000(ms, monkeypatch):  # noqa: F811
    services._TABLE_CACHE.clear()
    big = [row(f"p{i}", f"T{i:04d}", 1) for i in range(1500)]

    async def req(method, path, *, params=None, json_body=None):
        o = params.get("offset", 0)
        return {"rows": big[o:o + 1000] if params["filter"].endswith("S1") else []}
    monkeypatch.setattr(api, "_request", req)
    out = call("GET", "/api/stock-table", headers=auth())[1]
    assert out["count"] == 1500 and len(out["rows"]) == 300                              # javob 300 ta bilan cheklanadi


def test_short_store_names(monkeypatch):
    assert services.short_store_name("Green life Склад") == "G.life"
    assert services.short_store_name("Новый цех Склад") == "Цех"
    assert services.short_store_name("Сергили Склад") == "Serg."
    monkeypatch.setattr(config, "STORE_SHORT_NAMES", "")
    assert services.short_store_name("Main Склад") == "Main"
    assert services.short_store_name("Очень длинное название склад") == "Очень."


def test_cache_cleared_after_any_successful_write(table):
    call("GET", "/api/stock-table", headers=auth())
    assert services._TABLE_CACHE
    call("POST", "/api/count/preview", headers=auth(), json={})                         # 400 — keshga tegmaydi
    assert services._TABLE_CACHE
    call("POST", "/api/counterparties", headers=auth(), json={"name": "Yangi"})         # muvaffaqiyatli yozuv
    assert not services._TABLE_CACHE
