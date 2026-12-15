"""Eski nakladnoylarni 6 oylik tovar bo'yicha ajratish (resplit.py)."""
import unittest
from datetime import date
from unittest.mock import patch

import moysklad_api as api
import resplit as rs

AG = {"id": "ag1", "name": "Межик сити (Мондо)", "meta": {"href": "https://x/entity/counterparty/ag1", "type": "counterparty"}}


def pos(name, qty, price=100000, pid=None):
    pid = pid or name
    return {"quantity": qty, "price": price, "discount": 0, "vat": 0, "vatEnabled": False,
            "assortment": {"name": name, "meta": {"href": f"https://x/entity/product/{pid}", "type": "product"}}}


def demand(did, name, moment, rows, paid=0, state="Точка"):
    return {"id": did, "name": name, "moment": moment, "payedSum": paid, "applicable": True,
            "organization": {"meta": {"href": "https://x/entity/organization/o1"}},
            "agent": {"meta": AG["meta"]}, "store": {"meta": {"href": "https://x/entity/store/s1"}},
            "customerOrder": {"meta": {"href": f"https://x/entity/customerorder/co-{did}"}},
            "state": {"name": state, "meta": {"href": "x/st-unpaid" if state == "Не оплачено" else "x/st2"}}, "vatEnabled": False, "vatIncluded": False,
            "attributes": [{"meta": {"href": "https://x/attr/pay"}, "name": "Тип оплаты", "value": {"meta": {"href": "https://x/v/cash"}, "name": "нал"}}],
            "_rows": rows}


class FakeAPI:
    def __init__(self, demands):
        self.d = {x["id"]: x for x in demands}
        self.calls, self.fail_post, self.fail_put_at, self.n = [], False, None, 100
        self.puts = 0

    async def request(self, method, path, *, params=None, json_body=None):
        self.calls.append((method, path, json_body))
        if method == "GET" and path.endswith("/entity/demand"):
            self.last_filter = params["filter"]
            return {"rows": [{k: v for k, v in x.items() if k != "_rows"} for x in self.d.values()]}
        if method == "GET" and path.endswith("/entity/demand/metadata"):
            return {"states": [{"name": "Не оплачено", "meta": {"href": "x/st-unpaid"}}, {"name": "Точка", "meta": {"href": "x/st2"}}]}
        if method == "GET" and path.endswith("/positions"):
            return {"rows": self.d[path.split("/")[-2]]["_rows"]}
        if method == "GET" and "/entity/demand/" in path:
            return {k: v for k, v in self.d[path.rsplit("/", 1)[-1]].items() if k != "_rows"}
        if method == "PUT":
            self.puts += 1
            if self.fail_put_at == self.puts:
                raise api.MoySkladError("put xato")
            tgt = self.d[path.rsplit("/", 1)[-1]]
            if "positions" in json_body:
                tgt["_rows"] = [{**p} for p in json_body["positions"]]
            if "state" in json_body:
                tgt["state"] = {"meta": json_body["state"]["meta"]}
            return {}
        if method == "POST":
            if self.fail_post:
                raise api.MoySkladError("post xato")
            self.n += 1
            self.d[f"n{self.n}"] = {"id": f"n{self.n}", "name": f"20{self.n}", "_rows": json_body["positions"], "payedSum": 0}
            self.created = json_body
            return {"id": f"n{self.n}", "name": f"20{self.n}"}
        raise AssertionError((method, path))


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = FakeAPI([
            demand("a", "19625", "2026-12-09 21:38:00.000", [pos("Фанта", 3), pos("Птичье молоко Банан 160 гр.", 5), pos("Пробиотик Йогурт", 2)]),
            demand("b", "19489", "2026-12-06 04:30:00.000", [pos("Фанта", 1)]),                       # 6 oylik yo'q
            demand("c", "18796", "2026-11-22 06:40:00.000", [pos("Торт Птичье молоко", 1)], state="Не оплачено"),   # faqat 6 oylik
            demand("d", "18561", "2026-11-18 07:59:00.000", [pos("Сок", 2), pos("Птичье молоко 380г", 1)], paid=50000),   # to'langan
        ])
        base = api._request
        api._request = self.api.request
        self.addCleanup(lambda: setattr(api, "_request", base))


