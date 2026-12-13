"""Telegram qismi: ro'yxat yuborilganda reja ko'rsatiladi, tugma bosilgach hujjatlar ketma-ket va faqat bir marta yaratiladi."""
import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import comment_items
import draft_store
import moysklad_api as api
import stock_sync as ss
from handlers import ostatka as h

with open(os.path.join(os.path.dirname(__file__), "data", "ostatka_list.txt"), encoding="utf-8") as f:
    LIST = f.read()

UID = 1


def run(c):
    return asyncio.run(c)


def msg(text):
    progress = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock())
    m = SimpleNamespace(text=text, from_user=SimpleNamespace(id=UID), answer=AsyncMock(return_value=progress))
    return m, progress


@pytest.fixture(autouse=True)
def env(monkeypatch):
    h._S.clear()
    h._WAIT.clear()

    async def sel(uid):
        return {"id": "ORG", "name": "Cono"}, {"id": "ST", "name": "Asosiy ombor"}

    async def ml(item):
        n = item["name"].lower()
        if "клубника" in n and "вилли" not in n:
            return {**item, "status": "ok", "matches": [{"id": "p1", "name": "Сироп Клубника", "uom": "шт", "score": .95}]}
        if "гель" in n:
            return {**item, "status": "ok", "matches": [{"id": "p3", "name": "Гель для посуды", "uom": "шт", "score": .95}]}
        return {**item, "status": "none", "matches": []}

    async def stock(store_id):
        return {"p1": 40.0, "p3": 2.0}
    monkeypatch.setattr(draft_store, "default_selection", sel)
    monkeypatch.setattr(comment_items, "match_line", ml)
    monkeypatch.setattr(ss, "store_stock", stock)
    monkeypatch.setattr(ss.database, "comment_aliases_all", lambda: [])


def test_filter_accepts_stock_list_and_rejects_orders():
    f = h.IsStockList()
    m, _ = msg(LIST)
    assert run(f(m)) is True
    m, _ = msg("Кола 0.5 24шт\nФанта 10шт")
    assert run(f(m)) is False
    m, _ = msg("/start")
    assert run(f(m)) is False


def test_ostatka_command_makes_next_text_a_stock_list():
    m, _ = msg("Клубника 3 дона\nВишня 2 дона")
    assert run(h.IsStockList()(m)) is False
    run(h.cmd_ostatka(SimpleNamespace(from_user=SimpleNamespace(id=UID), answer=AsyncMock())))
    assert run(h.IsStockList()(m)) is True


def test_plan_is_shown_and_nothing_is_created(monkeypatch):
    created = []

    async def create(*a, **k):
        created.append(a)
        return {"name": "1"}
    monkeypatch.setattr(api, "create_document", create)
    m, progress = msg(LIST)
    run(h.on_stock_list(m))
    assert created == []                                       # reja bosqichida hech narsa yaratilmaydi
    shown = progress.edit_text.call_args.args[0] + "".join(c.args[0] for c in m.answer.call_args_list[1:])
    assert "Qoldiq rejasi" in shown and "Asosiy ombor" in shown
    assert "Сироп Клубника: 40 → <b>34</b> (-6" in shown       # ko'p -> списание
    assert "Гель для посуды: 2 → <b>5</b> (+3" in shown        # kam -> оприходование
    assert "Тархун" in shown                                    # topilmaganlar ham ko'rsatiladi
    assert len(h._S) == 1


def _cb(sid, data):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=UID), answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()))


def test_confirm_creates_docs_once(monkeypatch):
    calls = []

    async def create(doc_type, org, store, items, **kw):
        calls.append(doc_type)
        return {"name": f"{doc_type}-7"}

    async def req(*a, **k):
        return {}
    monkeypatch.setattr(api, "create_document", create)
    monkeypatch.setattr(api, "_request", req)
    m, _ = msg(LIST)
    run(h.on_stock_list(m))
    sid = next(iter(h._S))
    cb = _cb(sid, f"os:go:{sid}:0")
    run(h.cb_go(cb))
    assert sorted(calls) == ["enter", "loss"]
    out = cb.message.answer.call_args.args[0]
    assert "loss-7" in out and "enter-7" in out
    run(h.cb_go(_cb(sid, f"os:go:{sid}:0")))                    # ikkinchi bosish takror hujjat yaratmaydi
    assert sorted(calls) == ["enter", "loss"]


