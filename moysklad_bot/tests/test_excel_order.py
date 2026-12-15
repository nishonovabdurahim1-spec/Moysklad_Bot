"""Excel buyurtma (do'kon zanjiri): o'qish, kontragent, narx, zakaz, otgruzka, takrorlanmaslik."""
import asyncio
import io
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest

import autoship
import config
import database
import excel_order as xl
import moysklad_api as api

DATA = Path(__file__).parent / "data"
EAN = {"4780069920100": "p1", "4780069920117": "p2", "4780069920124": "p3", "4780069920148": "p4"}


def run(coro):
    return asyncio.run(coro)


def make_xlsx(**over) -> bytes:
    o = {"num": "000000413188", "store": "13 Наманган", "qty": 3, "barcode": "4780069920100", **over}
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["", "", f"Заказ № {o['num']} от 2026.12.11"])
    ws.append([])
    ws.append(["", "", "Поставщик", "UNIGEL BIZNES OOO птичье молоко"])
    ws.append(["", "", "Дата поставки", "2026.12.14"])
    ws.append(["", "", "Компания", "Теген"])
    ws.append(["", "", "Название магазина", o["store"]])
    ws.append(["", "", "Адрес склада", "г. Наманган"])
    ws.append(["#", "SKU", "Название SKU", "Ед.измерения", "Количество", "Цена закупки", "Сумма", "Штрихкод"])
    ws.append([1, "30559_", "UNIGEL ПТИЧЬЕ МОЛОКО БАНАН 160 ГР._", "шт", o["qty"], 0, 0, float(o["barcode"]) if o["barcode"] else ""])
    ws.append(["", "", "", "", o["qty"], "", 0, ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------- o'qish ----------
def test_parse_real_xls_files():
    o = xl.parse((DATA / "order_namangan.xls").read_bytes())
    assert (o["number"], o["order_date"], o["store"], o["company"], o["delivery"]) == ("000000413188", "2026.12.11", "13 Наманган", "Теген", "2026.12.14")
    assert o["supplier"].startswith("UNIGEL BIZNES") and o["address"].startswith("г. Наманган")
    assert [(ln["sku"], ln["qty"], ln["barcode"]) for ln in o["lines"]] == [
        ("30559_", 3, "4780069920100"), ("95436_", 3, "4780069920117"), ("46055_", 3, "4780069920124"), ("61554_", 3, "4780069920148")]
    assert xl.parse((DATA / "order_nurafshon.xls").read_bytes())["store"] == "33 Нурафшон"


def test_parse_xlsx_and_float_barcode():
    o = xl.parse(make_xlsx())
    assert o["lines"][0]["barcode"] == "4780069920100" and o["lines"][0]["qty"] == 3 and len(o["lines"]) == 1   # «Jami» qatori olinmaydi


@pytest.mark.parametrize("data,msg", [
    (b"salom", "Excel"), (b"PK\x03\x04junk", "ochilmadi"), (b"\xd0\xcf\x11\xe0junk", "ochilmadi"),
    (b"x" * (xl.MAX_BYTES + 1), "katta"),
])
def test_parse_rejects_garbage(data, msg):
    with pytest.raises(xl.ExcelError, match=msg):
        xl.parse(data)


def test_parse_rejects_bad_template_and_bad_qty():
    wb = openpyxl.Workbook()
    wb.active.append(["boshqa", "fayl"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(xl.ExcelError, match="shablon"):
        xl.parse(buf.getvalue())
    for q in (0, -2):
        with pytest.raises(xl.ExcelError, match="miqdor"):
            xl.parse(make_xlsx(qty=q))


# ---------- soxta MoySklad ----------
class FakeMS:
    def __init__(self, price_type="Теген", prices=None):
        self.agents, self.price_type, self.created, self.orders, self.demands = [], price_type, [], [], []
        self.prices = {"p1": 3500.0, "p2": 3500.0, "p3": 4000.0, "p4": 5000.0} if prices is None else prices
        self.product_rows = {pid: {"id": pid, "name": f"Товар {pid}", "barcodes": [{"ean13": e}], "article": "", "code": "",
                                   "salePrices": [{"value": int(v * 100), "priceType": {"name": "Теген"}}] if v else []}
                             for e, pid in EAN.items() for v in [self.prices.get(pid)]}

    async def search_counterparty(self, q, limit=5):
        return [a for a in self.agents if q.lower() in a["name"].lower()]

    async def create_counterparty(self, name, extra=None):
        a = {"id": f"a{len(self.agents) + 1}", "name": name, "meta": {"href": f"x/entity/counterparty/a{len(self.agents) + 1}"}, "extra": extra}
        self.agents.append(a)
        self.created.append(a)
        return a

    async def request(self, method, path, **kw):
        if path.startswith("/entity/counterparty/"):
            a = next(x for x in self.agents if x["id"] == path.rsplit("/", 1)[-1])
            return {**a, "priceType": {"name": self.price_type} if self.price_type else None}
        raise AssertionError(path)

    async def search_products(self, q, limit=5):
        return [p for e, pid in EAN.items() for p in [self.product_rows[pid]] if q == e]

    async def create_document(self, doc_type, org, store, items, agent_id=None, description="", moment=None, state_meta=None, **kw):
        self.orders.append({"items": items, "agent": agent_id, "description": description, "org": org})
        return {"id": f"co{len(self.orders)}", "name": f"0000{len(self.orders)}"}

    async def create_shipment(self, order_id, **kw):
        self.demands.append((order_id, kw))
        return {"name": f"Отг-{len(self.demands)}"}


@pytest.fixture
def ms(monkeypatch):
    f = FakeMS()
    monkeypatch.setattr(api, "search_counterparty", f.search_counterparty)
    monkeypatch.setattr(api, "create_counterparty", f.create_counterparty)
    monkeypatch.setattr(api, "_request", f.request)
    monkeypatch.setattr(api, "search_products", f.search_products)
    monkeypatch.setattr(api, "create_document", f.create_document)
    monkeypatch.setattr(autoship, "create_shipment", f.create_shipment)

    async def state():
        return {"href": "state"}

    async def store():
        return {"id": "S1", "name": "Green life Склад"}
    monkeypatch.setattr(autoship, "_collect_state_meta", state)
    monkeypatch.setattr(autoship, "get_store", store)

    async def cat(kind):
        return [{"id": "O1", "name": "UNIGEL BIZNES OOO"}, {"id": "O2", "name": "HASANOV GOODS"}] if kind == "org" else [{"id": "S1", "name": "Green life Склад"}]
    monkeypatch.setattr(xl, "get_catalog", cat)
    return f


def order(**kw):
    return xl.parse(make_xlsx(**kw) if kw else (DATA / "order_namangan.xls").read_bytes())


def test_new_counterparty_is_created_and_order_waits(ms):
    r = run(xl.process(order()))
    assert r["status"] == "created" and ms.orders == [] and ms.demands == []              # narxsiz otgruzka qilinmaydi
    a = ms.created[0]
    assert a["name"] == "13 Наманган" and a["extra"]["tags"] == ["Теген"] and a["extra"]["actualAddress"].startswith("г. Наманган")
    assert database.excel_get("000000413188")["status"] == "waiting"


def test_resend_after_price_setup_creates_order_and_shipment_once(ms):
    run(xl.process(order()))                                                              # 1-marta: kontragent yaratildi
    r = run(xl.process(order()))                                                          # narx turi sozlangan (FakeMS.price_type)
    assert r["status"] == "done" and len(ms.created) == 1
    assert len(ms.orders) == 1 and len(ms.demands) == 1
    items = ms.orders[0]["items"]
    assert [(i["quantity"], i["price"]) for i in items] == [(3, 3500.0), (3, 3500.0), (3, 4000.0), (3, 5000.0)]   # narx — fayldan EMAS
    assert ms.orders[0]["org"] == "O1" and "Excel № 000000413188" in ms.orders[0]["description"]
    assert r["total"] == 3 * (3500 + 3500 + 4000 + 5000)
    oid, kw = ms.demands[0]
    assert oid == "co1" and kw["exact"] is True and kw["org"]["id"] == "O1"
    again = run(xl.process(order()))                                                      # qayta yuborildi
    assert again["status"] == "skipped" and len(ms.orders) == 1 and len(ms.demands) == 1


def test_no_price_type_waits(ms):
    run(xl.process(order()))
    ms.price_type = None
    r = run(xl.process(order()))
    assert r["status"] == "waiting" and "narx turi" in r["text"] and ms.orders == []


def test_missing_price_or_product_blocks_whole_order(ms):
    run(xl.process(order()))
    ms.product_rows["p3"]["salePrices"] = []                                              # bitta mahsulotda narx yo'q
    r = run(xl.process(order()))
    assert r["status"] == "waiting" and "narxi yo'q" in r["text"] and ms.orders == []     # yarim buyurtma yaratilmaydi
    ms.product_rows["p3"]["salePrices"] = [{"value": 400000, "priceType": {"name": "Теген"}}]
    ms.product_rows["p4"]["barcodes"] = []
    r = run(xl.process(order()))
    assert r["status"] == "waiting" and "topilmadi" in r["text"] and ms.orders == []


def test_shipment_failure_does_not_duplicate_customer_order(ms, monkeypatch):
    run(xl.process(order()))
    calls = {"n": 0}
    real = ms.create_shipment

    async def flaky(order_id, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise api.MoySkladError("MoySklad band")
        return await real(order_id, **kw)
    monkeypatch.setattr(autoship, "create_shipment", flaky)
    assert run(xl.process(order()))["status"] == "error" and len(ms.orders) == 1
    assert database.excel_get("000000413188")["status"] == "order"
    r = run(xl.process(order()))
    assert r["status"] == "done" and len(ms.orders) == 1                                  # zakaz qayta yaratilmadi


def test_existing_demand_is_not_an_error(ms, monkeypatch):
    run(xl.process(order()))

    async def skip(order_id, **kw):
        raise autoship.ShippingSkip("has_demand")
    monkeypatch.setattr(autoship, "create_shipment", skip)
    assert run(xl.process(order()))["status"] == "done"


def test_counterparty_matching(ms):
    ms.agents += [{"id": "a1", "name": "Теген 13 Наманган", "meta": {"href": "x/a1"}}]
    assert run(xl.find_counterparty("13 Наманган"))["id"] == "a1"                         # nomi do'kon nomini o'z ichiga olgan yagona nomzod
    ms.agents += [{"id": "a2", "name": "13 наманган", "meta": {"href": "x/a2"}}]
    assert run(xl.find_counterparty("13 Наманган"))["id"] == "a2"                         # aniq mos (harf katta-kichikligi farqsiz) ustun
    ms.agents += [{"id": "a3", "name": "13 НАМАНГАН", "meta": {"href": "x/a3"}}]
    with pytest.raises(xl.ExcelError, match="2 ta"):
        run(xl.find_counterparty("13 Наманган"))


def test_org_from_supplier_and_fallback(ms, monkeypatch):
    assert run(xl.pick_org("UNIGEL BIZNES OOO птичье молоко"))["id"] == "O1"
    assert run(xl.pick_org("Boshqa nom"))["id"] == "O1"                                   # EXCEL_ORG_KEYWORDS=unigel
    monkeypatch.setattr(config, "EXCEL_ORG_KEYWORDS", ["yo'q"])
    with pytest.raises(autoship.ShippingError, match="aniqlanmadi"):
        run(xl.pick_org("Boshqa nom"))


def test_product_lookup_falls_back_to_article_then_name(ms):
    ms.product_rows["p1"].update(barcodes=[], article="30559")
    line = {"sku": "30559_", "name": "X", "barcode": "4780069920100", "qty": 1, "unit": "шт", "price": 0}

    async def search(q, limit=5):
        return [ms.product_rows["p1"]] if q in ("30559", "4780069920100") else []
    with patch.object(api, "search_products", search):
        assert run(xl.find_product(line, {}))["id"] == "p1"                               # shtrix-kod yo'q — artikul bo'yicha
    with patch.object(api, "search_products", lambda q, limit=5: asyncio.sleep(0, result=[ms.product_rows["p1"], {**ms.product_rows["p1"], "id": "dup"}])):
        with pytest.raises(xl.ExcelError, match="2 ta"):
            run(xl.find_product(line, {}))                                                # ikkita bir xil — taxmin qilinmaydi
