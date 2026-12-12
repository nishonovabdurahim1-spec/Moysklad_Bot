"""Zanjir (Excel) zakazlari: o'qish, kontragent/narx/mahsulot tekshiruvi, zakaz + avto-otgruzka, qayta urinish."""
import asyncio
import os
import sys
import types
import unittest

from tests.ms_fake import BASE, FakeMS, install, make_order, meta

import autoship
import chain_orders
import database
import moysklad_api as api

SAMPLE = os.path.join(os.path.dirname(__file__), "data", "chain_order_sample.xlsx")
BARCODES = ["4780069920100", "4780069920117", "4780069920124", "4780069920148"]


def sample_bytes() -> bytes:
    with open(SAMPLE, "rb") as f:
        return f.read()


def product(pid, name, barcode, price=None, price_type="Теген"):
    p = {"id": pid, "name": name, "code": pid, "article": "", "meta": meta("product", pid),
         "barcodes": [{"ean13": barcode}], "salePrices": []}
    if price is not None:
        p["salePrices"].append({"value": int(price * 100), "priceType": {"name": price_type}})
    return p


class ChainFake(FakeMS):
    def __init__(self):
        super().__init__()
        self.order = make_order(agent="Теген 13 Наманган", state="Новый")
        self.cp_rows, self.cp_full, self.created_cp, self.products = [], {}, [], {}

    def add_cp(self, name="Теген 13 Наманган", price_type="Теген", cid="cp1"):
        row = {"id": cid, "name": name, "meta": meta("counterparty", cid)}
        if price_type:
            row["priceType"] = {"name": price_type}
        self.cp_rows.append(row)
        self.cp_full[cid] = row
        return row

    def add_products(self, price=4000, price_type="Теген", skip=()):
        for i, bc in enumerate(BARCODES):
            if bc in skip:
                continue
            self.products[bc] = [product(f"p{i}", f"Птичье молоко {i}", bc, price, price_type)]

    async def __call__(self, method, path, *, params=None, json_body=None):
        p = path.replace(BASE, "")
        if method == "GET" and p == "/entity/counterparty":
            s = (params or {}).get("search", "").lower()
            return {"rows": [r for r in self.cp_rows if s in r["name"].lower()]}
        if method == "POST" and p == "/entity/counterparty":
            self.created_cp.append(json_body)
            row = {"id": "cpNEW", "name": json_body["name"], "meta": meta("counterparty", "cpNEW")}
            self.cp_full["cpNEW"] = row
            return row
        if method == "GET" and p.startswith("/entity/counterparty/"):
            cid = p.rsplit("/", 1)[-1]
            if cid in self.cp_full:
                return self.cp_full[cid]
            raise api.MoySkladNotFound("yo'q")
        if method == "GET" and p == "/entity/product":
            return {"rows": self.products.get((params or {}).get("search", ""), [])}
        return await super().__call__(method, path, params=params, json_body=json_body)


class ParseTests(unittest.TestCase):
    def test_parse_real_sample(self):
        o = chain_orders.parse(sample_bytes())
        self.assertEqual(o.order_no, "000000413188")
        self.assertEqual(o.order_date, "2026-12-11")
        self.assertEqual(o.delivery_date, "2026-12-14")
        self.assertEqual((o.company, o.store), ("Теген", "13 Наманган"))
        self.assertEqual(o.manager, "Игорь Ем")
        self.assertEqual(len(o.items), 4)
        self.assertEqual([i.qty for i in o.items], [3, 3, 3, 3])
        self.assertEqual([i.barcode for i in o.items], BARCODES)
        self.assertEqual([i.file_price for i in o.items], [0, 0, 4000, 0])

    def test_not_excel_and_not_chain(self):
        with self.assertRaises(chain_orders.ChainParseError):
            chain_orders.parse(b"hello world")

    def test_xls_path_uses_xlrd(self):
        """Eski .xls: xlrd orqali o'qiladi (xlrd bu yerda soxta modul bilan almashtirilgan)."""
        rows = [["Заказ № 55 от 2026.12.01"], ["Компания", "Теген"], ["Название магазина", "5 Андижан"],
                ["Дата поставки", "2026.12.03"], [],
                ["#", "SKU", "Название SKU", "Ед.измерения", "Количество", "Цена закупки", "Сумма", "Штрихкод"],
                [1.0, "111_", "Банан", "шт", 2.0, 0.0, 0.0, "4780069920100"], [], ["", "", "Итого", "", 2.0, "", 0.0, ""]]
        sheet = types.SimpleNamespace(nrows=len(rows), row_values=lambda i: rows[i])
        fake = types.ModuleType("xlrd")
        fake.open_workbook = lambda file_contents: types.SimpleNamespace(sheet_by_index=lambda i: sheet)
        old = sys.modules.get("xlrd")
        sys.modules["xlrd"] = fake
        try:
            o = chain_orders.parse(b"\xd0\xcf\x11\xe0" + b"\x00" * 8)
        finally:
            if old is None:
                del sys.modules["xlrd"]
            else:
                sys.modules["xlrd"] = old
        self.assertEqual((o.order_no, o.store, o.delivery_date), ("55", "5 Андижан", "2026-12-03"))
        self.assertEqual((o.items[0].qty, o.items[0].barcode), (2, "4780069920100"))


class FlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fake = ChainFake()
        self.addCleanup(install(self.fake))
        chain_orders.clear_cache()
        with database._conn() as c:
            for t in ("chain_orders", "chain_store", "announced_orders"):
                c.execute(f"DELETE FROM {t}")
        self.order = chain_orders.parse(sample_bytes())

    async def test_new_counterparty_is_created_and_order_waits_for_prices(self):
        r = await chain_orders.import_order(self.order)
        self.assertEqual((r.status, r.created_cp), (chain_orders.NEED_PRICES, True))
        self.assertEqual(self.fake.created_cp, [{"name": "Теген 13 Наманган"}])
        self.assertFalse([b for b in self.fake.posts if b.get("positions")])        # zakaz ochilmadi
        self.assertIn("Yangi kontragent", chain_orders.format_result(r))
        self.assertEqual(database.chain_order_get("000000413188")["status"], chain_orders.NEED_PRICES)

    async def test_no_price_type_blocks(self):
        self.fake.add_cp(price_type=None)
        r = await chain_orders.import_order(self.order)
        self.assertEqual(r.status, chain_orders.NEED_PRICES)
        self.assertIn("narx turi", r.error)
        self.assertEqual(self.fake.created_cp, [])

    async def test_missing_price_for_some_items_lists_them(self):
        self.fake.add_cp()
        self.fake.add_products(price=None)
        self.fake.products[BARCODES[2]] = [product("p2", "Птичье молоко 2", BARCODES[2], 4000)]
        r = await chain_orders.import_order(self.order)
        self.assertEqual(r.status, chain_orders.NEED_PRICES)
        self.assertEqual(len(r.missing_prices), 3)
        self.assertFalse([b for b in self.fake.posts if b.get("positions")])

    async def test_unknown_product_blocks(self):
        self.fake.add_cp()
        self.fake.add_products(skip=(BARCODES[1],))
        r = await chain_orders.import_order(self.order)
        self.assertEqual(r.status, chain_orders.NEED_PRODUCTS)
        self.assertEqual(len(r.missing_products), 1)
        self.assertIn(BARCODES[1], r.missing_products[0])

    async def test_full_flow_creates_order_and_shipment(self):
        self.fake.add_cp()
        self.fake.add_products(price=4000)
        r = await chain_orders.import_order(self.order)
        self.assertEqual((r.status, r.demand, r.ms_order), (chain_orders.SHIPPED, "18813", "11800"))
        self.assertEqual(r.total, 48000)
        order_post = next(b for b in self.fake.posts if b.get("positions") and b.get("description", "").startswith("Excel zakaz"))
        self.assertEqual([p["price"] for p in order_post["positions"]], [400000] * 4)      # tiyinda, MoySklad narxidan
        self.assertEqual([p["quantity"] for p in order_post["positions"]], [3, 3, 3, 3])
        self.assertEqual(order_post["deliveryPlannedMoment"], "2026-12-14 12:00:00")
        self.assertIn("000000413188", order_post["description"])
        self.assertTrue(any("customerorder" in p for p, _ in self.fake.puts))               # «Собран» ga ko'tarildi
        self.assertTrue(any(b.get("organization") for b in self.fake.posts))                # otgruzka (demand) yaratildi
        self.assertIn("otgruzka №18813", chain_orders.format_result(r))

    async def test_file_price_is_ignored(self):
        """Fayldagi «Цена закупки» (4000 / 0) emas, MoySklad narxi ishlatiladi."""
        self.fake.add_cp()
        self.fake.add_products(price=5500)
        r = await chain_orders.import_order(self.order)
        self.assertEqual(r.total, 5500 * 12)

    async def test_duplicate_file_does_not_create_second_order(self):
        self.fake.add_cp()
        self.fake.add_products()
        await chain_orders.import_order(self.order)
        n = len(self.fake.posts)
        r2 = await chain_orders.import_order(self.order)
        self.assertEqual(r2.status, chain_orders.DUPLICATE)
        self.assertEqual(len(self.fake.posts), n)

    async def test_retry_after_prices_are_set(self):
        r = await chain_orders.import_order(self.order)               # yangi kontragent -> kutadi
        self.assertEqual(r.status, chain_orders.NEED_PRICES)
        cp = self.fake.cp_full["cpNEW"]
        cp["priceType"] = {"name": "Теген"}                           # admin MoySklad'da sozladi
        self.fake.add_products(price=4000)
        r2 = await chain_orders.retry("000000413188")
        self.assertEqual((r2.status, r2.demand), (chain_orders.SHIPPED, "18813"))
        self.assertEqual(len(self.fake.created_cp), 1)                # ikkinchi kontragent yaratilmadi

    async def test_shipment_failure_keeps_order_and_retry_ships_without_new_order(self):
        self.fake.add_cp()
        self.fake.add_products()
        orig = autoship.auto_ship_one

        async def boom(order_id):
            raise autoship.ShippingError("Green life ombori topilmadi")
        autoship.auto_ship_one = boom
        try:
            r = await chain_orders.import_order(self.order)
        finally:
            autoship.auto_ship_one = orig
        self.assertEqual(r.status, chain_orders.ORDERED)
        self.assertIn("ombori", r.error)
        orders_before = len([b for b in self.fake.posts if b.get("positions") and b.get("description")])
        r2 = await chain_orders.retry("000000413188")
        self.assertEqual(r2.status, chain_orders.SHIPPED)
        orders_after = len([b for b in self.fake.posts if b.get("positions") and b.get("description")])
        self.assertEqual(orders_after, orders_before)                  # zakaz takror ochilmadi

    async def test_auto_ship_off_only_creates_order(self):
        self.fake.add_cp()
        self.fake.add_products()
        r = await chain_orders.import_order(self.order, auto_ship=False)
        self.assertEqual(r.status, chain_orders.ORDERED)
        self.assertEqual(r.demand, "")
        self.assertFalse(self.fake.puts)                              # otgruzka yo'q: zakaz «Собран» ga ko'tarilmadi

    async def test_ambiguous_counterparties_stop(self):
        self.fake.add_cp(name="Теген 13 Наманган", cid="cpA")
        self.fake.add_cp(name="Теген 13 Наманган (старый)", cid="cpB")
        r = await chain_orders.import_order(self.order)
        self.assertEqual(r.status, chain_orders.ERROR)
        self.assertIn("bir nechta", r.error)
        self.assertEqual(self.fake.created_cp, [])

    async def test_concurrent_files_for_same_store_create_one_counterparty(self):
        o2 = chain_orders.parse(sample_bytes())
        o2.order_no = "000000413999"
        await asyncio.gather(chain_orders.import_order(self.order), chain_orders.import_order(o2))
        self.assertEqual(len(self.fake.created_cp), 1)


