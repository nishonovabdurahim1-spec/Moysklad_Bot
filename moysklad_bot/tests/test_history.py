"""Tarix: bazada saqlash, eski bazani yangilash, Mini App API (bot/ilova va MoySklad tarixi)."""
import asyncio
import sqlite3

import pytest
from aiohttp.test_utils import TestClient, TestServer

import database
from tests.helpers import make_init_data
from webapp import api as wapi

TOKEN = "123:secret-token"


def run(coro):
    return asyncio.run(coro)


def auth(uid=1):
    return {"Authorization": "tma " + make_init_data(TOKEN, user_id=uid)}


def call(method, path, **kw):
    async def go():
        app = wapi.create_app(bot_token=TOKEN, admin_ids={1, 2})
        async with TestClient(TestServer(app)) as c:
            resp = await c.request(method, path, **kw)
            try:
                body = await resp.json()
            except Exception:
                body = await resp.text()
            return resp.status, body
    return run(go())


@pytest.fixture(autouse=True)
def empty_documents():
    with sqlite3.connect(database.DB_PATH) as c:
        c.execute("DELETE FROM documents")
    yield


def add(n, user_id=1, doc_type="demand", **kw):
    database.save_document(user_id, doc_type, f"id{n}", f"{n:05d}", **kw)


# ---------- baza ----------
def test_saved_document_keeps_who_where_and_how_much():
    add(1, user_name="Ali Valiyev", source="chat", counterparty="Akmal", total=12500.5,
        org_name="Org", store_name="Main")
    (r,) = database.list_documents()
    assert (r["user_name"], r["source"], r["counterparty"], r["total"]) == ("Ali Valiyev", "chat", "Akmal", 12500.5)
    assert (r["org_name"], r["store_name"], r["name"], r["type"]) == ("Org", "Main", "00001", "demand")
    assert r["created_at"] > 0


def test_old_call_signature_still_works():
    database.save_document(5, "supply", "x", "00007")
    (r,) = database.list_documents()
    assert r["user_name"] == "" and r["source"] == "" and r["total"] == 0.0


def test_list_is_newest_first_and_supports_filters_and_paging():
    add(1, user_id=1, doc_type="supply")
    add(2, user_id=2, doc_type="demand")
    add(3, user_id=1, doc_type="demand")
    assert [r["name"] for r in database.list_documents()] == ["00003", "00002", "00001"]
    assert [r["name"] for r in database.list_documents(doc_type="demand")] == ["00003", "00002"]
    assert [r["name"] for r in database.list_documents(user_id=1)] == ["00003", "00001"]
    assert [r["name"] for r in database.list_documents(limit=1, offset=1)] == ["00002"]


def test_long_text_is_trimmed():
    add(1, user_name="n" * 500, counterparty="c" * 500)
    (r,) = database.list_documents()
    assert len(r["user_name"]) == 100 and len(r["counterparty"]) == 200


def test_old_database_is_migrated_without_losing_rows(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as c:  # tarix ustunlari yo'q eski sxema
        c.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, "
                  "doc_type TEXT, ms_id TEXT, ms_name TEXT, created_at INTEGER)")
        c.execute("INSERT INTO documents (user_id, doc_type, ms_id, ms_name, created_at) "
                  "VALUES (1, 'supply', 'old', '00001', 1700000000)")
    monkeypatch.setattr(database, "DB_PATH", str(path))
    database.init_db()
    database.init_db()  # ikkinchi marta ishga tushirish xato bermasligi kerak
    database.save_document(1, "demand", "new", "00002", user_name="Ali", source="app")
    rows = database.list_documents()
    assert [r["name"] for r in rows] == ["00002", "00001"]
    assert rows[1]["user_name"] == "" and rows[1]["created_at"] == 1700000000


# ---------- /api/history/own ----------
def test_history_requires_auth_and_admin():
    assert call("GET", "/api/history/own")[0] == 401
    assert call("GET", "/api/history/moysklad")[0] == 401
    assert call("GET", "/api/history/own", headers=auth(uid=99))[0] == 403


def test_own_history_returns_rows_with_names():
    add(1, user_name="Ali", source="chat", counterparty="Akmal", total=100)
    status, body = call("GET", "/api/history/own", headers=auth())
    assert status == 200 and body["more"] is False
    assert body["rows"][0]["user_name"] == "Ali" and body["rows"][0]["counterparty"] == "Akmal"


def test_own_history_mine_filter_and_type_filter():
    add(1, user_id=1, doc_type="demand")
    add(2, user_id=2, doc_type="supply")
    _, mine = call("GET", "/api/history/own?mine=1", headers=auth(uid=1))
    assert [r["name"] for r in mine["rows"]] == ["00001"]
    _, supply = call("GET", "/api/history/own?type=supply", headers=auth())
    assert [r["name"] for r in supply["rows"]] == ["00002"]
    assert call("GET", "/api/history/own?type=hack", headers=auth())[0] == 400