def test_dry_run_and_cancel_create_nothing(monkeypatch):
    async def create(*a, **k):
        raise AssertionError("yaratilmasligi kerak")
    monkeypatch.setattr(api, "create_document", create)
    m, _ = msg(LIST)
    run(h.on_stock_list(m))
    sid = next(iter(h._S))
    cb = _cb(sid, f"os:dry:{sid}")
    run(h.cb_dry(cb))
    assert "Hech narsa yaratilmadi" in cb.message.answer.call_args.args[0]
    cb = _cb(sid, f"os:x:{sid}")
    run(h.cb_cancel(cb))
    assert sid not in h._S


def test_other_users_session_is_rejected():
    m, _ = msg(LIST)
    run(h.on_stock_list(m))
    sid = next(iter(h._S))
    cb = _cb(sid, f"os:go:{sid}:0")
    cb.from_user.id = 2
    run(h.cb_go(cb))
    assert "Muddati o'tdi" in cb.answer.call_args.args[0]


# ---------- hujjat sanasi (kechagi ostatka) ----------
def test_parse_day_and_moment():
    from datetime import date
    today = date(2026, 12, 13)
    assert ss.parse_day("ОСТАТОК 12.12\nКлубника-1 дона", today) == date(2026, 12, 12)
    assert ss.parse_day("ОСТАТОК 12.12.26\nx", today) == date(2026, 12, 12)
    assert ss.parse_day("ОСТАТОК кеча\nx", today) == date(2026, 12, 12)
    assert ss.parse_day("ОСТАТОК КОЛГАН НАРСАЛАР\nx", today) is None
    assert ss.parse_day("ОСТАТОК 31.02\nx", today) is None
    assert ss.parse_day("ОСТАТОК 15.12.2026\nx", today) is None           # kelajak sana
    assert ss.parse_day("ОСТАТОК 31.12\nx", today) == date(2025, 12, 31)   # yil boshida o'tgan yilniki
    assert ss.parse_day("x\ny\nОСТАТОК 12.12", today) is None             # faqat sarlavhadan
    assert ss.day_moment(date(2026, 12, 12)) == "2026-12-12 21:59:00"    # 23:59 Toshkent = 21:59 MoySklad
    assert ss.day_moment(None) is None


def test_yesterday_button_creates_docs_with_yesterday_moment(monkeypatch):
    calls = []

    async def create(doc_type, org, store, items, **kw):
        calls.append((doc_type, kw.get("moment"), kw.get("description")))
        return {"name": "1"}

    async def req(*a, **k):
        return {}
    monkeypatch.setattr(api, "create_document", create)
    monkeypatch.setattr(api, "_request", req)
    m, _ = msg(LIST)
    run(h.on_stock_list(m))
    sid = next(iter(h._S))
    assert h._S[sid]["day"] is None                                       # sarlavhada sana yo'q -> bugun
    yday = h._today() - __import__("datetime").timedelta(days=1)
    cb = _cb(sid, f"os:day:{sid}:y")
    cb.message = SimpleNamespace(answer=AsyncMock(), edit_reply_markup=AsyncMock())
    run(h.cb_day(cb))
    assert h._S[sid]["day"] == yday
    assert "Hujjat sanasi" in cb.message.answer.call_args.args[0] and yday.strftime("%d.%m.%Y") in cb.message.answer.call_args.args[0]
    cb.message.edit_reply_markup.assert_awaited()
    run(h.cb_go(_cb(sid, f"os:go:{sid}:0")))
    assert calls and all(c[1] == ss.day_moment(yday) and c[1].endswith("21:59:00") for c in calls)
    assert all(yday.strftime("%d.%m.%Y") in c[2] for c in calls)


def test_default_day_is_now_and_date_in_header_is_used(monkeypatch):
    calls = []

    async def create(doc_type, org, store, items, **kw):
        calls.append(kw.get("moment"))
        return {"name": "1"}

    async def req(*a, **k):
        return {}
    monkeypatch.setattr(api, "create_document", create)
    monkeypatch.setattr(api, "_request", req)
    m, _ = msg(LIST)
    run(h.on_stock_list(m))
    sid = next(iter(h._S))
    run(h.cb_go(_cb(sid, f"os:go:{sid}:0")))
    assert calls and set(calls) == {None}                                  # sana tanlanmasa — hozirgi vaqt (avvalgidek)
    # sarlavhada sana bo'lsa o'zi olinadi
    h._S.clear()
    y = h._today() - __import__("datetime").timedelta(days=1)
    m, _ = msg(LIST.replace(LIST.splitlines()[0], LIST.splitlines()[0] + " " + y.strftime("%d.%m"), 1))
    run(h.on_stock_list(m))
    assert next(iter(h._S.values()))["day"] == y