class FormatTests(unittest.TestCase):
    def test_status_and_summary(self):
        database.init_db()
        with database._conn() as c:
            c.execute("DELETE FROM chain_orders")
        database.chain_order_save("1", store_name="13 Наманган", status=chain_orders.NEED_PRICES)
        database.chain_order_save("2", store_name="5 Андижан", status=chain_orders.SHIPPED, demand_name="777")
        txt = chain_orders.format_status(database.chain_orders_list(limit=10))
        self.assertIn("Kutayotganlar (1)", txt)
        self.assertIn("№2", txt)
        res = [chain_orders.Result(status=chain_orders.SHIPPED, order_no="2", store="5 Андижан", demand="777", total=1000),
               chain_orders.Result(status=chain_orders.NEED_PRICES, order_no="1", store="13 Наманган", error="narx yo'q")]
        s = chain_orders.format_summary(res)
        self.assertIn("1 ta otgruzka bo'ldi, 1 ta kutmoqda", s)

    def test_html_is_escaped(self):
        r = chain_orders.Result(status=chain_orders.ERROR, order_no="1", store="<b>x</b>", error="a<b")
        self.assertNotIn("<b>x</b>", chain_orders.format_result(r).replace("<b>Zakaz", ""))


if __name__ == "__main__":
    unittest.main()


