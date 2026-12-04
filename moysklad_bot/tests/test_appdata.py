"""appdata.py: zakazlar ro'yxati, tafsilot, holat va izoh (soxta MoySklad bilan)."""
import re
import unittest

from tests.ms_fake import FakeMS, install, make_order, meta, ROW, demand
import autoship
import appdata


class AppDataTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = FakeMS()
        self.fake.rows = [dict(ROW)]
        self.addCleanup(install(self.fake))

    async def test_list_orders_filters(self):
        o = make_order(sum=500000)
        self.fake.list_rows = [o]
        res = await appdata.list_orders("Собран", "бахор")
        self.assertEqual(res[0]["state"], "Собран")
        pr = self.fake.params[("GET", "/entity/customerorder")]
        self.assertEqual((pr["filter"], pr["search"]), ("state=st/sobran", "бахор"))
        await appdata.list_orders("all")
        self.assertNotIn("filter", self.fake.params[("GET", "/entity/customerorder")])

    async def test_list_ship_orders_skips_shipped(self):
        a = make_order(agent="Аэропорт Duty Free", sum=2500000, description="izoh")
        b = make_order(demands=[{"meta": meta("demand", "d1")}]); b["id"] = "ord2"
        self.fake.list_rows = [a, b]
        res = await autoship.list_ship_orders()
        self.assertEqual(len(res), 1)
        self.assertEqual((res[0]["id"], res[0]["sum"], res[0]["airport"]), ("ord1", 25000.0, True))
        self.assertEqual(self.fake.params[("GET", "/entity/customerorder")]["filter"], "state=st/sobran")

    async def test_detail_actions_by_state(self):
        cases = {"Новый": [None, "Подтвержден"], "Подтвержден": [None], "Собран": [None], "Отгружен": []}
        for state, expected in cases.items():
            self.fake.order = make_order(state=state)
            d = await appdata.order_detail("ord1")
            self.assertEqual([a.get("state") for a in d["actions"]], expected, state)
        self.fake.order = make_order(state="Собран", demands=[{"meta": meta("demand", "d1")}])
        d = await appdata.order_detail("ord1")
        self.assertTrue(d["has_demand"]); self.assertEqual(d["actions"], [])
        self.assertEqual(d["total"], 15000.0)

    async def test_set_state(self):
        self.fake.order = make_order(state="Новый")
        self.assertEqual(await appdata.set_order_state("ord1", "Собран"), "Собран")
        self.assertEqual(self.fake.puts[0][1]["state"]["meta"]["href"], "st/sobran")
        with self.assertRaises(autoship.ShippingError):
            await appdata.set_order_state("ord1", "Отгружен")          # ruxsat etilmagan
        self.fake.order = make_order(demands=[{"meta": meta("demand", "d1")}])
        with self.assertRaises(autoship.ShippingError):
            await appdata.set_order_state("ord1", "Собран")            # otgruzka qilingan

    async def test_set_comment(self):
        self.assertEqual(await appdata.set_order_comment("ord1", "  yangi izoh "), "yangi izoh")
        self.assertEqual(self.fake.puts[0][1], {"description": "yangi izoh"})

    async def test_summary(self):
        self.fake.demand_rows = [demand("1", 1000000), demand("2", 500000, applicable=False)]
        o = make_order(sum=250000)
        self.fake.list_rows = [o]
        s = await appdata.summary()
        self.assertEqual((s["pending"], s["today_count"], s["today_sum"]), (1, 1, 10000.0))
        flt = self.fake.params[("GET", "/entity/demand")]["filter"]
        self.assertTrue(re.fullmatch(r"moment>=\d{4}-\d\d-\d\d 22:00:00", flt), flt)


if __name__ == "__main__":
    unittest.main()


