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


ORGS = [{"id": "o1", "name": "ООО «VERTUNO»", "meta": {"href": "https://x/entity/organization/o1"}},
        {"id": "oh", "name": 'ЧП "HASANOV GOODS"', "meta": {"href": "https://x/entity/organization/oh"}},
        {"id": "ou", "name": 'ООО "UNIGEL BIZNES"', "meta": {"href": "https://x/entity/organization/ou"}}]
H, U, V = (o["meta"]["href"] for o in (ORGS[1], ORGS[2], ORGS[0]))


class FakeAPI:
    def __init__(self, demands):
        self.d = {x["id"]: x for x in demands}
        self.calls, self.fail_post, self.fail_put_at, self.n = [], False, None, 100
        self.puts = 0
        self.posts = 0
        self.fail_post_at = None

    async def request(self, method, path, *, params=None, json_body=None):
        self.calls.append((method, path, json_body))
        if method == "GET" and path.endswith("/entity/demand"):
            self.last_filter = params["filter"]
            return {"rows": [{k: v for k, v in x.items() if k != "_rows"} for x in self.d.values()]}
        if method == "GET" and path.endswith("/entity/demand/metadata"):
            return {"states": [{"name": "Не оплачено", "meta": {"href": "x/st-unpaid"}}, {"name": "Точка", "meta": {"href": "x/st2"}}]}
        if method == "GET" and path == "/entity/organization":
            return {"rows": ORGS}
        if method == "GET" and path.endswith("/accounts"):
            oid = path.split("/")[-2]
            return {"rows": [{"isDefault": False, "meta": {"href": f"acc-{oid}-2"}}, {"isDefault": True, "meta": {"href": f"acc-{oid}"}}]}
        if method == "GET" and path.startswith("/entity/contract/"):
            return {"ownAgent": {"meta": {"href": V}}}
        if method == "DELETE":
            self.d.pop(path.rsplit("/", 1)[-1])
            return {}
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
            for k in ("organization", "organizationAccount", "contract"):
                if k in json_body:
                    tgt[k] = json_body[k]
            return {}
        if method == "POST":
            self.posts += 1
            if self.fail_post or self.fail_post_at == self.posts:
                raise api.MoySkladError("post xato")
            self.n += 1
            self.d[f"n{self.n}"] = {"id": f"n{self.n}", "name": f"20{self.n}", "_rows": json_body["positions"], "payedSum": 0,
                                    "organization": json_body["organization"]}
            self.created = json_body
            self.all_created = getattr(self, "all_created", []) + [json_body]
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

    async def test_plan_marks_only_long_changes(self):
        self.api.d["c"]["organization"] = {"meta": {"href": U}}                   # holat ham, tashkilot ham to'g'ri
        plan = await rs.build_plan(AG, date(2026, 9, 1), date(2026, 12, 15))
        by = {p["name"]: p for p in plan}
        self.assertTrue(by["15259"]["restate"])
        self.assertEqual(by["15259"]["changes"], ["holat → «Не оплачено»", 'tashkilot → ЧП "HASANOV GOODS"'])
        self.assertFalse(by["18796"]["restate"])
        self.assertFalse(by["19625"]["restate"])
        self.assertEqual(by["19625"]["new_orgs"], ['ЧП "HASANOV GOODS"', 'ООО "UNIGEL BIZNES"'])
        text = rs.format_plan(AG["name"], date(2026, 9, 1), date(2026, 12, 15), plan)
        self.assertIn("o'zgartiriladi: <b>1</b>", text)
        self.assertIn("yangi nakladnoy: 2 ta", text)
        self.assertIn("so'm", text)

    async def test_restate_changes_state_and_org_only(self):
        rows_before = [dict(p) for p in self.api.d["e"]["_rows"]]
        res = await rs.apply([], ["e", "d"])
        st = {r["name"]: r["status"] for r in res}
        self.assertEqual(st, {"15259": "done", "18561": "skipped"})
        self.assertEqual(self.api.d["e"]["state"]["meta"]["href"], "x/st-unpaid")
        self.assertEqual(self.api.d["e"]["organization"]["meta"]["href"], H)
        self.assertEqual(self.api.d["e"]["_rows"], rows_before)
        puts = [c for c in self.api.calls if c[0] == "PUT"]
        self.assertEqual(puts, [("PUT", "/entity/demand/e", {"state": {"meta": {"href": "x/st-unpaid"}},
                                                             "organization": {"meta": {"href": H}},
                                                             "organizationAccount": {"meta": {"href": "acc-oh"}}})])
        self.assertFalse(any(c[0] == "POST" for c in self.api.calls))

    async def test_fix_already_split_demand_org_only(self):
        self.api.d["c"]["organization"] = {"meta": {"href": V}}                   # bugun yaratilgan, VERTUNO nomidan
        res = await rs.apply([], ["c"])
        self.assertEqual(res[0]["status"], "done")
        self.assertIn("UNIGEL", res[0]["text"])
        put = [c for c in self.api.calls if c[0] == "PUT"][0][2]
        self.assertNotIn("state", put)                                          # holati allaqachon to'g'ri
        self.assertEqual(put["organization"]["meta"]["href"], U)

    async def test_contract_of_old_org_is_removed(self):
        self.api.d["e"]["contract"] = {"meta": {"href": "https://x/entity/contract/k1"}}
        res = await rs.apply([], ["e"])
        self.assertIn("shartnoma olib tashlandi", res[0]["text"])
        put = [c for c in self.api.calls if c[0] == "PUT"][0][2]
        self.assertIsNone(put["contract"])

    async def test_mixed_only_long_splits_by_org(self):
        self.api.d["m"] = demand("m", "19917", "2026-12-01 10:00:00.000",
                                 [pos("Пробиотик Йогурт", 3), pos("Птичье молоко 380г", 10), pos("Птичье молоко 160г", 4)],
                                 state="Не оплачено")
        plan = await rs.build_plan(AG, date(2026, 11, 1), date(2026, 12, 15))
        p = [x for x in plan if x["name"] == "19917"][0]
        self.assertEqual(p["new_orgs"], ['ЧП "HASANOV GOODS"'])                  # ko'p summali Unigel asl nakladnoyda qoladi
        res = await rs.apply([], ["m"])
        self.assertEqual(res[0]["status"], "done")
        self.assertEqual(len(self.api.d["m"]["_rows"]), 2)
        self.assertEqual(self.api.d["m"]["organization"]["meta"]["href"], U)
        new = self.api.created
        self.assertEqual(new["organization"]["meta"]["href"], H)
        self.assertEqual(new["organizationAccount"]["meta"]["href"], "acc-oh")
        self.assertEqual(new["moment"], "2026-12-01 10:00:00")
        self.assertEqual([x["quantity"] for x in new["positions"]], [3])

    async def test_missing_org_stops_before_any_change(self):
        with patch.object(rs.config, "LONG_SHELF_ORGS", [("пробиотик", "hasanov goods"), ("птичье молоко", "yo'q tashkilot")]):
            with self.assertRaises(rs.ResplitError):
                await rs.apply(["a"], ["e"])
        self.assertFalse(any(c[0] in ("PUT", "POST") for c in self.api.calls))

    async def test_empty_rule_keeps_org(self):
        with patch.object(rs.config, "LONG_SHELF_ORGS", []):
            res = await rs.apply(["a"], ["e"])
        self.assertEqual(self.api.created["organization"]["meta"]["href"], V)
        self.assertNotIn("organization", [c for c in self.api.calls if c[0] == "PUT"][-1][2])
        self.assertEqual([r["status"] for r in res], ["done", "done"])


