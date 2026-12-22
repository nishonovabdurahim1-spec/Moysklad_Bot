"""Makro Excel zakazlari: o'qish (bir faylda bir nechta filial), filial -> kontragent, artikul -> mahsulot (tasdiqlash bilan),
VERTUNO tashkiloti, otgruzka, dublikat va qayta urinish."""
import os
import unittest

from tests.ms_fake import BASE, FakeMS, install, meta

import chain_orders
import database
import makro_orders

DATA = os.path.join(os.path.dirname(__file__), "data")
HEAD = ["ДатаСоздан", "З-д", "Маркет-КодНазвание Статус", "ДокумЗакуп", "Номер поставки", "Артикул", "Наименование",
        "Цена нетто", "Кол-во в поставке", "БЕИ", "Д/поставки до", "Поставщик", "Номер счета поставщика", "Договор"]
# Soxta raqamlar (Makro SAP eksporti shakli): zakaz №, narx va shartnoma haqiqiy emas
ROWS_A = [  # sanalar Excel sanasi sifatida, uchta filial
    ("T007", "M007-ТАШ..ТЦ ЧИЛАНЗАР ", "1111100001", "1000121909", "MOROJ.SHERBET MANGO 400GR", 10),
    ("T007", "M007-ТАШ..ТЦ ЧИЛАНЗАР ", "1111100001", "1000121916", "MOROJ.ICE CREAM KLUBNICHNIY 120ML", 12),
    ("T007", "M007-ТАШ..ТЦ ЧИЛАНЗАР ", "1111100001", "1000121933", "MOROJ.CONO SORBET MARAKUYA CALIPPO 80GR", 30),
    ("T007", "M007-ТАШ..ТЦ ЧИЛАНЗАР ", "1111100001", "1000121937", "MOROJ.CONO BON FERERO ROSHE 200GR", 12),
    ("T039", "M061-ТАШ..ТАШСЕЛЬMАШ ", "1111100002", "1000121937", "MOROJ.CONO BON FERERO ROSHE 200GR", 12),
    ("T106", "M148-ТАШ.ОБЛ..ОЛМАЛЫК", "1111100003", "1000121907", "MOROJ.ESKIMO MANGO 50GR", 60),
    ("T106", "M148-ТАШ.ОБЛ..ОЛМАЛЫК", "1111100003", "1000121909", "MOROJ.SHERBET MANGO 400GR", 10),
    ("T106", "M148-ТАШ.ОБЛ..ОЛМАЛЫК", "1111100003", "1000121914", "MOROJ.ICE CREAM YAGODA 120ML", 12),
    ("T106", "M148-ТАШ.ОБЛ..ОЛМАЛЫК", "1111100003", "1000121929", "MOROJ.BON BON KARTON KLUBNIKA 80GR", 15),
    ("T106", "M148-ТАШ.ОБЛ..ОЛМАЛЫК", "1111100003", "1000121937", "MOROJ.CONO BON FERERO ROSHE 200GR", 12),
]
ROWS_B = [  # sanalar matn sifatida
    ("T006", "M006-ТАШ..ГЛИНКА ", "1111100011", "1000121914", "MOROJ.ICE CREAM YAGODA 120ML", 12),
    ("T007", "M007-ТАШ..ТЦ ЧИЛАНЗАР ", "1111100012", "1000121916", "MOROJ.ICE CREAM KLUBNICHNIY 120ML", 12),
    ("T039", "M061-ТАШ..ТАШСЕЛЬMАШ ", "1111100013", "1000121908", "MOROJ.SHERBET KAKOS 38GR", 10),
]


