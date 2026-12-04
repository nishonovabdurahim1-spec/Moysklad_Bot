"""Chatdagi /stock: qaysi ombordan qarashni so'raydi."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import services
from handlers import manual
from tests.helpers import ms_row


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def stock_ms(fake_ms, monkeypatch):
    async def products(q, limit=5): return [ms_row("product", "P1", "Fanta"), ms_row("product", "P2", "Cola")]
    async def get_stock(product_id=None, store_id=None):
        return [{"stock": {"S1": 5, "S2": 7}.get(store_id, 12)}]
    monkeypatch.setattr(services, "search_products", products)
    monkeypatch.setattr(services, "get_stock", get_stock)
    manual._stock_queries.clear()
    return fake_ms


def msg():
    return SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())


def kb_buttons(m):
    kb = m.answer.await_args.kwargs["reply_markup"]
    return [(b.text, b.callback_data) for r in kb.inline_keyboard for b in r]


def cb(data, message):
    return SimpleNamespace(data=data, message=message, answer=AsyncMock())


def test_stock_asks_for_warehouse(stock_ms):
    m = msg()
    run(manual.cmd_stock(m, SimpleNamespace(args="fanta")))
    texts = [t for t, _ in kb_buttons(m)]
    assert texts == ["🏬 Barcha omborlar", "Main", "Second"]
    assert all(len(d.encode()) <= 64 for _, d in kb_buttons(m))


def test_stock_pick_specific_store(stock_ms):
    m = msg()
    run(manual.cmd_stock(m, SimpleNamespace(args="fanta")))
    data = dict(kb_buttons(m))["Second"]
    c = cb(data, msg())
    run(manual.cb_stock_pick(c))
    text = c.message.edit_text.await_args.args[0]
    assert "Second" in text and "Fanta: <b>7</b>" in text and "Cola: <b>7</b>" in text


def test_stock_pick_all_stores(stock_ms):
    m = msg()
    run(manual.cmd_stock(m, SimpleNamespace(args="fanta")))
    c = cb(kb_buttons(m)[0][1], msg())
    run(manual.cb_stock_pick(c))
    text = c.message.edit_text.await_args.args[0]
    assert "barcha omborlar" in text and "Fanta: <b>12</b>" in text


def test_single_store_skips_question(stock_ms):
    stock_ms["stores"] = stock_ms["stores"][:1]
    m = msg()
    run(manual.cmd_stock(m, SimpleNamespace(args="fanta")))
    assert "reply_markup" not in m.answer.await_args.kwargs and "Fanta: <b>5</b>" in m.answer.await_args.args[0]


def test_expired_query_and_unknown_store(stock_ms):
    c = cb("stk:deadbeef:all", msg())
    run(manual.cb_stock_pick(c))
    assert c.answer.await_args.kwargs.get("show_alert") is True
    m = msg()
    run(manual.cmd_stock(m, SimpleNamespace(args="fanta")))
    qid = kb_buttons(m)[0][1].split(":")[1]
    c2 = cb(f"stk:{qid}:NOPE", msg())
    run(manual.cb_stock_pick(c2))
    assert c2.answer.await_args.kwargs.get("show_alert") is True


def test_stock_requires_argument(stock_ms):
    m = msg()
    run(manual.cmd_stock(m, SimpleNamespace(args=None)))
    assert "Foydalanish" in m.answer.await_args.args[0]


def test_html_escaped_in_stock(stock_ms, monkeypatch):
    async def products(q, limit=5): return [ms_row("product", "P1", "A&B <x>")]
    monkeypatch.setattr(services, "search_products", products)
    m = msg()
    stock_ms["stores"] = stock_ms["stores"][:1]
    run(manual.cmd_stock(m, SimpleNamespace(args="<b>")))
    text = m.answer.await_args.args[0]
    assert "A&amp;B &lt;x&gt;" in text and "&lt;b&gt;" in text