class AccountAndPayTests(Base):
    def setUp(self):
        super().setUp()
        self.api.d["e"] = demand("e", "15259", "2026-09-18 06:53:00.000", [pos("Пробиотик Йогурт (Клубника)", 200)])
        orig = self.api.request

        async def req(method, path, *, params=None, json_body=None):
            if method == "GET" and path == "/entity/organization/oh/accounts":
                self.api.calls.append((method, path, None))
                return {"rows": []}                                   # HASANOV'da hisob raqami ro'yxati bo'sh
            if method == "GET" and path == "/entity/demand" and params and str(params.get("filter", "")).startswith("organization="):
                self.api.calls.append((method, path, None))
                return {"rows": self.borrow}
            return await orig(method, path, params=params, json_body=json_body)
        self.borrow = []
        api._request = req

    async def test_no_account_keeps_org_and_never_sends_null(self):
        res = await rs.apply([], ["e"])
        self.assertEqual(res[0]["status"], "error")
        self.assertIn("hisob raqami topilmadi", res[0]["text"])
        self.assertIn("holat", res[0]["text"])                          # holat baribir o'zgardi
        put = [c for c in self.api.calls if c[0] == "PUT"][0][2]
        self.assertNotIn("organization", put)
        self.assertNotIn("organizationAccount", put)
        self.assertEqual(self.api.d["e"]["state"]["meta"]["href"], "x/st-unpaid")

    async def test_no_account_preview_warns(self):
        plan = await rs.build_plan(AG, date(2026, 9, 1), date(2026, 12, 15))
        ch = {p["name"]: p for p in plan}["15259"]["changes"]
        self.assertTrue(any("hisob raqami topilmadi" in c for c in ch))

    async def test_account_borrowed_from_other_demand(self):
        self.borrow = [{"organizationAccount": {"meta": {"href": "acc-borrowed"}}}]
        res = await rs.apply([], ["e"])
        self.assertEqual(res[0]["status"], "done")
        put = [c for c in self.api.calls if c[0] == "PUT"][0][2]
        self.assertEqual(put["organizationAccount"], {"meta": {"href": "acc-borrowed"}})