class EditAndShipTests(unittest.IsolatedAsyncioTestCase):
    """Zakazni o'zgartirish va «Новый» zakazni bir tugma bilan otgruzka qilish."""
    def setUp(self):
        self.fake = FakeMS()
        r1 = dict(ROW); r1.update(id="pos1", meta=meta("customerorder/ord1/positions", "pos1"))
        r2 = dict(ROW); r2.update(id="pos2", meta=meta("customerorder/ord1/positions", "pos2"))
        self.fake.rows = [r1, r2]
        self.addCleanup(install(self.fake))

    async def test_update_items_changes_qty_price_and_removes(self):
        await appdata.update_order_items("ord1", [{"id": "pos1", "quantity": 4, "price": 4500}])
        path, body = self.fake.puts[-1]
        self.assertEqual(path, "/entity/customerorder/ord1")
        self.assertEqual(len(body["positions"]), 1)                      # pos2 o'chirildi
        self.assertEqual((body["positions"][0]["quantity"], body["positions"][0]["price"]), (4, 450000))

    async def test_update_items_validation(self):
        for bad in ([], [{"id": "pos1", "quantity": 0, "price": 1}], [{"id": "pos1", "quantity": 1, "price": -5}],
                    [{"id": "nope", "quantity": 1, "price": 1}], [{"quantity": 1}]):
            with self.assertRaises(autoship.ShippingError):
                await appdata.update_order_items("ord1", bad)
        self.assertEqual(self.fake.puts, [])

    async def test_shipped_order_updates_linked_demand_too(self):
        """Otgruzka qilingan zakaz o'zgartirilsa — otgruzka ham (mahsulot bo'yicha moslab) yangilanadi."""
        self.fake.order = make_order(demands=[{"meta": meta("demand", "d1")}])
        pa = meta("product", "pA"); pb = meta("product", "pB")
        self.fake.rows[0]["assortment"] = {"name": "A", "meta": pa}
        self.fake.rows[1]["assortment"] = {"name": "B", "meta": pb}
        self.fake.demand_positions = [
            {"meta": meta("demand/d1/positions", "dp1"), "assortment": {"meta": pa}, "quantity": 1, "price": 450000},
            {"meta": meta("demand/d1/positions", "dp2"), "assortment": {"meta": pb}, "quantity": 1, "price": 450000},
            {"meta": meta("demand/d1/positions", "dp3"), "assortment": {"meta": meta("product", "pX")}, "quantity": 2},
        ]
        await appdata.update_order_items("ord1", [{"id": "pos1", "quantity": 4, "price": 4500}])   # pos2 (B) o'chirildi
        demand_put = next(b for p, b in self.fake.puts if p.startswith("/entity/demand/"))
        qs = [(x["meta"]["href"].rsplit("/", 1)[-1], x.get("quantity")) for x in demand_put["positions"]]
        self.assertEqual(qs, [("dp1", 4.0), ("dp3", None)])        # A yangilandi, B chiqdi, X tegilmadi
        order_put = next(b for p, b in self.fake.puts if p.startswith("/entity/customerorder/"))
        self.assertEqual(len(order_put["positions"]), 1)

    async def test_two_demands_not_editable(self):
        self.fake.order = make_order(demands=[{"meta": meta("demand", "d1")}, {"meta": meta("demand", "d2")}])
        with self.assertRaises(autoship.ShippingError):
            await appdata.update_order_items("ord1", [{"id": "pos1", "quantity": 1, "price": 1}])
        self.assertEqual(self.fake.puts, [])

    async def test_new_order_ships_in_one_step_and_becomes_sobran(self):
        self.fake.order = make_order(state="Новый")
        demand_ = await autoship.create_shipment("ord1", promote=True)
        self.assertEqual(demand_["name"], "18813")
        put_path, put_body = self.fake.puts[0]
        self.assertEqual(put_body["state"]["meta"]["href"], "st/sobran")  # avval «Собран»
        self.assertEqual(self.fake.posts[-1]["customerOrder"]["meta"]["href"],
                         self.fake.order["meta"]["href"])                 # keyin otgruzka

    async def test_new_order_without_promote_is_skipped(self):
        self.fake.order = make_order(state="Новый")
        with self.assertRaises(autoship.ShippingSkip):
            await autoship.create_shipment("ord1")
        self.assertEqual(self.fake.puts, [])

    async def test_ship_with_chosen_store_and_state(self):
        self.fake.order = make_order(state="Собран")
        await autoship.create_shipment("ord1", store_id="s2", state_name="Оплачено")
        body = self.fake.posts[-1]
        self.assertTrue(body["store"]["meta"]["href"].endswith("/entity/store/s2"))
        self.assertEqual(body["state"]["meta"]["href"], "x/st1")
        with self.assertRaises(autoship.ShippingError):
            await autoship.create_shipment("ord1", state_name="Yo'q holat")
        with self.assertRaises(autoship.ShippingError):
            await autoship.create_shipment("ord1", store_id="nope-store")

    async def test_detail_has_ship_options(self):
        d = await appdata.order_detail("ord1")
        self.assertEqual(d["items"][0]["id"], "pos1")
        self.assertEqual([s["id"] for s in d["stores"]], ["s1", "s2"])
        self.assertEqual(d["default_store_id"], "s1")
        self.assertIn("Точка", d["demand_states"])

    async def test_add_new_product_to_order(self):
        """Izohda so'ralgan mahsulotni zakazga qo'shish: mavjudlari saqlanadi, yangisi assortment bilan qo'shiladi."""
        await appdata.update_order_items("ord1", [
            {"id": "pos1", "quantity": 1, "price": 4500},
            {"id": "pos2", "quantity": 1, "price": 4500},
            {"product_id": "newprod-1234", "quantity": 3, "price": 9000},
        ])
        body = next(b for p, b in self.fake.puts if p == "/entity/customerorder/ord1")
        self.assertEqual(len(body["positions"]), 3)
        new = body["positions"][-1]
        self.assertTrue(new["assortment"]["meta"]["href"].endswith("/entity/product/newprod-1234"))
        self.assertEqual((new["quantity"], new["price"]), (3, 900000))
        self.assertNotIn("meta", new)                                  # meta yo'q -> yangi pozitsiya

    async def test_add_product_validation(self):
        for bad in ([{"product_id": "x y!", "quantity": 1, "price": 1}],      # noto'g'ri ID
                    [{"quantity": 1, "price": 1}],                              # id ham, product_id ham yo'q
                    [{"product_id": "newprod-1234", "quantity": 0, "price": 1}]):
            with self.assertRaises(autoship.ShippingError):
                await appdata.update_order_items("ord1", [{"id": "pos1", "quantity": 1, "price": 1}] + bad)
        self.assertEqual(self.fake.puts, [])

    async def test_added_product_also_goes_to_shipped_demand(self):
        self.fake.order = make_order(demands=[{"meta": meta("demand", "d1")}])
        pa = meta("product", "pA")
        self.fake.rows[0]["assortment"] = {"name": "A", "meta": pa}
        self.fake.rows[1]["assortment"] = {"name": "B", "meta": meta("product", "pB")}
        self.fake.demand_positions = [
            {"meta": meta("demand/d1/positions", "dp1"), "assortment": {"meta": pa}, "quantity": 1, "price": 450000},
            {"meta": meta("demand/d1/positions", "dp2"), "assortment": {"meta": meta("product", "pB")}, "quantity": 1, "price": 450000},
        ]
        await appdata.update_order_items("ord1", [
            {"id": "pos1", "quantity": 1, "price": 4500}, {"id": "pos2", "quantity": 1, "price": 4500},
            {"product_id": "newprod-1234", "quantity": 2, "price": 7000}])
        demand_put = next(b for p, b in self.fake.puts if p.startswith("/entity/demand/"))
        self.assertEqual(len(demand_put["positions"]), 3)
        self.assertEqual(demand_put["positions"][-1]["quantity"], 2)

    async def test_detail_items_have_product_and_agent_ids(self):
        d = await appdata.order_detail("ord1")
        self.assertIn("product_id", d["items"][0])
        self.assertIn("agent_id", d)


