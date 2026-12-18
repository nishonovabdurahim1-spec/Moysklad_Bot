"""autoship.py: otgruzka mantig'i (soxta MoySklad bilan). Muhim: avvalgi qoida va holatlar."""
import unittest

from tests.ms_fake import FakeMS, install, make_order, meta, ROW, BASE
import autoship
import database


class AutoshipTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = FakeMS()
        self.fake.rows = [dict(ROW)]
        self.addCleanup(install(self.fake))

    # --- qoidalar ---
    def test_airport_names(self):
        for n in ("Аэропорт (Cono)", "Аэропорт Duty Free", "Аэропорт Прилёт (Cono)",
                  "аэропорт прилет (cono)", "  Аэропорт   Duty Free "):
            self.assertTrue(autoship.is_airport(n), n)
        for n in ("Аэропорт", "Магазин Бахор", "", None):
            self.assertFalse(autoship.is_airport(n), n)

    async def test_org_airport_vs_other(self):
        self.fake.order = make_order(agent="Аэропорт Duty Free")
        ctx = await autoship.prepare("ord1")
        self.assertIn("HASANOV", ctx["org"]["name"])
        self.fake.order = make_order(agent="Магазин Бахор")
        ctx = await autoship.prepare("ord1")
        self.assertIn("UNIGEL", ctx["org"]["name"])
        self.assertEqual(ctx["store"]["name"], "Green life Склад")

    # --- o'tkazib yuborish holatlari ---
    async def test_skip_when_not_sobran(self):
        self.fake.order = make_order(state="Новый")
        with self.assertRaises(autoship.ShippingSkip) as cm:
            await autoship.prepare("ord1")
        self.assertEqual(cm.exception.reason, "not_trigger")

    async def test_skip_when_demand_exists(self):
        self.fake.order = make_order(demands=[{"meta": meta("demand", "d9")}])
        with self.assertRaises(autoship.ShippingSkip) as cm:
            await autoship.prepare("ord1")
        self.assertEqual(cm.exception.reason, "has_demand")

    async def test_error_without_positions(self):
        self.fake.rows = []
        with self.assertRaises(autoship.ShippingError):
            await autoship.prepare("ord1")

    # --- webhook va takrorlanish ---
    def test_extract_order_ids(self):
        payload = {"events": [
            {"meta": {"type": "customerorder", "href": f"{BASE}/entity/customerorder/aaa"}, "action": "UPDATE"},
            {"meta": {"type": "customerorder", "href": f"{BASE}/entity/customerorder/aaa?x=1"}, "action": "UPDATE"},
            {"meta": {"type": "customerorder", "href": f"{BASE}/entity/customerorder/bbb"}, "action": "CREATE"},
            {"meta": {"type": "customerorder", "href": f"{BASE}/entity/customerorder/ccc"}, "action": "DELETE"},
            {"meta": {"type": "demand", "href": f"{BASE}/entity/demand/ddd"}, "action": "UPDATE"},
        ]}
        self.assertEqual(autoship.extract_order_ids(payload), ["aaa", "bbb"])
        self.assertEqual(autoship.extract_order_ids({}), [])

    async def test_check_order_notifies_once(self):
        self.assertIsNotNone(await autoship.check_order("ord1"))
        self.assertIsNone(await autoship.check_order("ord1"))     # ikkinchi webhook — jim

    async def test_resend_after_leaving_and_returning_to_sobran(self):
        self.assertIsNotNone(await autoship.check_order("ord1"))
        database.ship_set_status("ord1", "rejected")
        self.assertIsNone(await autoship.check_order("ord1"))     # rad etilgan — qayta so'ramaydi
        self.fake.order = make_order(state="Новый")
        self.assertIsNone(await autoship.check_order("ord1"))     # holat o'zgardi — yozuv o'chdi
        self.fake.order = make_order(state="Собран")
        self.assertIsNotNone(await autoship.check_order("ord1"))  # qayta Собран — yana so'raydi

    # --- ko'rinish matni ---
    async def test_preview_shows_comment_and_sum(self):
        self.fake.order = make_order(description="Yana 5 kg mango qo'shing <b>")
        text = await autoship.check_order("ord1")
        self.assertIn("Yana 5 kg mango", text)
        self.assertIn("&lt;b&gt;", text)                          # HTML himoyalangan
        self.assertIn("15 000", text)
        self.assertIn("Green life", text)

    # --- otgruzka tanasi ---
    async def test_create_shipment_body(self):
        res = await autoship.create_shipment("ord1")
        self.assertEqual(res["name"], "18813")
        body = self.fake.posts[0]
        self.assertTrue(body["applicable"])
        self.assertEqual(body["state"]["meta"]["href"], "x/st2")               # Точка
        self.assertEqual(body["customerOrder"]["meta"]["href"], f"{BASE}/entity/customerorder/ord1")
        self.assertEqual(body["store"]["meta"]["href"], f"{BASE}/entity/store/s1")
        self.assertEqual(body["organization"]["meta"]["href"], f"{BASE}/entity/organization/o2")
        pos = body["positions"][0]
        self.assertEqual((pos["quantity"], pos["price"], pos["vat"]), (1, 1500000, 12))
        self.assertEqual(body["attributes"][0]["value"]["meta"]["href"], "x/e2")   # Без оплаты

    async def test_excel_order_ships_as_dogovor_perechislenie(self):
        for desc in ("Excel zakaz №000000415160 (Теген 13 Наманган). Yetkazish: 2026-12-21",
                     "Excel № 000000415160 · Теген · 13 Наманган · yetkazish 21.12.2026"):
            self.fake.posts.clear()
            self.fake.order = make_order(agent="Т13 ТЕГЕН НАМАНГАН 6 МИКРОРАЙОН", description=desc)
            res = await autoship.create_shipment("ord1")
            body = self.fake.posts[0]
            self.assertEqual(body["state"]["meta"]["href"], "x/st3")                     # Договор
            self.assertEqual(body["attributes"][0]["value"]["meta"]["href"], "x/e3")     # Перечисление
            self.assertEqual(res["_state"], "Договор")

    async def test_normal_order_still_tochka(self):
        self.fake.order = make_order(description="Yana 5 kg mango")
        res = await autoship.create_shipment("ord1")
        self.assertEqual(self.fake.posts[0]["state"]["meta"]["href"], "x/st2")           # Точка
        self.assertEqual(self.fake.posts[0]["attributes"][0]["value"]["meta"]["href"], "x/e2")   # Без оплаты
        self.assertEqual(res["_state"], "Точка")

    async def test_create_shipment_without_payment_field(self):
        self.fake.pay_type = "string"        # loyihadagi draft_store faqat «справочник» maydonini taniydi
        await autoship.create_shipment("ord1")
        self.assertNotIn("attributes", self.fake.posts[0])

    async def test_create_shipment_refuses_if_state_changed(self):
        self.fake.order = make_order(state="Новый")
        with self.assertRaises(autoship.ShippingSkip):
            await autoship.create_shipment("ord1")
        self.assertEqual(self.fake.posts, [])


if __name__ == "__main__":
    unittest.main()