class PayAttrTests(Base):
    async def test_missing_payment_type_added_on_restate(self):
        self.api.d["e"] = demand("e", "15259", "2026-09-18 06:53:00.000", [pos("Пробиотик Йогурт", 2)])
        self.api.d["e"]["attributes"] = []
        pay = {"meta": {"href": "https://x/attr/pay"}, "value": {"meta": {"href": "https://x/v/none"}}}

        async def fake_pay():
            return pay
        import autoship
        old = autoship.get_payment_attribute
        autoship.get_payment_attribute = fake_pay
        self.addCleanup(lambda: setattr(autoship, "get_payment_attribute", old))
        res = await rs.apply([], ["e"])
        self.assertEqual(res[0]["status"], "done")
        put = [c for c in self.api.calls if c[0] == "PUT"][0][2]
        self.assertEqual(put["attributes"], [pay])
        self.assertIn("bo'sh edi", res[0]["text"])

    async def test_present_payment_type_not_touched(self):
        self.api.d["e"] = demand("e", "15259", "2026-09-18 06:53:00.000", [pos("Пробиотик Йогурт", 2)])
        pay = {"meta": {"href": "https://x/attr/pay"}, "value": {"meta": {"href": "https://x/v/none"}}}

        async def fake_pay():
            return pay
        import autoship
        old = autoship.get_payment_attribute
        autoship.get_payment_attribute = fake_pay
        self.addCleanup(lambda: setattr(autoship, "get_payment_attribute", old))
        await rs.apply([], ["e"])
        put = [c for c in self.api.calls if c[0] == "PUT"][0][2]
        self.assertNotIn("attributes", put)