def test_own_history_pages():
    for i in range(1, 36):
        add(i)
    _, first = call("GET", "/api/history/own", headers=auth())
    assert len(first["rows"]) == 30 and first["more"] is True
    _, second = call("GET", "/api/history/own?offset=30", headers=auth())
    assert len(second["rows"]) == 5 and second["more"] is False
    assert call("GET", "/api/history/own?offset=abc", headers=auth())[0] == 200  # noto'g'ri offset -> 0


# ---------- ilova hujjat yaratganda tarixga yozadi ----------
def _doc_body():
    return {"request_id": "h1", "direction": "demand", "organization_id": "O1", "store_id": "S1",
            "counterparty_id": "C1", "counterparty_name": "Akmal", "payment_id": "v3",
            "items": [{"product_id": "P1", "quantity": 2, "price": 5000}]}


def test_document_created_in_app_is_recorded(fake_ms, monkeypatch):
    async def create(**kw): return {"id": "DOC1", "name": "00099"}
    monkeypatch.setattr(wapi, "create_document", create)
    status, _ = call("POST", "/api/documents", headers=auth(), json=_doc_body())
    assert status == 200
    (r,) = database.list_documents()
    assert (r["name"], r["source"], r["user_name"], r["counterparty"]) == ("00099", "app", "Test", "Akmal")
    assert (r["total"], r["org_name"], r["store_name"]) == (10000.0, "Org One", "Main")


def test_history_write_failure_does_not_break_document_creation(fake_ms, monkeypatch):
    async def create(**kw): return {"id": "DOC1", "name": "00099"}

    def boom(*a, **k): raise RuntimeError("disk to'la")

    monkeypatch.setattr(wapi, "create_document", create)
    monkeypatch.setattr(wapi, "save_document", boom)
    status, body = call("POST", "/api/documents", headers=auth(), json=_doc_body())
    assert status == 200 and body["name"] == "00099"


# ---------- /api/history/moysklad ----------
def ms_doc(name, moment, sum_=0, agent=None, applicable=True):
    row = {"id": f"id-{name}", "name": name, "moment": moment, "sum": sum_, "applicable": applicable,
           "meta": {"href": f"https://api/entity/x/id-{name}"}}
    if agent:
        row["agent"] = {"name": agent}
    return row


@pytest.fixture
def ms_docs(monkeypatch):
    calls = []
    data = {
        "supply": [ms_doc("S1", "2026-11-18 09:00:00.000", 500000, "Postavshik")],
        "demand": [ms_doc("D2", "2026-11-19 10:30:00.000", 1250000, "Akmal", applicable=False),
                   ms_doc("D1", "2026-11-17 08:00:00.000", 100)],
        "loss": [ms_doc("L1", "2026-11-19 12:00:00.000", 0)],
    }

    async def fake(doc_type, limit=20, offset=0):
        calls.append((doc_type, limit))
        return data[doc_type][:limit]

    monkeypatch.setattr(wapi, "ms_list_documents", fake)
    return calls, data


def test_moysklad_history_merges_types_newest_first(ms_docs):
    calls, _ = ms_docs
    status, body = call("GET", "/api/history/moysklad", headers=auth())
    assert status == 200
    assert [r["name"] for r in body["rows"]] == ["L1", "D2", "S1", "D1"]
    d2 = body["rows"][1]
    assert d2["sum"] == 12500.0 and d2["agent"] == "Akmal" and d2["draft"] is True and d2["type"] == "demand"
    assert body["rows"][2]["draft"] is False
    assert sorted(t for t, _ in calls) == ["demand", "loss", "supply"]


def test_moysklad_history_single_type_and_limit_rules(ms_docs):
    calls, _ = ms_docs
    _, body = call("GET", "/api/history/moysklad?type=demand&limit=1", headers=auth())
    assert [r["name"] for r in body["rows"]] == ["D2"] and body["more"] is True
    assert calls == [("demand", 1)]
    calls.clear()
    call("GET", "/api/history/moysklad?limit=100000", headers=auth())
    assert all(n == 100 for _, n in calls), "limit 100 dan oshmasligi kerak"
    calls.clear()
    call("GET", "/api/history/moysklad?limit=abc", headers=auth())
    assert all(n == 20 for _, n in calls)
    assert call("GET", "/api/history/moysklad?type=hack", headers=auth())[0] == 400


def test_moysklad_history_more_flag(ms_docs):
    _, body = call("GET", "/api/history/moysklad?limit=20", headers=auth())
    assert body["more"] is False


def test_moysklad_history_error_is_reported(monkeypatch):
    async def boom(doc_type, limit=20, offset=0):
        raise wapi.MoySkladError("MoySklad aloqa xatosi")

    monkeypatch.setattr(wapi, "ms_list_documents", boom)
    status, body = call("GET", "/api/history/moysklad", headers=auth())
    assert status == 502 and "MoySklad" in body["error"]
