"""Zakaz izohidagi mahsulotlar otgruzkaga avtomatik qo'shiladi (AI tahlili) — xavfsizlik qoidalari bilan."""
import unittest
from unittest.mock import AsyncMock, patch

from tests.ms_fake import FakeMS, install, make_order, meta, ROW, BASE
import ai
import autoship
import comment_ai
import comment_items
import config
import moysklad_api as api

PROD = {"fanta": {"id": "pf", "name": "Фанта 1.5л", "meta": meta("product", "pf"), "uom": "шт",
                  "salePrices": [{"value": 1200000, "priceType": {"name": "Розница"}}]},
        "pepsi": {"id": "pp", "name": "Пепси 1л", "meta": meta("product", "pp"), "uom": "шт",
                  "salePrices": [{"value": 900000, "priceType": {"name": "Розница"}}]}}


def match_factory(table):
    async def match_line(item):
        key = item["name"].lower()
        status, top = table.get(key, ("none", []))
        return {**item, "status": status, "matches": top}
    return match_line


OK_FANTA = ("ok", [{"id": "pf", "name": "Фанта 1.5л", "uom": "шт", "score": 0.95}])


class ParseTests(unittest.TestCase):
    def test_parse_items_filters_bad_rows(self):
        raw = 'Mana javob: {"items":[{"name":"fanta","quantity":"5","unit":"dona"},{"name":"","quantity":2},{"name":"x","quantity":0},{"name":"sprite","quantity":"abc"}]}'
        self.assertEqual(comment_ai.parse_items(raw), [{"name": "fanta", "quantity": 5.0, "unit": "dona"}])
        self.assertEqual(comment_ai.parse_items("json yo'q"), [])
        self.assertEqual(comment_ai.parse_items('{"items": 7}'), [])


class ExtractTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_digit_comment_never_calls_ai(self):
        with patch.object(ai, "ask", AsyncMock()) as m:
            self.assertEqual(await comment_ai.extract("Iltimos tezroq yetkazing"), [])
            self.assertEqual(await comment_ai.extract(""), [])
        m.assert_not_awaited()

    async def test_ai_error_gives_empty(self):
        with patch.object(ai, "ask", AsyncMock(side_effect=ai.AIError("limit"))):
            self.assertEqual(await comment_ai.extract("+5 fanta"), [])


class ShipmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = FakeMS()
        self.fake.rows = [dict(ROW)]
        self.fake.order = make_order(description="Chilonzor. +5 ta fanta, 2 ta sprite, 3 quti pepsi, kola 2. Tel 90 123 45 67")
        self.addCleanup(install(self.fake))
        orig = api._request

        async def req(method, path, *, params=None, json_body=None):
            if method == "GET" and path.startswith("/entity/product/"):
                pid = path.rsplit("/", 1)[-1]
                return next(p for p in PROD.values() if p["id"] == pid)
            return await orig(method, path, params=params, json_body=json_body)
        api._request = req
        self.addCleanup(lambda: setattr(api, "_request", orig))
        self.ai_json = ('{"items":[{"name":"fanta","quantity":5,"unit":"dona"},{"name":"sprite","quantity":2,"unit":"dona"},'
                        '{"name":"pepsi","quantity":3,"unit":"quti"},{"name":"kola","quantity":2,"unit":null}]}')

    def run_ship(self, table=None):
        table = table or {"fanta": OK_FANTA, "sprite": ("maybe", [{"id": "a", "name": "Спрайт 1л", "uom": "шт", "score": .7}]),
                          "pepsi": ("ok", [{"id": "pp", "name": "Пепси 1л", "uom": "шт", "score": .95}])}
        return patch.multiple("comment_items", match_line=match_factory(table)), patch.object(ai, "ask", AsyncMock(return_value=self.ai_json))

    async def test_exact_items_added_unsure_ones_reported(self):
        p1, p2 = self.run_ship()
        with p1, p2:
            demand = await autoship.create_shipment("ord1")
        body = self.fake.posts[0]
        self.assertEqual(len(body["positions"]), 2)                               # asl pozitsiya + fanta
        added = body["positions"][1]
        self.assertEqual((added["quantity"], added["price"]), (5, 1200000))
        self.assertEqual(added["assortment"]["meta"]["href"], meta("product", "pf")["href"])
        notes = demand["_notes"]
        self.assertIn("✅ Qo'shildi: Фанта 1.5л × 5", notes)
        self.assertTrue(any("sprite" in n and "aniq emas" in n and "Спрайт 1л" in n for n in notes))   # taxmin qilinmaydi
        self.assertTrue(any("Пепси 1л" in n and "quti" in n and "/quti" in n for n in notes))    # nisbat noma'lum — taxmin qilinmaydi
        self.assertTrue(any("kola" in n and "topilmadi" in n for n in notes))

    async def test_product_already_in_order_is_not_duplicated(self):
        self.fake.rows = [dict(ROW), {**ROW, "assortment": {"name": "Фанта 1.5л", "meta": meta("product", "pf")}}]
        p1, p2 = self.run_ship()
        with p1, p2:
            demand = await autoship.create_shipment("ord1")
        self.assertEqual(len(self.fake.posts[0]["positions"]), 2)                 # ko'paymadi
        self.assertTrue(any("allaqachon bor" in n for n in demand["_notes"]))

    async def test_disabled_flag_skips_everything(self):
        p1, p2 = self.run_ship()
        with p1, p2 as ask, patch.object(config, "COMMENT_ITEMS", False):
            demand = await autoship.create_shipment("ord1")
        ask.assert_not_awaited()
        self.assertNotIn("_notes", demand)
        self.assertEqual(len(self.fake.posts[0]["positions"]), 1)

    async def test_ai_failure_does_not_block_shipment(self):
        with patch.object(ai, "ask", AsyncMock(side_effect=RuntimeError("tarmoq"))):
            demand = await autoship.create_shipment("ord1")
        self.assertEqual(demand["name"], "18813")
        self.assertEqual(len(self.fake.posts[0]["positions"]), 1)

    async def test_empty_comment_no_ai(self):
        self.fake.order = make_order(description="")
        with patch.object(ai, "ask", AsyncMock()) as ask:
            await autoship.create_shipment("ord1")
        ask.assert_not_awaited()