class PlanTests(Base):
    async def test_plan_classifies_demands(self):
        plan = await rs.build_plan(AG, date(2026, 10, 1), date(2026, 12, 15))
        kinds = {p["name"]: p["kind"] for p in plan}
        self.assertEqual(kinds, {"19625": "split", "18796": "only_long", "18561": "paid"})        # 19489 (oddiy) ro'yxatda yo'q
        self.assertEqual(sum(1 for p in plan if p["kind"] == "split"), 1)

    async def test_period_filter_uses_tashkent_dates_as_moscow(self):
        await rs.build_plan(AG, date(2026, 10, 1), date(2026, 12, 15))
        f = self.api.last_filter
        self.assertIn("moment>=2026-09-30 22:00:00", f)                 # 01.10 00:00 Toshkent = 30.09 22:00 Moskva
        self.assertIn("moment<2026-12-15 22:00:00", f)                  # 15.12 oxirigacha (16.12 00:00 Toshkent)
        self.assertIn("agent=https://x/entity/counterparty/ag1", f)

    async def test_preview_text(self):
        plan = await rs.build_plan(AG, date(2026, 10, 1), date(2026, 12, 15))
        text = rs.format_plan(AG["name"], date(2026, 10, 1), date(2026, 12, 15), plan)
        self.assertIn("19625", text)
        self.assertIn("09.12.2026 23:38", text)                           # Toshkent vaqti (Moskva + 2)
        self.assertIn("Птичье молоко Банан 160 гр. ×5", text)
        self.assertIn("ajratiladi: <b>1</b>", text)


class RestateTests(Base):
    def setUp(self):
        super().setUp()
        self.api.d["e"] = demand("e", "15259", "2026-09-18 06:53:00.000", [pos("Пробиотик Йогурт (Клубника)", 200)])   # faqat 6 oylik, «Точка»

    async def test_plan_marks_only_long_with_other_state(self):
        plan = await rs.build_plan(AG, date(2026, 9, 1), date(2026, 12, 15))
        by = {p["name"]: p for p in plan}
        self.assertTrue(by["15259"]["restate"])
        self.assertFalse(by["18796"]["restate"])                         # allaqachon «Не оплачено»
        self.assertFalse(by["19625"]["restate"])
        text = rs.format_plan(AG["name"], date(2026, 9, 1), date(2026, 12, 15), plan)
        self.assertIn("o'tkaziladi: <b>1</b>", text)
        self.assertIn("so'm", text)

    async def test_restate_changes_only_state(self):
        rows_before = [dict(p) for p in self.api.d["e"]["_rows"]]
        res = await rs.apply([], ["e", "c", "d"])
        st = {r["name"]: r["status"] for r in res}
        self.assertEqual(st, {"15259": "done", "18796": "skipped", "18561": "skipped"})
        self.assertEqual(self.api.d["e"]["state"]["meta"]["href"], "x/st-unpaid")
        self.assertEqual(self.api.d["e"]["_rows"], rows_before)
        puts = [c for c in self.api.calls if c[0] == "PUT"]
        self.assertEqual(puts, [("PUT", "/entity/demand/e", {"state": {"meta": {"href": "x/st-unpaid"}}})])
        self.assertFalse(any(c[0] == "POST" for c in self.api.calls))