def _xlsx(rows, as_dates: bool) -> bytes:
    import io
    from datetime import datetime

    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Заказы"
    ws.append(HEAD)
    d1, d2 = ("2026-12-19", "2026-12-25") if as_dates else ("2026-12-12", "2026-12-18")
    for k, (plant, market, po, art, name, qty) in enumerate(rows):
        c, d = (datetime.strptime(d1, "%Y-%m-%d"), datetime.strptime(d2, "%Y-%m-%d")) if as_dates else (d1, d2)
        ws.append([c, plant, market, int(po), 900000 + k, int(art), name, 1000.5, float(qty), "ШТ", d, 10000001,
                   "OOO VERTUNO", 2000000001])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def sample(name="makro_sample.xlsx") -> bytes:
    if name == "makro_sample.xlsx":
        return _xlsx(ROWS_A, True)
    if name == "makro_sample_text.xlsx":
        return _xlsx(ROWS_B, False)
    with open(os.path.join(DATA, name), "rb") as f:
        return f.read()


AGENTS = ["Макро - Глинка", "Макро - Водий", "Макро - Ислом цивилизацияси", "Макро - Оксорой урбан", "Макро - Юнус Обод",
          "Макро - Ташсельмаш", "Макро - Экопарк", "Макро - Олмалик", "Макро - Чиланзар", "Макро - Бочка"]
PRODUCTS = {"1000121909": "Щербет Манго 400гр", "1000121916": "Ice cream Клубничный 120мл",
            "1000121933": "Сорбет Маракуйя Калиппо 80 гр", "1000121937": "Ферреро Роше 200гр",
            "1000121907": "Эскимо Манго 50гр", "1000121914": "Ice cream Ягода 120мл",
            "1000121929": "Бон Бон картон Клубника 80гр"}


def product(pid, name, price=10000):
    return {"id": pid, "name": name, "code": pid, "article": "", "meta": meta("product", pid), "archived": False,
            "salePrices": [{"value": int(price * 100), "priceType": {"name": "Макро"}}]}


class MakroFake(FakeMS):
    def __init__(self):
        super().__init__()
        self.agents = [{"id": f"a{i}", "name": n, "meta": meta("counterparty", f"a{i}"), "priceType": {"name": "Макро"}}
                       for i, n in enumerate(AGENTS)]
        self.agents.append({"id": "x1", "name": "Макросервис", "meta": meta("counterparty", "x1")})
        self.products = {f"p{art}": product(f"p{art}", name) for art, name in PRODUCTS.items()}
        self.products["pz"] = product("pz", "Ягодное (Шарик)")
        self.created_cp = []

    async def __call__(self, method, path, *, params=None, json_body=None):
        p = path.replace(BASE, "")
        if method == "GET" and p == "/entity/organization":
            return {"rows": [{"name": 'ООО "UNIGEL BIZNES"', "meta": meta("organization", "o2")},
                             {"name": 'OOO "VERTUNO"', "meta": meta("organization", "o9")}]}
        if method == "GET" and p == "/entity/counterparty":
            s = (params or {}).get("search", "").lower()
            return {"rows": [a for a in self.agents if s in a["name"].lower()]}
        if method == "POST" and p == "/entity/counterparty":
            self.created_cp.append(json_body)
            return {"id": "new", "name": json_body["name"], "meta": meta("counterparty", "new")}
        if method == "GET" and p.startswith("/entity/counterparty/"):
            cid = p.rsplit("/", 1)[-1]
            return next(a for a in self.agents if a["id"] == cid)
        if method == "GET" and p == "/entity/product":
            prm = params or {}
            if "search" in prm:
                s = prm["search"]
                return {"rows": [r for r in self.products.values() if s in (r["article"], r["code"]) or s.lower() in r["name"].lower()]}
            off = prm.get("offset", 0)
            rows = list(self.products.values())
            return {"rows": rows[off: off + prm.get("limit", 200)]}
        if method == "GET" and p.startswith("/entity/product/"):
            pid = p.rsplit("/", 1)[-1]
            if pid in self.products:
                return self.products[pid]
            from moysklad_api import MoySkladNotFound
            raise MoySkladNotFound("yo'q")
        return await super().__call__(method, path, params=params, json_body=json_body)


