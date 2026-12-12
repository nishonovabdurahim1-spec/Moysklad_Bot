"""Izohdagi mahsulot skladda yetmasa (minus qoldiq): COMMENT_MINUS siyosati, MoySklad rad etsa otgruzka saqlanadi, Mini App ko'rinishi."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import ai
import autoship
import comment_ai
import comment_items
import config
import moysklad_api as api
from tests.ms_fake import FakeMS, ROW, install, make_order, meta

FANTA = {"id": "pf", "name": "Фанта 1.5л", "meta": meta("product", "pf"), "uom": {"meta": {"href": "x/uom/u1"}},
         "salePrices": [{"value": 1200000, "priceType": {"name": "Розница"}}]}
OK = ("ok", [{"id": "pf", "name": "Фанта 1.5л", "uom": "шт", "score": .95}])


def fake_match(table):
    async def match_line(item):
        st, top = table.get(item["name"].lower(), ("none", []))
        return {**item, "status": st, "matches": top}
    return match_line


def resolve(monkeypatch, stock, minus_mode, qty=10.0, store_id="S1"):
    async def req(method, path, **kw):
        return FANTA

    async def get_stock(product_id=None, store_id=None):
        return [{"stock": stock}]
    monkeypatch.setattr(comment_items, "match_line", fake_match({"fanta": OK}))
    monkeypatch.setattr(api, "_request", req)
    monkeypatch.setattr(api, "get_stock", get_stock)
    monkeypatch.setattr(config, "COMMENT_MINUS", minus_mode)
    return asyncio.run(comment_ai.resolve([{"name": "fanta", "quantity": qty, "unit": "dona"}], [], None, store_id))


def test_enough_stock_adds_without_warning(monkeypatch):
    r = resolve(monkeypatch, 50, "allow")
    assert len(r["positions"]) == 1 and "minusga" not in r["added"][0] and not r["skipped"]


def test_negative_stock_allowed_adds_with_warning(monkeypatch):
    r = resolve(monkeypatch, 4, "allow")          # minus qoldiq oddiy holat: baribir yoziladi, lekin ogohlantiriladi
    assert len(r["positions"]) == 1 and "minusga ketdi" in r["added"][0]


def test_negative_stock_skip_mode_does_not_add(monkeypatch):
    r = resolve(monkeypatch, 4, "skip")
    assert not r["positions"] and "COMMENT_MINUS=skip" in r["skipped"][0]


def test_unknown_stock_is_not_blocking(monkeypatch):
    r = resolve(monkeypatch, 0, "skip", store_id=None)      # ombor noma'lum — tekshiruv o'tkazib yuboriladi
    assert len(r["positions"]) == 1


def test_stock_error_is_not_blocking(monkeypatch):
    async def boom(**kw):
        raise RuntimeError("tarmoq")
    resolve(monkeypatch, 0, "skip")
    monkeypatch.setattr(api, "get_stock", boom)
    r = asyncio.run(comment_ai.resolve([{"name": "fanta", "quantity": 10.0, "unit": "dona"}], [], None, "S1"))
    assert len(r["positions"]) == 1


def test_preview_shows_stock_and_minus(monkeypatch):
    async def req(method, path, **kw):
        return FANTA

    async def get_stock(product_id=None, store_id=None):
        return [{"stock": 4}]
    import abarot

    async def uoms():
        return {"u1": "шт"}
    monkeypatch.setattr(comment_items, "match_line", fake_match({"fanta": OK}))
    monkeypatch.setattr(api, "_request", req)
    monkeypatch.setattr(api, "get_stock", get_stock)
    monkeypatch.setattr(abarot, "_uoms", uoms)
    out = asyncio.run(comment_items.preview("fanta 10 dona", "S1"))
    assert out[0]["stock"] == 4 and out[0]["minus"] is True
    out = asyncio.run(comment_items.preview("fanta 10 dona"))        # ombor yo'q — qoldiq ko'rsatilmaydi
    assert out[0]["stock"] is None and out[0]["minus"] is False


class FallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejected_demand_is_retried_without_comment_items(self):
        fake = FakeMS()
        fake.rows = [dict(ROW)]
        fake.order = make_order(description="+5 ta fanta")
        self.addCleanup(install(fake))
        orig, posts = api._request, []

        async def req(method, path, *, params=None, json_body=None):
            if method == "GET" and path.startswith("/entity/product/"):
                return FANTA
            if method == "POST" and path == "/entity/demand":
                posts.append(len(json_body["positions"]))
                if len(json_body["positions"]) > 1:
                    raise api.MoySkladError("Отрицательные остатки запрещены")
            return await orig(method, path, params=params, json_body=json_body)
        api._request = req
        self.addCleanup(lambda: setattr(api, "_request", orig))
        with patch.object(comment_items, "match_line", fake_match({"fanta": OK})), \
                patch.object(ai, "ask", AsyncMock(return_value='{"items":[{"name":"fanta","quantity":5,"unit":"dona"}]}')):
            demand = await autoship.create_shipment("ord1")
        self.assertEqual(posts, [2, 1])                         # avval izoh bilan, rad etilgach — asosiy pozitsiyalar bilan
        self.assertEqual(demand["name"], "18813")
        self.assertTrue(any("MoySklad rad etdi" in n for n in demand["_notes"]))
        self.assertFalse(any(n.startswith("✅") for n in demand["_notes"]))
