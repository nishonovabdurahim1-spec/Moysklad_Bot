"""Avto-otgruzka, zakazlar va mijozlar statistikasi testlari uchun soxta MoySklad."""
import os
import sys
import tempfile
import types

# Testlar alohida (pytest'siz, aiohttp'siz) ham ishlashi uchun — conftest bo'lsa, bular o'zgarmaydi
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "ship_test.db"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import aiohttp  # noqa: F401
except ImportError:                                  # faqat aiohttp o'rnatilmagan muhitda
    _m = types.ModuleType("aiohttp")
    _m.ClientTimeout = lambda **kw: None
    _m.ClientSession = type("ClientSession", (), {})
    _m.TCPConnector = type("TCPConnector", (), {})
    _m.ClientError = type("ClientError", (Exception,), {})
    sys.modules["aiohttp"] = _m

import autoship  # noqa: E402
import customers  # noqa: E402
import database  # noqa: E402
import draft_store  # noqa: E402
import moysklad_api as api  # noqa: E402

BASE = "https://api.moysklad.ru/api/remap/1.2"


def meta(t, i):
    return {"href": f"{BASE}/entity/{t}/{i}", "type": t}


def make_order(agent="Магазин Бахор", state="Собран", **extra):
    o = {"meta": meta("customerorder", "ord1"), "id": "ord1", "name": "11784",
         "state": {"name": state}, "agent": {"name": agent, "meta": meta("counterparty", "c1")},
         "positions": {"meta": {"href": f"{BASE}/entity/customerorder/ord1/positions"}},
         "description": "", "vatEnabled": True, "vatIncluded": True}
    o.update(extra)
    return o


ROW = {"quantity": 1, "price": 1500000, "discount": 0, "vat": 12, "vatEnabled": True,
       "assortment": {"name": "Йогуртовое (Шарик)", "meta": meta("product", "p1")}}


def demand(name, total, applicable=True, state="Точка"):
    return {"id": "d" + name, "name": name, "sum": total, "applicable": applicable,
            "moment": "2026-11-22 15:41:00.000", "agent": {"name": "Аэропорт Duty Free"},
            "state": {"name": state}, "meta": meta("demand", "d" + name)}