class ParseTests(unittest.TestCase):
    def test_one_order_per_po_number(self):
        orders = chain_orders.parse_any(sample())
        self.assertEqual([o.order_no for o in orders], ["1111100001", "1111100002", "1111100003"])
        self.assertEqual([o.store for o in orders], ["M007 ТЦ ЧИЛАНЗАР", "M061 ТАШСЕЛЬМАШ", "M148 ОЛМАЛЫК"])
        o = orders[2]
        self.assertEqual((o.company, o.order_date, o.delivery_date), ("Макро", "2026-12-19", "2026-12-25"))
        self.assertIn("VERTUNO", o.supplier)
        self.assertEqual([(i.sku, i.qty) for i in o.items][:2], [("1000121907", 60), ("1000121909", 10)])

    def test_text_dates_and_other_file(self):
        orders = chain_orders.parse_any(sample("makro_sample_text.xlsx"))
        self.assertEqual([o.store for o in orders], ["M006 ГЛИНКА", "M007 ТЦ ЧИЛАНЗАР", "M061 ТАШСЕЛЬМАШ"])
        self.assertEqual(orders[0].delivery_date, "2026-12-18")

    def test_old_chain_template_still_single_order(self):
        orders = chain_orders.parse_any(sample("chain_order_sample.xlsx"))
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0].company, "Теген")

    def test_store_code_and_title(self):
        self.assertEqual(makro_orders.store_code("M006-ТАШ..ГЛИНКА "), "M006")
        self.assertEqual(makro_orders.store_code("М61-ТАШ"), "M061")                 # kirillcha М
        self.assertEqual(makro_orders.store_title("M148-ТАШ.ОБЛ..ОЛМАЛЫК"), "ОЛМАЛЫК")

    def test_similarity(self):
        s = makro_orders.similarity
        self.assertGreater(s("MOROJ.ICE CREAM YAGODA 120ML", "Ice cream Ягода 120мл"), 0.9)
        self.assertLess(s("MOROJ.ICE CREAM YAGODA 120ML", "Ice cream Клубничный 120мл"), 0.5)
        self.assertEqual(s("MOROJ.SHERBET MANGO 400GR", "Эскимо Манго 50гр"), 0.0)       # hajmi boshqa
        self.assertGreater(s("MOROJ.CONO BON FERERO ROSHE 200GR", "Ферреро Роше 200гр"), 0.75)


class FlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = MakroFake()
        self.addCleanup(install(self.fake))
        seed, makro_orders.SEED_ARTICLES = makro_orders.SEED_ARTICLES, {}        # ma'lum artikullar ro'yxatisiz (alohida test bor)
        self.addCleanup(setattr, makro_orders, "SEED_ARTICLES", seed)
        chain_orders.clear_cache()
        makro_orders.clear_cache()
        with database._conn() as c:
            for t in ("chain_orders", "chain_store", "chain_products", "announced_orders"):
                c.execute(f"DELETE FROM {t}")
        self.orders = chain_orders.parse_any(sample())

    def _confirm_all(self):
        for art, name in PRODUCTS.items():
            makro_orders.set_product(art, f"p{art}", name)

    def _ambiguous(self):
        """Har mahsulotdan ikkita bir xil nomli — bot o'zi tanlay olmaydi, siz tasdiqlaysiz."""
        for pid, row in list(self.fake.products.items()):
            self.fake.products[pid + "b"] = product(pid + "b", row["name"])

    async def test_products_need_confirmation_first(self):
        self._ambiguous()
        r = await chain_orders.import_order(self.orders[0])
        self.assertEqual((r.status, r.makro, r.counterparty), (chain_orders.NEED_PRODUCTS, True, "Макро - Чиланзар"))
        self.assertEqual(len(r.missing_products), 4)
        self.assertFalse([b for b in self.fake.posts if b.get("positions")])
        self.assertEqual(self.fake.created_cp, [])
        self.assertIn("solishtirish", chain_orders.format_result(r))
        self.assertEqual(database.chain_store_get("makro:M007")["agent_name"], "Макро - Чиланзар")   # filial eslab qolindi

    async def test_suggestions_and_unmapped_list(self):
        self._ambiguous()
        await chain_orders.import_order(self.orders[2])
        items = makro_orders.unmapped_items()
        self.assertEqual(len(items), 5)
        yag = next(i for i in items if i.sku == "1000121914")
        cands = await makro_orders.candidates(yag)
        self.assertEqual(cands[0]["name"], "Ice cream Ягода 120мл")
        self.assertIsNone(makro_orders.best(cands))                         # ikkita bir xil — o'zi tanlamaydi

    async def test_confident_products_link_themselves_and_ship(self):
        r = await chain_orders.import_order(self.orders[0])
        self.assertEqual(r.status, chain_orders.SHIPPED)
        auto = [n for n in r.notes if n.startswith("🤖")]
        self.assertEqual(len(auto), 4)
        self.assertIn("🤖 bot o", chain_orders.format_result(r))
        self.assertIsNotNone(makro_orders.auto_score("1000121916"))
        self.assertEqual(makro_orders.take_auto_notes(), [])

    async def test_new_article_is_remembered_and_linked_when_product_appears(self):
        o = self.orders[0]
        o.items[0].sku, o.items[0].name = "1000199999", "MOROJ.YANGI TAOM ZZZ 90GR"
        r = await chain_orders.import_order(o)
        self.assertEqual(r.status, chain_orders.NEED_PRODUCTS)
        self.assertEqual(makro_orders.known_articles()["1000199999"], "MOROJ.YANGI TAOM ZZZ 90GR")
        self.assertEqual([i.sku for i in makro_orders.unmapped_items()], ["1000199999"])
        self.fake.products["pnew"] = product("pnew", "Янги таом ZZZ 90гр")       # MoySklad'ga yangi mahsulot qo'shildi
        self.assertEqual(await makro_orders.auto_link_pending(), ["1000199999"])
        r = await chain_orders.retry(o.order_no)
        self.assertEqual(r.status, chain_orders.SHIPPED)

    async def test_full_flow_after_confirmation(self):
        self._confirm_all()
        r = await chain_orders.import_order(self.orders[2])
        self.assertEqual((r.status, r.counterparty), (chain_orders.SHIPPED, "Макро - Олмалик"))
        demand = next(b for b in self.fake.posts if b.get("positions"))
        self.assertEqual(demand["description"], "900005")                     # otgruzka izohi: faqat «Номер поставки»
        self.assertIn("/organization/o9", demand["organization"]["meta"]["href"])              # VERTUNO
        self.assertEqual([p["quantity"] for p in demand["positions"]], [60, 10, 12, 15, 12])
        self.assertEqual(r.total, 10000 * (60 + 10 + 12 + 15 + 12))
        r2 = await chain_orders.import_order(self.orders[2])
        self.assertEqual(r2.status, chain_orders.DUPLICATE)

    async def test_unknown_store_waits_and_never_creates_counterparty(self):
        o = self.orders[0]
        o.store, o.order_no = "M999 НОВЫЙ", "1111199999"
        self._confirm_all()
        r = await chain_orders.import_order(o)
        self.assertEqual(r.status, chain_orders.NEED_STORE)
        self.assertEqual(self.fake.created_cp, [])
        self.assertEqual(makro_orders.unmapped_stores(), ["M999 НОВЫЙ"])
        makro_orders.set_store("M999", "a6", "Макро - Экопарк")
        r = await chain_orders.retry("1111199999")
        self.assertEqual((r.status, r.counterparty), (chain_orders.SHIPPED, "Макро - Экопарк"))

    async def test_compare_view_and_overview_texts(self):
        from handlers import chain as h
        self._ambiguous()
        await chain_orders.import_order(self.orders[2])
        text, kb = await h.compare_view()
        self.assertIn("5 ta bog'lanmagan", text)
        self.assertIn("Ice cream Ягода 120мл", text)
        datas = [b.callback_data for row in kb.inline_keyboard for b in row]
        self.assertNotIn("mka", datas)                                     # ishonchli taklif yo'q (ikkita bir xil)
        self.assertIn("mke:1000121914", datas)
        self.assertTrue(all(len(d.encode()) <= 64 for d in datas))
        skb = await h._store_kb("M999", "1111100003")
        sdatas = [b.callback_data for row in skb.inline_keyboard for b in row]
        self.assertEqual(len(sdatas), 11)
        self.assertTrue(all(len(d.encode()) <= 64 for d in sdatas))
        over = await h.makro_overview()
        self.assertIn("M148", over)
        self.assertIn("/makro_tekshir", over)

    async def test_makro_agents_filters_other_names(self):
        names = [a["name"] for a in await makro_orders.makro_agents()]
        self.assertEqual(len(names), 10)
        self.assertNotIn("Макросервис", names)

    async def test_delete_mapping(self):
        makro_orders.set_store("M006", "a0", "Макро - Глинка")
        makro_orders.set_product("1000121914", "p1000121914", "Ice cream Ягода 120мл", "MOROJ.ICE CREAM YAGODA 120ML")
        self.assertEqual(makro_orders.products()[0]["makro_name"], "MOROJ.ICE CREAM YAGODA 120ML")
        self.assertEqual(makro_orders.delete("M006"), "filial M006")
        self.assertEqual(makro_orders.delete("1000121914"), "artikul 1000121914")
        self.assertIsNone(makro_orders.delete("1000121914"))


