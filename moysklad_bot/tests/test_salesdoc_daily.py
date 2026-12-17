"""salesdoc_daily.py: Sales Doctor'da chiqib ketgan tovarlar -> kunlik MoySklad otgruzkasi."""
import asyncio
from datetime import date, datetime

import pytest

import config
import database
import moysklad_api as api
import salesdoc_api as sd
import salesdoc_daily as dd

ORGS = [{"id": "O1", "name": "UNIGEL BIZNES"}, {"id": "O2", "name": "HASANOV GOODS"}]
STORE = {"id": "S1", "name": "Green life"}
PRODUCTS = [
    {"id": "p1", "name": "Йогурт клубника 120г", "code": "000015", "article": None, "externalCode": None},
    {"id": "p2", "name": "Мороженое пломбир", "code": "", "article": "", "externalCode": ""},
    {"id": "p3", "name": "Шоколад", "code": "", "article": "", "externalCode": ""},
]


def line(name, qty, summa=0.0, code="", returned=0.0):
    return {"product": {"SD_id": "x", "code_1C": code, "name": name}, "quantity": qty, "summa": summa,
            "returned": returned}


def order(sid, status, lines, bonus=None, client="Do'kon"):
    return {"SD_id": sid, "status": status, "dateDocument": f"2026-12-17 10:{sid[-2:]}:00",
            "client": {"clientName": client}, "orderProducts": lines, "bonus": bonus or []}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "SALESDOC_DAILY_STATUSES", [2, 3, 4])
    monkeypatch.setattr(config, "SALESDOC_DAILY_ORG", "unigel")
    monkeypatch.setattr(config, "SALESDOC_DAILY_ORGS", "")
    monkeypatch.setattr(config, "SALESDOC_DAILY_AGENT", "Sales")
    monkeypatch.setattr(config, "SALESDOC_DAILY_STORE", "")
    monkeypatch.setattr(config, "SALESDOC_DAILY_FROM", "")
    monkeypatch.setattr(config, "SALESDOC_DAILY_DAYS", 7)
    monkeypatch.setattr(config, "SALESDOC_DAILY_STATE", "")
    import sqlite3
    import os
    with sqlite3.connect(os.environ["DB_PATH"]) as c:
        c.execute("DELETE FROM salesdoc_done")


def build(orders, done=(), products=PRODUCTS):
    return dd.build("2026-12-17", "2026-12-17", orders, set(done), products, ORGS, STORE)


# --- hisob ---

def test_sums_by_product_matches_code_then_name_and_skips_cancelled_and_new():
    orders = [
        order("d0_01", 2, [line("Yogurt strawberry", 10, 50000, code="000015")]),         # kod bo'yicha
        order("d0_02", 3, [line("Йогурт  клубника 120Г", 5, 30000), line("Мороженое пломбир", 2, 8000)]),
        order("d0_03", 5, [line("Шоколад", 100, 1)]),                                        # bekor
        order("d0_04", 1, [line("Шоколад", 100, 1)]),                                        # hali yangi
    ]
    p = build(orders)
    assert p.seen == 2 and p.order_count == 2 and not p.held
    g = p.groups[0]
    assert g.org["id"] == "O1" and g.store["id"] == "S1" and g.orders == ["d0_01", "d0_02"]
    assert g.lines["p1"]["qty"] == 15 and g.lines["p1"]["amount"] == 80000
    assert g.lines["p2"]["qty"] == 2


def test_returned_subtracted_bonus_counted_without_money():
    o = order("d0_01", 3, [line("Шоколад", 10, 1000, returned=3)], bonus=[line("Шоколад", 2, 0)])
    g = build([o]).groups[0]
    assert g.lines["p3"]["qty"] == 9
    assert g.lines["p3"]["amount"] == pytest.approx(700)      # 7 ta × 100 (bonus — narxsiz)