class ApplyTests(Base):
    async def test_split_moves_long_items_to_new_unpaid_demand_same_moment(self):
        res = await rs.apply(["a"])
        self.assertEqual(res[0]["status"], "done")
        orig = [p["assortment"]["meta"]["href"].rsplit("/", 1)[-1] for p in self.api.d["a"]["_rows"]]
        self.assertEqual(orig, ["Фанта"])                                         # asl nakladnoyda 6 oylik qolmadi
        new = self.api.created
        self.assertEqual(sorted(p["assortment"]["meta"]["href"].rsplit("/", 1)[-1] for p in new["positions"]),
                         ["Пробиотик Йогурт", "Птичье молоко Банан 160 гр."])
        self.assertEqual(new["state"]["meta"]["href"], "x/st-unpaid")
        self.assertEqual(new["moment"], "2026-12-09 21:38:00")                    # xuddi shu sana-vaqt
        self.assertEqual(new["customerOrder"]["meta"]["href"], "https://x/entity/customerorder/co-a")
        self.assertEqual(new["description"], "6 oylik tovar")
        self.assertTrue(new["applicable"])
        self.assertEqual(new["attributes"], [{"meta": {"href": "https://x/attr/pay"}, "value": {"meta": {"href": "https://x/v/cash"}}}])
        self.assertEqual(new["positions"][0]["quantity"], 5)
        self.assertEqual(new["positions"][0]["price"], 100000)

    async def test_skips_only_long_paid_and_plain(self):
        res = await rs.apply(["b", "c", "d"])
        self.assertEqual([r["status"] for r in res], ["skipped"] * 3)
        self.assertFalse(any(c[0] in ("PUT", "POST") for c in self.api.calls))

    async def test_second_run_is_noop(self):
        await rs.apply(["a"])
        before = len(self.api.calls)
        res = await rs.apply(["a"])
        self.assertEqual(res[0]["status"], "skipped")
        self.assertFalse(any(c[0] in ("PUT", "POST") for c in self.api.calls[before:]))

    async def test_new_demand_failure_restores_original_positions(self):
        self.api.fail_post = True
        res = await rs.apply(["a"])
        self.assertEqual(res[0]["status"], "error")
        self.assertIn("qaytarildi", res[0]["text"])
        self.assertEqual(len(self.api.d["a"]["_rows"]), 3)                       # hammasi joyida
        self.assertEqual(len([k for k in self.api.d if k.startswith("n")]), 0)

    async def test_restore_failure_is_reported_loudly(self):
        self.api.fail_post = True
        self.api.fail_put_at = 2
        res = await rs.apply(["a"])
        self.assertEqual(res[0]["status"], "error")
        self.assertIn("tiklab bo'lmadi", res[0]["text"])
        self.assertIn("Птичье молоко", res[0]["text"])

    async def test_first_put_failure_changes_nothing(self):
        self.api.fail_put_at = 1
        res = await rs.apply(["a"])
        self.assertEqual(res[0]["status"], "error")
        self.assertFalse(any(c[0] == "POST" for c in self.api.calls))
        self.assertEqual(len(self.api.d["a"]["_rows"]), 3)

    async def test_expected_eleven_to_twenty_two_scenario(self):
        ds = [demand(f"x{i}", f"N{i}", "2026-11-01 10:00:00.000", [pos("Фанта", 1), pos("Птичье молоко 160г", 2)]) for i in range(11)]
        self.api = FakeAPI(ds)
        api._request = self.api.request
        plan = await rs.build_plan(AG, date(2026, 10, 1), date(2026, 12, 15))
        res = await rs.apply([p["id"] for p in plan if p["kind"] == "split"])
        self.assertEqual(sum(r["status"] == "done" for r in res), 11)
        self.assertEqual(len(self.api.d), 22)


class ArgsTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(rs.parse_args("Межик сити 01.10.2026 15.12.2026"), ("Межик сити", date(2026, 10, 1), date(2026, 12, 15)))
        n, s, e = rs.parse_args("Межик сити 01.10.2026", today=date(2026, 12, 15))
        self.assertEqual((n, s, e), ("Межик сити", date(2026, 10, 1), date(2026, 12, 15)))
        n, s, e = rs.parse_args("Межик сити", today=date(2026, 12, 15))
        self.assertEqual((s, e), (date(2026, 6, 15), date(2026, 12, 15)))

    def test_errors(self):
        with self.assertRaises(rs.ResplitError):
            rs.parse_args("")
        with self.assertRaises(rs.ResplitError):
            rs.parse_args("X 15.12.2026 01.10.2026")


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_ambiguous_and_missing(self):
        async def two(q, limit=5): return [{"name": "Межик сити (Мондо)", "meta": {}}, {"name": "Межик сити 2", "meta": {}}]
        async def none(q, limit=5): return []
        with patch.object(api, "search_counterparty", new=two):
            with self.assertRaises(rs.ResplitError) as c:
                await rs.find_agent("Межик")
            self.assertIn("Межик сити 2", str(c.exception))
        with patch.object(api, "search_counterparty", new=none):
            with self.assertRaises(rs.ResplitError):
                await rs.find_agent("Yo'q")
        async def one(q, limit=5): return [{"name": "Межик сити (Мондо)", "meta": {}}]
        with patch.object(api, "search_counterparty", new=one):
            self.assertEqual((await rs.find_agent("межик сити"))["name"], "Межик сити (Мондо)")


if __name__ == "__main__":
    unittest.main()