class StoreNumberTests(unittest.IsolatedAsyncioTestCase):
    """Excel'dagi «28 Чирчик микрорайон-1» ↔ MoySklad'dagi «T28 ТЕГЕН ВЕСНА» (do'kon raqami bo'yicha)."""
    def setUp(self):
        self.fake = ChainFake()
        self.addCleanup(install(self.fake))
        chain_orders.clear_cache()
        with database._conn() as c:
            for t in ("chain_orders", "chain_store", "announced_orders"):
                c.execute(f"DELETE FROM {t}")

    def order(self, store, company="Теген"):
        o = chain_orders.parse(sample_bytes())
        o.store, o.company = store, company
        return o

    def test_store_number(self):
        n = chain_orders.store_number
        self.assertEqual([n("28 Чирчик микрорайон-1"), n("Т17 Гринвич"), n("T17 Гринвич"), n("09 Саракулька"), n("Андижан")],
                         ["28", "17", "17", "9", ""])

    async def test_matches_t_number_counterparty_without_creating(self):
        for cid, nm in (("a", "T28 ТЕГЕН ВЕСНА"), ("b", "T2 ТЕГЕН ДРУГОЙ"), ("c", "T280 ТЕГЕН ДРУГОЙ"), ("d", "T1 ТЕГЕН РИСОВЫЙ")):
            self.fake.add_cp(name=nm, cid=cid)
        cp = await chain_orders.resolve_counterparty(self.order("28 Чирчик микрорайон-1"))
        self.assertEqual((cp["id"], cp["created"]), ("a", False))
        self.assertEqual(self.fake.created_cp, [])

    async def test_cyrillic_t_and_name_without_company(self):
        self.fake.add_cp(name="Т32 ТРОИЦКИЙ", cid="x")                  # kirill «Т», nomda «ТЕГЕН» yo'q
        cp = await chain_orders.resolve_counterparty(self.order("32 Чирчик Троицк"))
        self.assertEqual(cp["id"], "x")

    async def test_leading_zero_and_t_prefix_in_excel(self):
        self.fake.add_cp(name="T9 ТЕГЕН САРАКУЛЬКА", cid="s")
        self.assertEqual((await chain_orders.resolve_counterparty(self.order("09 Саракулька")))["id"], "s")
        chain_orders.clear_cache()
        self.assertEqual((await chain_orders.resolve_counterparty(self.order("Т9 Саракулька")))["id"], "s")

    async def test_two_counterparties_with_same_number_stop(self):
        self.fake.add_cp(name="T28 ТЕГЕН ВЕСНА", cid="a")
        self.fake.add_cp(name="T28 ТЕГЕН ВЕСНА (дубль)", cid="b")
        with self.assertRaises(chain_orders.ChainError):
            await chain_orders.resolve_counterparty(self.order("28 Чирчик микрорайон-1"))

    async def test_other_company_with_same_number_is_not_used(self):
        self.fake.add_cp(name="Корзинка 28 Центр", cid="k")
        cp = await chain_orders.resolve_counterparty(self.order("28 Чирчик микрорайон-1"))
        self.assertTrue(cp["created"])                                   # Теген bilan bog'liq emas — yangi yaratiladi