def test_already_done_orders_not_counted_again():
    orders = [order("d0_01", 2, [line("Шоколад", 1, 10)]), order("d0_02", 2, [line("Шоколад", 4, 40)])]
    p = build(orders, done={"d0_01"})
    assert p.already == 1 and p.groups[0].orders == ["d0_02"] and p.groups[0].lines["p3"]["qty"] == 4


def test_unmatched_product_holds_whole_order():
    orders = [order("d0_01", 2, [line("Шоколад", 1, 10), line("Номаълум товар", 3, 9)]),
              order("d0_02", 2, [line("Шоколад", 2, 20)])]
    p = build(orders)
    assert p.groups[0].orders == ["d0_02"] and p.groups[0].lines["p3"]["qty"] == 2
    assert len(p.held) == 1 and "Номаълум товар" in p.held[0] and "d0_01" in p.held[0]


def test_ambiguous_name_is_not_guessed():
    prods = PRODUCTS + [{"id": "p9", "name": "Шоколад", "code": "", "article": "", "externalCode": ""}]
    p = build([order("d0_01", 2, [line("Шоколад", 1, 10)])], products=prods)
    assert not p.groups and len(p.held) == 1


def test_org_rules_split_into_one_document_per_org(monkeypatch):
    monkeypatch.setattr(config, "SALESDOC_DAILY_ORGS", "мороженое=hasanov")
    p = build([order("d0_01", 2, [line("Шоколад", 1, 10), line("Мороженое пломбир", 2, 20)])])
    by_org = {g.org["id"]: g for g in p.groups}
    assert set(by_org) == {"O1", "O2"}
    assert list(by_org["O2"].lines) == ["p2"] and list(by_org["O1"].lines) == ["p3"]
    assert by_org["O1"].orders == by_org["O2"].orders == ["d0_01"]


def test_no_org_or_store_holds(monkeypatch):
    monkeypatch.setattr(config, "SALESDOC_DAILY_ORG", "")
    monkeypatch.setattr(config, "DEFAULT_ORGANIZATION_ID", "")
    p = build([order("d0_01", 2, [line("Шоколад", 1, 10)])])
    assert not p.groups and "tashkilot" in p.held[0]
    p = dd.build("2026-12-17", "2026-12-17", [order("d0_01", 2, [line("Шоколад", 1, 10)])], set(), PRODUCTS, ORGS, None)
    assert not p.groups and "ombor" in p.held[0]


def test_default_store_choice(monkeypatch):
    stores = [{"id": "S1", "name": "Green life"}, {"id": "S2", "name": "Новый цех"}]
    assert dd.default_store(stores) is None                     # ikkita — tanlanmaydi
    monkeypatch.setattr(config, "SALESDOC_DAILY_STORE", "green")
    assert dd.default_store(stores)["id"] == "S1"


def test_window_never_goes_before_start(monkeypatch):
    assert dd.window(date(2026, 12, 17)) == ("2026-12-17", "2026-12-17")          # boshlanmagan — faqat bugun
    database.vil_meta_set(dd.META_FROM, "2026-12-12")
    assert dd.window(date(2026, 12, 17)) == ("2026-12-12", "2026-12-17")
    monkeypatch.setattr(config, "SALESDOC_DAILY_DAYS", 3)
    assert dd.window(date(2026, 12, 17)) == ("2026-12-15", "2026-12-17")
    monkeypatch.setattr(config, "SALESDOC_DAILY_FROM", "2026-12-16")
    assert dd.window(date(2026, 12, 17)) == ("2026-12-16", "2026-12-17")


def test_next_run():
    t = dd.next_run(datetime(2026, 12, 17, 10, 0, tzinfo=dd.TASHKENT))
    assert (t.day, t.hour, t.minute) == (17, 23, 30)
    t = dd.next_run(datetime(2026, 12, 17, 23, 45, tzinfo=dd.TASHKENT))
    assert (t.day, t.hour) == (18, 23)


