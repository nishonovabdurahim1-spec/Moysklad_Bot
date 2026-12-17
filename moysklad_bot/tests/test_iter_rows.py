"""moysklad_api.iter_rows: ro'yxat sahifama-sahifa o'qiladi, katta ro'yxat birdaniga xotirada yig'ilmaydi."""
import asyncio
from datetime import date

import debt_report
import debts
import moysklad_api as api

BASE = api.MOYSKLAD_BASE_URL


def _fake(rows, calls):
    async def req(method, path, params=None, json_body=None):
        if path.endswith("/entity/demand"):
            calls.append((params["limit"], params["offset"]))
            o = params["offset"]
            return {"rows": rows[o:o + params["limit"]]}
        return {"name": "Ag"}
    return req


def test_iter_rows_pages_and_stops(monkeypatch):
    rows = [{"i": i} for i in range(450)]
    calls = []
    monkeypatch.setattr(api, "_request", _fake(rows, calls))

    async def run():
        return [len(p) async for p in api.iter_rows("/entity/demand", {"filter": "x"})]
    assert asyncio.run(run()) == [200, 200, 50]
    assert calls == [(200, 0), (200, 200), (200, 400)]


def test_iter_rows_exact_multiple_ends_on_empty_page(monkeypatch):
    calls = []
    monkeypatch.setattr(api, "_request", _fake([{"i": i} for i in range(400)], calls))

    async def run():
        return [len(p) async for p in api.iter_rows("/entity/demand")]
    assert asyncio.run(run()) == [200, 200]          # bo'sh sahifa berilmaydi
    assert calls[-1] == (200, 400)


def test_overdue_reads_in_small_pages(monkeypatch):
    monkeypatch.setattr(debts, "today", lambda: date(2026, 12, 10))
    ag = {"meta": {"href": f"{BASE}/entity/counterparty/c1"}}
    rows = [{"sum": 1000, "payedSum": 0, "moment": "2026-09-01 10:00:00.000", "agent": ag} for _ in range(1050)]
    calls = []
    monkeypatch.setattr(api, "_request", _fake(rows, calls))
    rep = asyncio.run(debt_report.overdue(30))
    assert rep["agents"][0]["n"] == 1050 and rep["total"] == 1050 * 1000
    assert all(lim == 200 for lim, _ in calls) and len(calls) == 6


def test_unpaid_demands_reads_in_small_pages(monkeypatch):
    rows = [{"id": f"d{i}", "name": str(i), "sum": 500, "payedSum": 500 if i % 2 else 0,
             "moment": "2026-09-01 10:00:00.000", "meta": {"href": f"{BASE}/entity/demand/d{i}"}} for i in range(300)]
    calls = []
    monkeypatch.setattr(api, "_request", _fake(rows, calls))
    dems = asyncio.run(debts.unpaid_demands("c1"))
    assert len(dems) == 150 and calls == [(200, 0), (200, 200)]