def test_update_doc_items_supply(monkeypatch):
    import asyncio
    import appdata
    calls = []
    pos = {"rows": [
        {"id": "p1", "meta": {"href": "x/supply/s1/positions/p1"}, "quantity": 5, "price": 1000},
        {"id": "p2", "meta": {"href": "x/supply/s1/positions/p2"}, "quantity": 2, "price": 500}]}

    async def fake(method, path, **kw):
        calls.append((method, path, kw.get("json_body")))
        if path.endswith("/positions"):
            return pos
        if method == "PUT":
            return {}
        return {"id": "s1", "name": "00482", "meta": {"href": "x/supply/s1"}}

    monkeypatch.setattr(appdata.api, "_request", fake)
    asyncio.run(appdata.update_doc_items("supply", "s1", [{"id": "p1", "quantity": 7, "price": 20}]))
    put = next(c for c in calls if c[0] == "PUT")
    assert put[1] == "/entity/supply/s1"
    assert put[2]["positions"] == [{"meta": pos["rows"][0]["meta"], "quantity": 7.0, "price": 2000}]   # p2 o'chdi


def test_update_doc_items_rejects_linked_demand(monkeypatch):
    import asyncio
    import pytest
    import appdata

    async def fake(method, path, **kw):
        return {"rows": []} if path.endswith("/positions") else {"customerOrder": {"meta": {"href": "x"}}}

    monkeypatch.setattr(appdata.api, "_request", fake)
    with pytest.raises(appdata.ShippingError):
        asyncio.run(appdata.update_doc_items("demand", "d1", [{"id": "p1", "quantity": 1, "price": 1}]))


def test_tashkent_to_moysklad_and_set_moment(monkeypatch):
    import asyncio
    import pytest
    import appdata
    from moysklad_api import tashkent_to_moysklad as f
    assert f("2026-11-25T18:30") == "2026-11-25 16:30:00"
    assert f("2026-11-25T01:15") == "2026-11-24 23:15:00"        # kun orqaga o'tadi
    assert f("") is None
    with pytest.raises(ValueError):
        f("kecha")
    puts = []

    async def fake(method, path, **kw):
        puts.append((method, path, kw.get("json_body")))
        return {}

    async def fake_order(oid):
        return {"demands": [{"meta": {"href": "https://x/entity/demand/dem-1"}}]}

    monkeypatch.setattr(appdata.api, "_request", fake)
    monkeypatch.setattr(appdata, "fetch_order", fake_order)
    asyncio.run(appdata.set_moment("customerorder", "ord-1", "2026-11-25T18:30"))
    assert ("PUT", "/entity/demand/dem-1", {"moment": "2026-11-25 16:30:00"}) in puts
    assert ("PUT", "/entity/customerorder/ord-1", {"moment": "2026-11-25 16:30:00"}) in puts


def test_list_demands_date_filter(monkeypatch):
    import asyncio
    import appdata
    seen = {}

    async def fake(method, path, **kw):
        seen.update(kw.get("params") or {})
        return {"rows": []}

    monkeypatch.setattr(appdata.api, "_request", fake)
    asyncio.run(appdata.list_demands("RODENA", date_from="2026-11-01", date_to="2026-11-26"))
    assert seen["search"] == "RODENA" and seen["limit"] == 100
    assert seen["filter"] == "moment>=2026-10-31 22:00:00;moment<=2026-11-26 21:59:00"