def test_format_plan_lists_held_and_problem():
    p = build([order("d0_01", 2, [line("Шоколад", 3, 30)]), order("d0_02", 2, [line("Нет", 1, 1)])])
    p.problem = "Kontragent topilmadi"
    txt = dd.format_plan(p)
    assert "Шоколад — <b>3</b>" in txt and "Keyinga qoldi" in txt and "Yozib bo'lmaydi" in txt


# --- yozish ---

@pytest.fixture
def ms(monkeypatch):
    calls = {"create": [], "existing": None, "fail": None}

    async def create_document(doc_type, org_id, store_id, items, agent_id=None, description="", attributes=None,
                              moment=None, state_meta=None, extra=None):
        calls["create"].append(dict(doc_type=doc_type, org=org_id, store=store_id, items=items, agent=agent_id,
                                    moment=moment, extra=extra, attributes=attributes))
        if calls["fail"]:
            raise calls["fail"]
        return {"name": f"0000{len(calls['create'])}"}

    async def existing(code):
        return calls["existing"]

    async def extras():
        return [{"meta": "pay"}], None

    monkeypatch.setattr(api, "create_document", create_document)
    monkeypatch.setattr(dd, "_existing", existing)
    monkeypatch.setattr(dd, "_extras", extras)
    return calls


def planned(orders):
    p = build(orders)
    p.agent = {"meta": {"href": "https://x/entity/counterparty/A1"}, "name": "Sales"}
    return p


def test_apply_creates_demand_and_marks_orders(ms):
    p = planned([order("d0_01", 2, [line("Шоколад", 3, 30)])])
    assert asyncio.run(dd.apply(p)) == ["00001"]
    c = ms["create"][0]
    assert c["doc_type"] == "demand" and c["org"] == "O1" and c["store"] == "S1" and c["agent"] == "A1"
    assert c["items"] == [{"product_id": "p3", "quantity": 3, "price": 10.0}]
    assert c["moment"] == "2026-12-17 21:00:00" and c["extra"]["externalCode"].startswith("salesdoc-2026-12-17-")
    assert c["attributes"] == [{"meta": "pay"}]
    assert database.salesdoc_done_ids(["d0_01"]) == {"d0_01"}
    assert database.vil_meta_get(dd.META_FROM) == "2026-12-17"
    # qayta ishga tushsa — o'sha buyurtma yana olinmaydi
    p2 = build([order("d0_01", 2, [line("Шоколад", 3, 30)])], done=database.salesdoc_done_ids(["d0_01"]))
    assert not p2.groups and p2.already == 1


def test_apply_failure_releases_orders(ms):
    ms["fail"] = api.MoySkladError("boom")
    p = planned([order("d0_01", 2, [line("Шоколад", 3, 30)])])
    with pytest.raises(api.MoySkladError):
        asyncio.run(dd.apply(p))
    assert database.salesdoc_done_ids(["d0_01"]) == set()


def test_apply_lost_response_but_document_exists_is_kept(ms, monkeypatch):
    ms["fail"] = api.MoySkladError("timeout")
    p = planned([order("d0_01", 2, [line("Шоколад", 3, 30)])])

    async def existing(code):          # birinchi tekshiruvda yo'q, xatodan keyin — bor
        existing.n += 1
        return None if existing.n == 1 else {"name": "00077"}
    existing.n = 0
    monkeypatch.setattr(dd, "_existing", existing)
    assert asyncio.run(dd.apply(p)) == ["00077"]
    assert database.salesdoc_done_ids(["d0_01"]) == {"d0_01"}


def test_apply_refuses_without_agent(ms):
    p = build([order("d0_01", 2, [line("Шоколад", 3, 30)])])
    p.problem = "Kontragent nomi berilmagan"
    with pytest.raises(dd.DailyError):
        asyncio.run(dd.apply(p))
    assert ms["create"] == []