if __name__ == "__main__":
    unittest.main()


class ApiTests(unittest.IsolatedAsyncioTestCase):
    """Mini App «Makro» bo'limi: ko'rish, filial/artikul o'rgatish, takliflarni tasdiqlash, qayta urinish; ishchiga yopiq."""
    TOKEN = "123:secret-token"

    def setUp(self):
        self.fake = MakroFake()
        self.addCleanup(install(self.fake))
        seed, makro_orders.SEED_ARTICLES = makro_orders.SEED_ARTICLES, {}        # ma'lum artikullar ro'yxatisiz (alohida test bor)
        self.addCleanup(setattr, makro_orders, "SEED_ARTICLES", seed)
        chain_orders.clear_cache()
        makro_orders.clear_cache()
        with database._conn() as c:
            for t in ("chain_orders", "chain_store", "chain_products", "announced_orders"):
                c.execute(f"DELETE FROM {t}")

    async def _client(self):
        from aiohttp.test_utils import TestClient, TestServer

        from webapp import api as wapi
        client = TestClient(TestServer(wapi.create_app(bot_token=self.TOKEN, admin_ids={1}, worker_ids={2})))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    def _h(self, uid=1):
        from tests.helpers import make_init_data
        return {"Authorization": "tma " + make_init_data(self.TOKEN, user_id=uid)}

    async def test_teach_and_retry(self):
        orders = chain_orders.parse_any(sample())
        o = orders[0]
        o.store = "M999 НОВЫЙ"
        await chain_orders.import_order(o)                       # filial noma'lum -> kutadi
        c = await self._client()
        r = await c.get("/api/makro", headers=self._h())
        d = await r.json()
        self.assertEqual(r.status, 200)
        self.assertEqual(len(d["agents"]), 10)
        self.assertEqual(d["pending_stores"], [{"code": "M999", "store": "M999 НОВЫЙ"}])
        self.assertEqual(len(d["pending"]), 4)
        self.assertEqual(len(d["orders"]), 1)
        r = await c.post("/api/makro/store", json={"code": "m999", "agent_id": "a6"}, headers=self._h())
        self.assertEqual((await r.json())["agent_name"], "Макро - Экопарк")
        r = await c.post("/api/makro/accept", json={}, headers=self._h())
        saved = {x["art"] for x in (await r.json())["saved"]}
        self.assertIn("1000121916", saved)
        for art in {"1000121909", "1000121916", "1000121933", "1000121937"} - saved:
            r = await c.post("/api/makro/product", json={"art": art, "product_id": f"p{art}"}, headers=self._h())
            self.assertEqual(r.status, 200)
        d = await (await c.get("/api/makro", headers=self._h())).json()
        self.assertEqual((d["pending"], d["pending_stores"]), ([], []))
        self.assertEqual(len(d["products"]), 4)
        r = await c.post("/api/makro/retry", json={}, headers=self._h())
        res = (await r.json())["results"]
        self.assertEqual([x["status"] for x in res], ["shipped"])
        r = await c.post("/api/makro/product", json={"art": "1000121909", "product_id": ""}, headers=self._h())
        self.assertEqual(r.status, 200)
        self.assertIsNone(database.chain_product_get("makro:1000121909"))

    async def test_worker_forbidden_and_bad_input(self):
        c = await self._client()
        self.assertEqual((await c.get("/api/makro", headers=self._h(2))).status, 403)
        r = await c.post("/api/makro/store", json={"code": "xx", "agent_id": "a1"}, headers=self._h())
        self.assertEqual(r.status, 400)
        r = await c.post("/api/makro/product", json={"art": "1000121909", "product_id": "nope"}, headers=self._h())
        self.assertEqual(r.status, 400)


