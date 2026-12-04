import asyncio
from datetime import date

import abarot
import moysklad_api as api


def _route(calls):
    async def fake(method, path, **kw):
        p = kw.get("params") or {}
        calls.append((path, p))
        if path == "/entity/counterparty":
            return {"rows": [{"id": "A1", "meta": {"href": "x/counterparty/A1"}}, {"id": "A2", "meta": {"href": "x/counterparty/A2"}}]}
        if path == "/entity/group":
            return {"rows": []}
        if path == "/entity/uom":
            return {"rows": [{"id": "U1", "name": "кг", "meta": {"href": "x/uom/U1"}}]}
        if path == "/entity/customerorder":
            return {"rows": [
                {"id": "O1", "name": "100", "moment": "2026-11-29 09:00:00", "agent": {"id": "A1", "name": "Filial 1", "meta": {"href": "x/counterparty/A1"}}},
                {"id": "O2", "name": "101", "moment": "2026-11-29 10:00:00", "agent": {"id": "A2", "name": "Filial 2", "meta": {"href": "x/counterparty/A2"}}},
                {"id": "O3", "name": "102", "moment": "2026-11-29 10:30:00", "agent": {"id": "ZZ", "name": "Begona", "meta": {"href": "x/counterparty/ZZ"}}}]}
        if path.endswith("/positions"):
            oid = path.split("/")[3]
            prod = {"id": "P1", "name": "Лимон", "meta": {"href": "x/product/P1"}, "uom": {"meta": {"href": "x/uom/U1"}}}
            qty = {"O1": 3, "O2": 7}[oid]
            return {"rows": [{"quantity": qty, "assortment": prod}]}
        raise AssertionError(path)
    return fake


def test_abarot_aggregates_only_group(monkeypatch):
    abarot._cache.clear()
    calls = []
    monkeypatch.setattr(api, "_request", _route(calls))
    res = asyncio.run(abarot.abarot_day(date(2026, 11, 29)))
    assert res["orders"] == 2                                      # «Begona» kirmaydi
    (p,) = res["products"]
    assert p["name"] == "Лимон" and p["total"] == 10 and p["uom"] == "кг"
    assert [(b["agent"], b["qty"]) for b in p["by"]] == [("Filial 2", 7), ("Filial 1", 3)]   # ko'pdan kamga
    assert p["by"][0]["orders"] == [{"id": "O2", "name": "101", "qty": 7}]
    assert [b["agent"] for b in res["branches"]] == ["Filial 1", "Filial 2"]
    flt = next(pr["filter"] for path, pr in calls if path == "/entity/customerorder")
    # 29.11: 28.11 19:00 Toshkent = 17:00 Moskva dan 29.11 17:00 gacha
    assert flt == "moment>2026-11-28 17:00:00;moment<=2026-11-29 17:00:00"


def test_day_window():
    assert abarot.day_window_msk(date(2026, 11, 29)) == ("2026-11-28 17:00:00", "2026-11-29 17:00:00")


def test_orders_paged_with_expand_limit_100(monkeypatch):
    abarot._cache.clear()
    calls = []
    monkeypatch.setattr(api, "_request", _route(calls))
    asyncio.run(abarot.abarot_day(date(2026, 11, 29)))
    p = next(pr for path, pr in calls if path == "/entity/customerorder")
    assert p["expand"] == "agent" and p["limit"] <= 100        # limit>100 bo'lsa MoySklad expand qilmaydi -> nom «?» bo'lib qoladi