def test_claimed_elsewhere_is_not_written_twice(ms):
    database.salesdoc_claim(["d0_01"], "2026-12-17")
    p = planned([order("d0_01", 2, [line("Шоколад", 3, 30)])])
    with pytest.raises(dd.DailyError):
        asyncio.run(dd.apply(p))
    assert ms["create"] == []


def test_preview_mode_never_writes(ms, monkeypatch):
    monkeypatch.setattr(config, "SALESDOC_DAILY_MODE", "preview")
    p = planned([order("d0_01", 2, [line("Шоколад", 3, 30)])])

    async def make_plan(day=None):
        return p
    monkeypatch.setattr(dd, "make_plan", make_plan)
    sent = []

    class Bot:
        async def send_message(self, chat, text, **kw):
            sent.append(text)
    asyncio.run(dd.run_once(Bot()))
    assert ms["create"] == [] and sent and "hech narsa yozilmadi" in sent[0]
    assert database.salesdoc_done_ids(["d0_01"]) == set()


# --- SalesDoc API ---

def test_get_orders_request_and_pages(monkeypatch):
    monkeypatch.setattr(config, "SALESDOC_URL", "mondo.salesdoc.io")
    monkeypatch.setattr(config, "SALESDOC_LOGIN", "bot")
    monkeypatch.setattr(config, "SALESDOC_PASSWORD", "x")
    sd.forget_token()
    bodies = []

    async def post(body):
        bodies.append(body)
        if body["method"] == "login":
            return {"status": True, "result": {"userId": "u", "token": "t"}}
        page = body["params"]["page"]
        return {"status": True, "result": {"order": [{"SD_id": f"o{page}"}]},
                "pagination": {"limit": 1, "total": 2, "page": page}}
    monkeypatch.setattr(sd, "_post", post)
    rows = asyncio.run(sd.get_orders("2026-12-15", "2026-12-17", [2, 3]))
    assert [r["SD_id"] for r in rows] == ["o1", "o2"]
    f = bodies[1]["params"]["filter"]
    assert f["status"] == [2, 3] and f["agent"] == "all" and f["period"]["date"] == {"from": "2026-12-15", "to": "2026-12-17"}
    sd.forget_token()


# --- /salesdoc_kun ---

class Msg:
    def __init__(self, text):
        self.text = text
        self.sent = []

    async def answer(self, text, **kw):
        self.sent.append(text)


def test_command_preview_only(monkeypatch):
    from handlers import salesdoc as h
    monkeypatch.setattr(sd, "configured", lambda: True)
    monkeypatch.setattr(config, "SALESDOC_DAILY_MODE", "off")
    got = {}

    async def make_plan(day=None):
        got["day"] = day
        return build([order("d0_01", 2, [line("Шоколад", 3, 30)])])

    async def boom(*a, **k):
        raise AssertionError("yozmasligi kerak")
    monkeypatch.setattr(dd, "make_plan", make_plan)
    monkeypatch.setattr(dd, "apply", boom)
    m = Msg("/salesdoc_kun 2026-12-16")
    asyncio.run(h.cmd_salesdoc_kun(m))
    assert got["day"] == date(2026, 12, 16) and "hech narsa yozilmadi" in m.sent[-1]
    m = Msg("/salesdoc_kun xyz")
    asyncio.run(h.cmd_salesdoc_kun(m))
    assert "Sana" in m.sent[-1]


def test_command_403_hint(monkeypatch):
    from handlers import salesdoc as h
    monkeypatch.setattr(sd, "configured", lambda: True)

    async def make_plan(day=None):
        raise sd.SalesDocError("HTTP 403", 403)
    monkeypatch.setattr(dd, "make_plan", make_plan)
    m = Msg("/salesdoc_kun")
    asyncio.run(h.cmd_salesdoc_kun(m))
    assert "getOrder" in m.sent[-1]