class StoreNameTests(unittest.IsolatedAsyncioTestCase):
    """Filialni Excel'dagi to'liq yozuv yoki faqat nomi bilan o'rgatish (Mini App'dagi filial kartasi)."""

    def setUp(self):
        self.fake = MakroFake()
        self.addCleanup(install(self.fake))
        seed, makro_orders.SEED_ARTICLES = makro_orders.SEED_ARTICLES, {}        # ma'lum artikullar ro'yxatisiz (alohida test bor)
        self.addCleanup(setattr, makro_orders, "SEED_ARTICLES", seed)
        makro_orders.clear_cache()
        with database._conn() as c:
            for t in ("chain_orders", "chain_store", "chain_products"):
                c.execute(f"DELETE FROM {t}")

    async def test_full_excel_text_becomes_code(self):
        self.assertEqual(makro_orders.teach_store("M063-ТАШ..ЭКОПАРК", "a6", "Макро - Экопарк"), "M063")
        self.assertEqual(database.chain_store_get("makro:M063")["agent_id"], "a6")

    async def test_name_only_alias_is_used_and_listed(self):
        o = chain_orders.parse_any(sample())[0]
        o.store, o.order_no = "M321 БОЧКА ЯНГИ", "1111100321"
        self.assertEqual(makro_orders.unmapped_stores([o]), ["M321 БОЧКА ЯНГИ"])
        self.assertEqual(makro_orders.teach_store("БОЧКА ЯНГИ", "a9", "Макро - Бочка"), "БОЧКА ЯНГИ")
        self.assertEqual(makro_orders.unmapped_stores([o]), [])
        cp = await makro_orders.resolve_counterparty(o)
        self.assertEqual(cp["name"], "Макро - Бочка")
        self.assertEqual(database.chain_store_get("makro:M321")["agent_id"], "a9")     # kod ham eslab qolindi
        self.assertIn({"code": "БОЧКА ЯНГИ", "agent_id": "a9", "agent_name": "Макро - Бочка"}, makro_orders.stores())
        self.assertEqual(makro_orders.delete("БОЧКА ЯНГИ"), "filial nomi БОЧКА ЯНГИ")
        with self.assertRaises(ValueError):
            makro_orders.teach_store("  ", "a9", "Макро - Бочка")


OLD_LAYOUT = [
    ["ДатаСоздан", "З-д", "З-д", "Номер поставки", "Артикул", "Наименование", "Цена нетто", "Кол-во в поставке", "БЕИ",
     "Д/поставки", "День поставки", "ДокумЗакуп", "Поставщик", "Номер счета поставщика", "Договор", "Наш знак", "Создал",
     "Статус", "Ответственный менеджер"],
    ["2026-09-29", "WT03", "Долина", 900001, 1000121906, "MOROJ.ESKIMO SHOKOLAD 50GR", 1000.5, 30.0, "ШТ", "2026-09-30",
     "Среда", 1111100900, 10000001, "OOO VERTUNO", 2000000001, "X", "Y", "OOO VERTUNO-2000000001", "Z"],
    ["2026-09-29", "WT03", "Долина", 900001, 1000121907, "MOROJ.ESKIMO MANGO 50GR", 1000.5, 30.0, "ШТ", "2026-09-30",
     "Среда", 1111100900, 10000001, "OOO VERTUNO", 2000000001, "X", "Y", "OOO VERTUNO-2000000001", "Z"],
]


class SeedAndOldLayoutTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = MakroFake()
        self.addCleanup(install(self.fake))
        makro_orders.clear_cache()
        with database._conn() as c:
            for t in ("chain_orders", "chain_store", "chain_products"):
                c.execute(f"DELETE FROM {t}")
            c.execute("DELETE FROM vil_meta WHERE k LIKE 'makro%'")

    def test_old_layout_with_two_plant_columns(self):
        import io

        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Лист1"
        for r in OLD_LAYOUT:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        orders = chain_orders.parse_any(buf.getvalue())
        self.assertEqual(len(orders), 1)
        o = orders[0]
        self.assertEqual((o.order_no, o.store, o.delivery_date, o.company), ("1111100900", "WT03 Долина", "2026-09-30", "Макро"))
        self.assertEqual([(i.sku, i.qty) for i in o.items], [("1000121906", 30), ("1000121907", 30)])
        self.assertEqual(makro_orders.store_code(o.store), "WT03")

    async def test_seed_maps_known_stores_and_confident_articles_once(self):
        rep = await makro_orders.seed()
        self.assertIn("M095 -> Макро - Оксорой урбан", rep["stores"])
        self.assertIn("WT03 -> Макро - Водий", rep["stores"])
        self.assertEqual(database.chain_store_get("makro:M146")["agent_name"], "Макро - Юнус Обод")
        auto = {line.split()[0] for line in rep["auto"]}
        self.assertIn("1000121914", auto)                                   # Ice cream Ягода 120мл
        self.assertNotIn("1000121906", auto)                                # katalogda shokoladli eskimo yo'q
        self.assertIsNotNone(makro_orders.auto_score("1000121914"))
        self.assertIn("1000121906", {it.sku for it in makro_orders.unmapped_items()})
        makro_orders.set_product("1000121914", "p1000121914", "Ice cream Ягода 120мл")
        self.assertIsNone(makro_orders.auto_score("1000121914"))           # qo'lda tanlandi — endi «avto» emas
        self.assertEqual(await makro_orders.seed(), {"skipped": True})      # ikkinchi marta ishlamaydi
        database.chain_store_set("makro:M006", "a9", "Макро - Бочка")      # siz o'rgatganingiz o'zgarmaydi
        await makro_orders.seed(force=True)
        self.assertEqual(database.chain_store_get("makro:M006")["agent_name"], "Макро - Бочка")


class BoxUnitTests(unittest.IsolatedAsyncioTestCase):
    """Makro miqdori dona; MoySklad'da «Коробка» bo'lgan mahsulot korobkaga aylantiriladi (12 dona = 1 korobka)."""

    def setUp(self):
        import abarot
        self.fake = MakroFake()
        self.addCleanup(install(self.fake))
        makro_orders.clear_cache()
        with database._conn() as c:
            for t in ("chain_orders", "chain_store", "chain_products", "box_sizes"):
                c.execute(f"DELETE FROM {t}")
        old = abarot._uoms

        async def uoms():
            return {"box": "Коробка", "pc": "шт"}
        abarot._uoms = uoms
        self.addCleanup(setattr, abarot, "_uoms", old)

    def _prod(self, pid, name, uom):
        p = product(pid, name, price=99300)
        p["uom"] = {"meta": {"href": f"https://x/entity/uom/{uom}"}}
        self.fake.products[pid] = p
        return p

    async def test_box_product_quantity_is_converted(self):
        o = chain_orders.parse_any(sample("makro_sample_text.xlsx"))[0]              # M006: 12 ШТ ICE CREAM YAGODA
        self._prod("pbox", "Стакан 120мл. Лесные ягоды (12-шт)", "box")
        makro_orders.set_product("1000121914", "pbox", "Стакан 120мл. Лесные ягоды (12-шт)")
        r = await chain_orders.import_order(o)
        self.assertEqual(r.status, chain_orders.SHIPPED)
        demand = next(b for b in self.fake.posts if b.get("positions"))
        self.assertEqual([p["quantity"] for p in demand["positions"]], [1])
        self.assertEqual(r.total, 99300)
        self.assertEqual(demand["description"], "900000")

    async def test_box_without_known_size_waits(self):
        o = chain_orders.parse_any(sample("makro_sample_text.xlsx"))[0]
        self._prod("pbox2", "Стакан Ягода", "box")
        makro_orders.set_product("1000121914", "pbox2", "Стакан Ягода")
        r = await chain_orders.import_order(o)
        self.assertEqual(r.status, chain_orders.NEED_PRODUCTS)
        self.assertIn("korobka", r.missing_products[0])
        database.box_size_set("pbox2", "Стакан Ягода", 12)
        r = await chain_orders.retry(o.order_no)
        self.assertEqual(r.status, chain_orders.SHIPPED)

    async def test_piece_product_unchanged(self):
        o = chain_orders.parse_any(sample("makro_sample_text.xlsx"))[0]
        self._prod("ppc", "Frutty pop", "pc")
        makro_orders.set_product("1000121914", "ppc", "Frutty pop")
        await chain_orders.import_order(o)
        demand = next(b for b in self.fake.posts if b.get("positions"))
        self.assertEqual([p["quantity"] for p in demand["positions"]], [12])


