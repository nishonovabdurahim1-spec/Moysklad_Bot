"""6 oylik mahsulotlar («Птичье молоко», «Пробиотик»): «свои» tochka zakazida alohida nakladnoy, «Не оплачено» holati, otgruzka kuni."""
import unittest
from unittest.mock import AsyncMock, patch

import autoship
import config
import moysklad_api as api
from tests.ms_fake import FakeMS, install, make_order, meta, ROW


def row(name, pid, qty=2):
    return {**ROW, "quantity": qty, "assortment": {"name": name, "meta": meta("product", pid)}}


FANTA = row("Фанта 1.5 л", "pf", 3)
MILK = row("Птичье молоко Банан 160 гр.", "pm", 5)
PROB = row("Пробиотик Йогурт (Манго)", "pp", 2)
CAKE = row("Торт Птичье молоко", "pt", 1)


class LongShelfTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = FakeMS()
        self.fake.order = make_order()
        self.addCleanup(install(self.fake))
        self.deleted, self.fail_second = [], False
        base = api._request                                   # install() qo'ygan FakeMS
        self.n = 0

        async def req(method, path, *, params=None, json_body=None):
            if method == "GET" and path.endswith("/entity/demand/metadata"):
                return {"states": [{"name": "Точка", "meta": {"href": "x/st2"}}, {"name": "Не оплачено", "meta": {"href": "x/st-unpaid"}}]}
            if method == "POST" and path.endswith("/entity/demand"):
                self.n += 1
                if self.fail_second and self.n == 2:
                    self.fake.posts.append(json_body)
                    raise api.MoySkladError("MoySklad band")
                self.fake.posts.append(json_body)
                return {"id": f"d{self.n}", "name": f"188{self.n}"}
            if method == "DELETE" and "/entity/demand/" in path:
                self.deleted.append(path.rsplit("/", 1)[-1])
                return {}
            return await base(method, path, params=params, json_body=json_body)
        api._request = req
        self.addCleanup(lambda: setattr(api, "_request", base))
        self.svoi = patch.object(autoship, "is_auto_agent_any", new=_true)
        self.svoi.start()
        self.addCleanup(self.svoi.stop)

    async def ship(self, rows, **kw):
        self.fake.rows = rows
        return await autoship.create_shipment("ord1", **kw)

    def state_of(self, body):
        return body["state"]["meta"]["href"]

    async def test_mixed_order_is_split_by_organization(self):
        demand = await self.ship([FANTA, MILK, PROB])
        main, yog, ptich = self.fake.posts
        self.assertEqual([p["assortment"]["meta"]["href"].rsplit("/", 1)[-1] for p in main["positions"]], ["pf"])
        self.assertEqual([p["assortment"]["meta"]["href"].rsplit("/", 1)[-1] for p in yog["positions"]], ["pp"])
        self.assertEqual([p["assortment"]["meta"]["href"].rsplit("/", 1)[-1] for p in ptich["positions"]], ["pm"])
        self.assertEqual(yog["organization"]["meta"]["href"].rsplit("/", 1)[-1], "o1")        # yogurt — HASANOV GOODS
        self.assertEqual(ptich["organization"]["meta"]["href"].rsplit("/", 1)[-1], "o2")      # птичье молоко — UNIGEL BIZNES
        self.assertEqual(self.state_of(main), "x/st2")                               # oddiy: «Точка»
        for long in (yog, ptich):
            self.assertEqual(self.state_of(long), "x/st-unpaid")                     # 6 oylik: «Не оплачено»
            self.assertNotIn("description", long)
            self.assertEqual(long["customerOrder"], main["customerOrder"])           # hammasi shu zakazga bog'langan
        self.assertEqual(demand["name"], "1881")
        self.assertEqual(demand["_long"]["name"], "1882")
        self.assertTrue(any("1882" in n and "1883" in n and "UNIGEL" in n and "alohida" in n for n in demand["_notes"]))

    async def test_long_document_gets_new_org_account_when_org_changes(self):
        await self.ship([FANTA, PROB, MILK])                                         # zakaz tashkiloti — UNIGEL BIZNES (o2)
        main, yog, ptich = self.fake.posts
        self.assertEqual(main["organization"]["meta"]["href"].rsplit("/", 1)[-1], "o2")
        self.assertEqual(yog["organizationAccount"]["meta"]["href"], "acc-o1")        # tashkilot almashdi — uning hisob raqami
        self.assertNotIn("organizationAccount", ptich)                               # o'sha tashkilot — avvalgidek
        self.assertNotIn("organizationAccount", main)

    async def test_missing_org_keeps_order_org_with_warning(self):
        with patch.object(config, "LONG_SHELF_ORGS", [("пробиотик", "yo'q firma")]):
            demand = await self.ship([FANTA, MILK, PROB])
        main, long = self.fake.posts
        self.assertEqual(long["organization"], main["organization"])
        self.assertTrue(any("aniqlanmadi" in n for n in demand["_notes"]))

    async def test_rejected_new_org_falls_back_to_order_org(self):
        orig = api._request

        async def req(method, path, *, params=None, json_body=None):
            if method == "POST" and json_body["organization"]["meta"]["href"].endswith("/o1"):
                raise api.MoySkladError("tashkilot mos emas")
            return await orig(method, path, params=params, json_body=json_body)
        api._request = req
        self.addCleanup(lambda: setattr(api, "_request", orig))
        demand = await self.ship([FANTA, PROB])
        main, long = self.fake.posts
        self.assertEqual(long["organization"], main["organization"])
        self.assertTrue(any("yaratilmadi" in n and "zakaz tashkiloti" in n for n in demand["_notes"]))

    async def test_concurrency_error_retries_same_org(self):
        orig = api._request
        state = {"n": 0}

        async def req(method, path, *, params=None, json_body=None):
            if method == "POST" and json_body["organization"]["meta"]["href"].endswith("/o1") and state["n"] == 0:
                state["n"] += 1
                raise api.MoySkladError("412: объект уже изменен в параллельном запросе (1065)")
            return await orig(method, path, params=params, json_body=json_body)
        api._request = req
        self.addCleanup(lambda: setattr(api, "_request", orig))
        with patch.object(autoship.asyncio, "sleep", new=AsyncMock()):
            demand = await self.ship([FANTA, PROB])
        main, long = self.fake.posts
        self.assertTrue(long["organization"]["meta"]["href"].endswith("/o1"))      # yogurt tashkiloti saqlandi
        self.assertFalse(any("yaratilmadi" in n for n in demand["_notes"]))

    async def test_fallback_note_names_org_actually_used(self):
        orig = api._request

        async def req(method, path, *, params=None, json_body=None):
            if method == "POST" and json_body["organization"]["meta"]["href"].endswith("/o1"):
                raise api.MoySkladError("tashkilot mos emas")
            return await orig(method, path, params=params, json_body=json_body)
        api._request = req
        self.addCleanup(lambda: setattr(api, "_request", orig))
        demand = await self.ship([FANTA, PROB])
        box = [n for n in demand["_notes"] if n.startswith("📦")][0]
        self.assertNotIn("HASANOV", box.upper())

    async def test_exempt_point_gets_no_split(self):
        self.fake.order = make_order(agent="Аэропорт Прилет (cono)")             # ё/е va katta-kichik harf farqi muhim emas
        demand = await self.ship([FANTA, MILK, PROB])
        self.assertEqual(len(self.fake.posts), 1)
        self.assertEqual(len(self.fake.posts[0]["positions"]), 3)
        self.assertNotIn("_long", demand)

    async def test_exempt_by_id(self):
        with patch.object(config, "LONG_SHELF_EXEMPT", ["c1"]):
            await self.ship([FANTA, MILK])
        self.assertEqual(len(self.fake.posts), 1)

    def test_exempt_defaults_cover_five_points(self):
        for n in ("Аэропорт (Cono)", "Аэропорт Duty Free", "Аэропорт Прилёт (Cono)", "Чиланзар (Cono) Integro", "Чиланзар (Cono) Хокимият"):
            self.assertTrue(autoship.is_long_shelf_exempt({"name": n}), n)
        self.assertFalse(autoship.is_long_shelf_exempt({"name": "Чиланзар (Мондо)"}))

    async def test_long_document_is_dated_by_shipping_day_not_order_day(self):
        self.fake.order = make_order(moment="2026-12-01 10:00:00")
        with patch.object(autoship, "_now_msk_str", return_value="2026-12-15 08:30:00"):
            await self.ship([FANTA, MILK])
        main, long = self.fake.posts
        self.assertTrue(main["moment"].startswith("2026-12-01"))                     # oddiy — zakaz kuni (eski qoida)
        self.assertTrue(long["moment"].startswith("2026-12-15"))                     # 6 oylik — otgruzka kuni

    async def test_only_long_goods_make_one_unpaid_document(self):
        demand = await self.ship([MILK, CAKE])                                       # ikkalasi ham Unigel — bitta nakladnoy
        self.assertEqual(len(self.fake.posts), 1)
        self.assertEqual(self.state_of(self.fake.posts[0]), "x/st-unpaid")
        self.assertNotIn("_long", demand)
        self.assertTrue(any("Faqat Птичье молоко" in n for n in demand["_notes"]))

    async def test_order_without_long_goods_is_unchanged(self):
        await self.ship([FANTA])
        self.assertEqual(len(self.fake.posts), 1)
        self.assertEqual(self.state_of(self.fake.posts[0]), "x/st2")
        self.assertNotIn("description", self.fake.posts[0])

    async def test_not_applied_to_non_svoi_or_when_disabled_or_exact(self):
        for how in ("non_svoi", "disabled", "exact"):
            self.fake.posts.clear()
            self.n = 0
            kw = {}
            with patch.object(autoship, "is_auto_agent_any", new=_false if how == "non_svoi" else _true), \
                    patch.object(config, "LONG_SHELF_SPLIT", how != "disabled"):
                if how == "exact":
                    kw["exact"] = True
                await self.ship([FANTA, MILK], **kw)
            self.assertEqual(len(self.fake.posts), 1, how)
            self.assertEqual(len(self.fake.posts[0]["positions"]), 2, how)

    async def test_keywords_are_configurable_and_yo_insensitive(self):
        self.assertTrue(autoship.is_long_shelf("ПТИЧЬЕ МОЛОКО 1кг"))
        self.assertTrue(autoship.is_long_shelf("пробиотик кокос"))
        self.assertFalse(autoship.is_long_shelf("Молоко 1л") or autoship.is_long_shelf(None) or autoship.is_long_shelf(""))
        with patch.object(config, "LONG_SHELF_KEYWORDS", ["елка"]):
            self.assertTrue(autoship.is_long_shelf("Ёлка-палка"))

    async def test_second_document_failure_rolls_back_the_first(self):
        self.fail_second = True
        with self.assertRaises(autoship.ShippingError) as cm:
            await self.ship([FANTA, MILK])
        self.assertEqual(self.deleted, ["d1"])                                       # birinchi hujjat o'chirildi — qayta urinish toza
        self.assertIn("Hech narsa yaratilmadi", str(cm.exception))

    async def test_rollback_failure_is_reported_honestly(self):
        self.fail_second = True
        orig = api._request

        async def no_delete(method, path, **kw):
            if method == "DELETE":
                raise api.MoySkladError("ruxsat yo'q")
            return await orig(method, path, **kw)
        api._request = no_delete
        self.addCleanup(lambda: setattr(api, "_request", orig))
        with self.assertRaises(autoship.ShippingError) as cm:
            await self.ship([FANTA, MILK])
        self.assertIn("1881", str(cm.exception))                                     # qaysi nakladnoy qolib ketgani aytiladi
        self.assertIn("qo'lda", str(cm.exception))

    async def test_item_added_from_comment_is_classified_by_name(self):
        self.fake.order = make_order(description="+2 pepsi")
        self.fake.rows = [FANTA]
        added = {"assortment": {"meta": meta("product", "pm")}, "quantity": 4, "price": 100}

        async def fake_comment(ctx):
            ctx["positions"] = list(ctx["positions"]) + [added]
            return []
        orig = api._request

        async def req(method, path, **kw):
            if method == "GET" and path.endswith("/entity/product/pm"):
                return {"name": "Птичье молоко Клубничный 380г"}
            return await orig(method, path, **kw)
        api._request = req
        self.addCleanup(lambda: setattr(api, "_request", orig))
        with patch.object(autoship, "apply_comment_items", fake_comment):
            await autoship.create_shipment("ord1")
        main, long = self.fake.posts
        self.assertEqual(len(main["positions"]), 1)
        self.assertEqual(long["positions"][0]["quantity"], 4)                        # izohdan qo'shilgan 6 oylik ham ajratildi


async def _true(*a, **k):
    return True


async def _false(*a, **k):
    return False


if __name__ == "__main__":
    unittest.main()