class PagingTests(Base):
    async def test_positions_paged_by_100(self):
        self.api.d["a"]["_rows"] = [pos(f"Т{i}", 1) for i in range(150)]
        seen = []
        orig = self.api.request

        async def req(method, path, *, params=None, json_body=None):
            if method == "GET" and path.endswith("/positions"):
                seen.append(params)
                rows = self.api.d[path.split("/")[-2]]["_rows"]
                return {"rows": rows[params["offset"]:params["offset"] + params["limit"]]}
            return await orig(method, path, params=params, json_body=json_body)
        api._request = req
        rows = await rs.positions_of("a")
        self.assertEqual(len(rows), 150)
        self.assertEqual([p["limit"] for p in seen], [100, 100])


class ExemptTests(Base):
    async def test_exempt_point_refused(self):
        with self.assertRaises(rs.ResplitError) as cm:
            await rs.build_plan({**AG, "name": "Чиланзар (Cono) Хокимият"}, date(2026, 9, 1), date(2026, 12, 15))
        self.assertIn("istisno", str(cm.exception))
        self.assertFalse(any(c[0] in ("PUT", "POST") for c in self.api.calls))


class ApplyTests(Base):
    async def test_split_moves_long_items_to_new_demands_by_org(self):
        res = await rs.apply(["a"])
        self.assertEqual(res[0]["status"], "done")
        self.assertEqual(res[0]["text"], "→ yangi № 20101, № 20102")
        orig = [p["assortment"]["meta"]["href"].rsplit("/", 1)[-1] for p in self.api.d["a"]["_rows"]]
        self.assertEqual(orig, ["Фанта"])                                         # asl nakladnoyda 6 oylik qolmadi
        self.assertNotIn("organization", [c for c in self.api.calls if c[0] == "PUT"][0][2])   # asl nakladnoy tashkiloti o'zgarmaydi
        yog, ptich = self.api.all_created
        self.assertEqual([p["assortment"]["meta"]["href"].rsplit("/", 1)[-1] for p in yog["positions"]], ["Пробиотик Йогурт"])
        self.assertEqual(yog["organization"]["meta"]["href"], H)
        self.assertEqual(yog["organizationAccount"]["meta"]["href"], "acc-oh")         # asosiy hisob raqami
        self.assertEqual([p["assortment"]["meta"]["href"].rsplit("/", 1)[-1] for p in ptich["positions"]], ["Птичье молоко Банан 160 гр."])
        self.assertEqual(ptich["organization"]["meta"]["href"], U)
        for new in (yog, ptich):
            self.assertEqual(new["state"]["meta"]["href"], "x/st-unpaid")
            self.assertEqual(new["moment"], "2026-12-09 21:38:00")                # xuddi shu sana-vaqt
            self.assertEqual(new["customerOrder"]["meta"]["href"], "https://x/entity/customerorder/co-a")
            self.assertNotIn("description", new)
            self.assertTrue(new["applicable"])
            self.assertEqual(new["attributes"], [{"meta": {"href": "https://x/attr/pay"}, "value": {"meta": {"href": "https://x/v/cash"}}}])
        self.assertEqual(ptich["positions"][0]["quantity"], 5)
        self.assertEqual(ptich["positions"][0]["price"], 100000)

    async def test_second_new_demand_failure_deletes_first_and_restores(self):
        self.api.fail_post_at = 2
        res = await rs.apply(["a"])
        self.assertEqual(res[0]["status"], "error")
        self.assertIn("qaytarildi", res[0]["text"])
        self.assertEqual(len(self.api.d["a"]["_rows"]), 3)
        self.assertEqual([k for k in self.api.d if k.startswith("n")], [])          # birinchisi o'chirildi
        self.assertTrue(any(c[0] == "DELETE" for c in self.api.calls))

    async def test_skips_only_long_paid_and_plain(self):
        res = await rs.apply(["b", "c", "d"])
        self.assertEqual([r["status"] for r in res], ["skipped"] * 3)            # split ro'yxatida — tegilmaydi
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
        self.assertTrue(all(c[2]["organization"]["meta"]["href"] == U for c in self.api.calls if c[0] == "POST"))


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