class InactiveTests(unittest.IsolatedAsyncioTestCase):
    """«Nofaol» artikul (bizda vaqtincha yo'q) otgruzkaga qo'shilmaydi, xabarda aytiladi; qayta yoqilsa yana qo'shiladi."""

    def setUp(self):
        self.fake = MakroFake()
        self.addCleanup(install(self.fake))
        makro_orders.clear_cache()
        with database._conn() as c:
            for t in ("chain_orders", "chain_store", "chain_products"):
                c.execute(f"DELETE FROM {t}")
            c.execute("DELETE FROM vil_meta WHERE k LIKE 'makro_off:%'")
        for art, name in PRODUCTS.items():
            makro_orders.set_product(art, f"p{art}", name)

    async def test_inactive_item_is_skipped_and_reported(self):
        o = chain_orders.parse_any(sample())[0]                                  # M007: 4 ta mahsulot
        makro_orders.set_off("1000121933", True)
        self.assertTrue(next(p for p in makro_orders.products() if p["art"] == "1000121933")["off"])
        r = await chain_orders.import_order(o)
        self.assertEqual(r.status, chain_orders.SHIPPED)
        demand = next(b for b in self.fake.posts if b.get("positions"))
        self.assertEqual(len(demand["positions"]), 3)
        self.assertIn("⛔ bizda yo", chain_orders.format_result(r))
        self.assertIn("1 ta nofaol", chain_orders.format_summary([r]))

    async def test_all_inactive_creates_nothing(self):
        o = chain_orders.parse_any(sample())[1]                                  # M061: 1 ta mahsulot
        makro_orders.set_off("1000121937", True)
        r = await chain_orders.import_order(o)
        self.assertEqual(r.status, chain_orders.ERROR)
        self.assertFalse([b for b in self.fake.posts if b.get("positions")])
        makro_orders.set_off("1000121937", False)
        r = await chain_orders.retry(o.order_no)
        self.assertEqual(r.status, chain_orders.SHIPPED)

    async def test_api_toggle(self):
        from aiohttp.test_utils import TestClient, TestServer

        from tests.helpers import make_init_data
        from webapp import api as wapi
        tok = "123:secret-token"
        client = TestClient(TestServer(wapi.create_app(bot_token=tok, admin_ids={1})))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        h = {"Authorization": "tma " + make_init_data(tok, user_id=1)}
        r = await client.post("/api/makro/active", json={"art": "1000121914", "active": False}, headers=h)
        self.assertEqual(r.status, 200)
        self.assertTrue(makro_orders.is_off("1000121914"))
        d = await (await client.get("/api/makro", headers=h)).json()
        self.assertTrue(next(p for p in d["products"] if p["art"] == "1000121914")["off"])
        await client.post("/api/makro/active", json={"art": "1000121914", "active": True}, headers=h)
        self.assertFalse(makro_orders.is_off("1000121914"))
