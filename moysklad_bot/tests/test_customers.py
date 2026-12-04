"""customers.py: kontragentlar bo'yicha buyurtma statistikasi (hafta / oy / yil)."""
import unittest
from datetime import datetime, timedelta

from tests.ms_fake import FakeMS, install, meta, BASE
import customers

NOW = datetime(2026, 11, 23, 12, 0, 0)


def order(i, agent, days_ago, total=1000000, hour=10):
    t = (NOW - timedelta(days=days_ago)).replace(hour=hour, minute=0, second=0)
    return {"id": f"o{i}", "name": str(1000 + i), "sum": total, "moment": t.strftime("%Y-%m-%d %H:%M:%S.000"),
            "agent": {"meta": meta("counterparty", agent)}, "meta": meta("customerorder", f"o{i}")}


CPS = [{"id": "c1", "name": "Feed Up", "meta": meta("counterparty", "c1")},
       {"id": "c2", "name": "Магазин Бахор", "meta": meta("counterparty", "c2")}]


class CustomersTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = FakeMS()
        self.fake.counterparties = CPS
        self.addCleanup(install(self.fake))
        customers.now_msk = lambda: NOW          # vaqt qotirilgan: natijalar doim bir xil

    def test_aggregate(self):
        rows = [order(1, "c1", 1), order(2, "c1", 8), order(3, "c1", 15, total=500000), order(4, "c2", 3),
                {"id": "x", "sum": 1, "moment": "2026-11-01 10:00:00.000", "meta": meta("customerorder", "x")}]  # kontragentsiz
        res = customers.aggregate(rows, {"c1": "Feed Up", "c2": "Бахор"})
        self.assertEqual([r["name"] for r in res], ["Feed Up", "Бахор"])        # ko'pi birinchi
        a = res[0]
        self.assertEqual((a["count"], a["sum"]), (3, 25000.0))
        self.assertEqual(a["avg_gap"], 7.0)                                      # 14 kun / 2 oraliq
        self.assertEqual(res[1]["avg_gap"], None)                                # bitta buyurtma
        self.assertEqual(a["last"], (NOW - timedelta(days=1)).replace(hour=10, minute=0).strftime("%Y-%m-%d %H:%M"))

    def test_customer_stats_windows(self):
        rows = [order(1, "c1", 1), order(2, "c1", 6), order(3, "c1", 20), order(4, "c1", 100),
                order(5, "c1", 360), order(6, "c1", 400)]
        s = customers.customer_stats(rows, NOW)
        self.assertEqual([s["periods"][k]["count"] for k in ("7", "30", "365")], [2, 3, 5])
        self.assertEqual(s["periods"]["7"]["sum"], 20000.0)
        self.assertEqual(len(s["weekly"]), 8)
        self.assertEqual(sum(w["count"] for w in s["weekly"]), 3)               # 56 kunda: 1, 6, 20 kun
        self.assertEqual(len(s["monthly"]), 12)
        self.assertEqual(s["monthly"][-1]["label"], "11.26")                     # eng oxirgisi — joriy oy
        self.assertEqual(s["days_since_last"], 1)
        self.assertEqual(len(s["recent"]), 6)
        self.assertEqual(s["recent"][0]["name"], "1001")                         # eng yangisi birinchi

    def test_customer_stats_empty(self):
        s = customers.customer_stats([], NOW)
        self.assertEqual((s["last"], s["avg_gap"], s["periods"]["365"]["count"]), (None, None, 0))

    async def test_fetch_orders_filter_and_paging(self):
        self.fake.stat_orders = [order(i, "c1", 1) for i in range(2500)]
        rows, truncated = await customers.fetch_orders(30, "c1")
        self.assertEqual((len(rows), truncated), (2500, False))
        flt = [c for c in self.fake.calls if c[1] == "/entity/customerorder" and c[2] and "offset" in c[2]][0][2]["filter"]
        self.assertIn("state!=st/cancel", flt)                                   # bekor qilinganlar hisobga olinmaydi
        self.assertIn(f"agent={BASE}/entity/counterparty/c1", flt)
        offsets = sorted(c[2]["offset"] for c in self.fake.calls if c[2] and "offset" in c[2] and c[1] == "/entity/customerorder")
        self.assertEqual(offsets, [0, 1000, 2000])

    async def test_fetch_orders_truncated(self):
        self.fake.stat_orders = [order(i, "c1", 1) for i in range(2500)]
        self.fake.stat_size = 2500
        old, customers.MAX_PAGES = customers.MAX_PAGES, 2
        try:
            rows, truncated = await customers.fetch_orders(365)
        finally:
            customers.MAX_PAGES = old
        self.assertEqual((len(rows), truncated), (2000, True))

    async def test_customers_list_search_and_cache(self):
        self.fake.stat_orders = [order(1, "c1", 1), order(2, "c1", 2), order(3, "c2", 3)]
        res = await customers.customers_list(30)
        self.assertEqual((res["clients"], res["orders"], res["sum"]), (2, 3, 30000.0))
        self.assertEqual(res["rows"][0]["name"], "Feed Up")
        n = len(self.fake.calls)
        found = await customers.customers_list(30, "feed")                       # keshdan, qayta so'ramaydi
        self.assertEqual([r["name"] for r in found["rows"]], ["Feed Up"])
        self.assertEqual(len(self.fake.calls), n)
        again = await customers.customers_list(30, refresh=True)
        self.assertGreater(len(self.fake.calls), n)
        self.assertEqual(again["clients"], 2)
        self.assertEqual((await customers.customers_list(99))["days"], 30)       # noto'g'ri davr -> 30

    async def test_customer_detail(self):
        self.fake.stat_orders = [order(1, "c1", 1), order(2, "c1", 40)]
        self.fake.agent_name = "Feed Up"
        d = await customers.customer_detail("c1")
        self.assertEqual((d["name"], d["periods"]["30"]["count"], d["periods"]["365"]["count"]), ("Feed Up", 1, 2))


if __name__ == "__main__":
    unittest.main()