class FakeMS:
    """MoySklad o'rnini bosuvchi soxta server: api._request ga qo'yiladi."""

    def __init__(self):
        self.order = make_order()
        self.rows = [dict(ROW)]
        self.list_rows = []            # /entity/customerorder (filtrsiz ro'yxat, ilova uchun)
        self.demand_rows = []
        self.demand_positions = []     # /entity/demand/{id}/positions (otgruzka pozitsiyalari)
        self.agent_name = "Магазин Бахор"
        self.pay_type = "customentity"
        self.puts, self.posts, self.calls = [], [], []
        self.params = {}
        # mijozlar statistikasi uchun
        self.stat_orders = []          # sahifalab beriladigan buyurtmalar
        self.stat_size = None          # meta.size ni majburan o'zgartirish (testlar uchun)
        self.counterparties = []

    async def __call__(self, method, path, *, params=None, json_body=None):
        p = path.replace(BASE, "")
        self.calls.append((method, p, params))
        self.params[(method, p)] = params
        states = {"states": [{"name": "Новый", "meta": {"href": "st/new"}},
                             {"name": "Подтвержден", "meta": {"href": "st/conf"}},
                             {"name": "Собран", "meta": {"href": "st/sobran"}},
                             {"name": "Отменен", "meta": {"href": "st/cancel"}},
                             {"name": "Договор", "meta": {"href": "st/dog"}}]}
        if method == "PUT" and p.startswith("/entity/customerorder/"):
            self.puts.append((p, json_body)); return {}
        if method == "POST" and p == "/entity/customerorder":
            self.posts.append(json_body); return {"id": "new1", "name": "11800"}
        if method == "POST" and p == "/entity/demand":
            self.posts.append(json_body); return {"id": "d1", "name": "18813"}
        if method == "GET" and p == "/entity/customerorder/metadata":
            return states
        if method == "GET" and p == "/entity/customerorder":
            if params and "offset" in params:                      # mijozlar statistikasi
                off, lim = params["offset"], params["limit"]
                size = self.stat_size if self.stat_size is not None else len(self.stat_orders)
                return {"meta": {"size": size}, "rows": self.stat_orders[off:off + lim]}
            return {"rows": self.list_rows}
        if method == "GET" and p == "/entity/counterparty":
            return {"meta": {"size": len(self.counterparties)}, "rows": self.counterparties}
        if method == "GET" and p.startswith("/entity/counterparty/"):
            return {"name": self.agent_name, "phone": "+998 90 111 22 33",
                    "meta": meta("counterparty", p.rsplit("/", 1)[-1])}
        if method == "GET" and p.startswith("/entity/customerorder/") and p.endswith("/positions"):
            return {"rows": self.rows}
        if method == "GET" and p.startswith("/entity/customerorder/"):
            return self.order
        if method == "GET" and p == "/entity/demand":
            return {"rows": self.demand_rows}
        if method == "GET" and p == "/entity/organization":
            return {"rows": [
                {"name": 'ЧП "HASANOV GOODS"', "meta": meta("organization", "o1")},
                {"name": 'ООО "UNIGEL BIZNES"', "meta": meta("organization", "o2")},
                {"name": "Boshqa MCHJ", "meta": meta("organization", "o3")}]}
        if method == "GET" and p.startswith("/entity/organization/") and p.endswith("/accounts"):
            return {"rows": [{"isDefault": True, "meta": {"href": f"acc-{p.split('/')[-2]}"}}]}
        if method == "GET" and p == "/entity/store":
            return {"rows": [{"name": "Green life Склад", "meta": meta("store", "s1")},
                             {"name": "Сергили Склад", "meta": meta("store", "s2")}]}
        if method == "GET" and p == "/entity/demand/metadata":
            return {"states": [{"name": "Оплачено", "meta": {"href": "x/st1"}},
                               {"name": "Точка", "meta": {"href": "x/st2"}},
                               {"name": "Договор", "meta": {"href": "x/st3"}}]}
        if method == "GET" and p == "/entity/demand/metadata/attributes":
            attr = {"name": "Тип оплаты", "type": self.pay_type, "required": True, "meta": {"href": "x/attr1"}}
            if self.pay_type == "customentity":
                attr["customEntityMeta"] = {"href": f"{BASE}/context/companysettings/metadata/customEntities/ce1"}
            return {"rows": [attr]}
        if method == "GET" and p == "/entity/customentity/ce1":
            return {"rows": [{"id": "e1", "name": "Наличные", "meta": {"href": "x/e1"}},
                             {"id": "e2", "name": "Без оплаты", "meta": {"href": "x/e2"}},
                             {"id": "e3", "name": "Перечисление", "meta": {"href": "x/e3"}}]}
        if p.startswith("/entity/demand/") and not p.startswith("/entity/demand/metadata"):
            if method == "PUT":
                self.puts.append((p, json_body)); return {}
            if method == "GET" and p.endswith("/positions"):
                return {"rows": self.demand_positions}
            if method == "GET":
                return {"name": "18813", "meta": meta("demand", p.rsplit("/", 1)[-1])}
        raise AssertionError(f"kutilmagan so'rov: {method} {p}")


def install(fake: FakeMS):
    """Soxta serverni ulaydi va keshlarni tozalaydi. Qaytgan funksiya asl holatni tiklaydi
    (testda `self.addCleanup(install(fake))` — boshqa testlarga ta'sir qilmasligi uchun)."""
    original, original_now = api._request, customers.now_msk
    api._request = fake
    autoship.clear_cache()
    customers.clear_cache()
    draft_store.clear_caches()
    database.init_db()
    with database._conn() as c:
        c.execute("DELETE FROM ship_orders")

    def restore() -> None:
        api._request = original
        customers.now_msk = original_now
        autoship.clear_cache()
        customers.clear_cache()
        draft_store.clear_caches()
    return restore
