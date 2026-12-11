"""Qarzdorlikni yopish: otgruzkalar, taqsimlash, to'lov hujjati (operations bilan), tekshiruv va chat oqimi."""
import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import config
import database
import debts
import moysklad_api as api
from handlers import qarz

BASE = "https://api.moysklad.ru/api/remap/1.2"
AGENT = {"id": "c1", "name": "Кокон Навои", "meta": {"href": f"{BASE}/entity/counterparty/c1", "type": "counterparty"}}
ORG1 = {"href": f"{BASE}/entity/organization/o1"}
ORG2 = {"href": f"{BASE}/entity/organization/o2"}


def dem(i, day, total, paid=0, org=ORG1):
    return {"id": f"d{i}", "name": str(19000 + i), "moment": f"{day} 10:00:00.000", "sum": total * 100, "payedSum": paid * 100,
            "applicable": True, "organization": {"meta": org}, "meta": {"href": f"{BASE}/entity/demand/d{i}", "type": "demand"}}


class FakeMS:
    def __init__(self, demands):
        self.d = {x["id"]: dict(x) for x in demands}
        self.posts, self.pay_works = [], True

    async def __call__(self, method, path, *, params=None, json_body=None):
        p = path.replace(BASE, "")
        if method == "GET" and p == "/entity/demand":
            assert "agent=" in params["filter"] and "applicable=true" in params["filter"]
            return {"rows": list(self.d.values())}
        if method == "GET" and p.startswith("/entity/demand/"):
            return dict(self.d[p.rsplit("/", 1)[-1]])
        if method == "POST" and p in ("/entity/cashin", "/entity/paymentin"):
            self.posts.append((p, json_body))
            if self.pay_works:                                           # MoySklad operations bo'yicha payedSum ni oshiradi
                for op in json_body["operations"]:
                    x = self.d[op["meta"]["href"].rsplit("/", 1)[-1]]
                    x["payedSum"] += op["linkedSum"]
            return {"id": f"pay{len(self.posts)}", "name": f"0000{len(self.posts)}"}
        raise AssertionError(f"kutilmagan: {method} {p}")


@pytest.fixture
def ms(monkeypatch):
    monkeypatch.setattr(debts, "today", lambda: date(2026, 12, 10))
    f = FakeMS([dem(1, "2026-06-01", 1000), dem(2, "2026-10-20", 2000, paid=500), dem(3, "2026-11-25", 3000), dem(4, "2026-12-05", 4000, paid=4000),
                dem(5, "2026-12-08", 500, org=ORG2)])
    monkeypatch.setattr(api, "_request", f)
    return f


def test_unpaid_only_and_age_buckets(ms):
    dems = asyncio.run(debts.unpaid_demands("c1"))
    assert [d["name"] for d in dems] == ["19001", "19002", "19003", "19005"]           # to'liq to'langan (19004) yo'q
    assert [d["due"] for d in dems] == [100000, 150000, 300000, 50000]                 # qisman to'langan: 2000-500
    assert debts.age_summary(dems) == [("0–30 kun", 2, 350000), ("31–90 kun", 1, 150000), ("181–365 kun", 1, 100000)]


def test_select_recent_and_allocate(ms):
    dems = asyncio.run(debts.unpaid_demands("c1"))
    assert [d["name"] for d, _ in debts.select_recent(dems, 1)] == ["19003", "19005"]
    assert [d["name"] for d, _ in debts.select_recent(dems, 3)] == ["19002", "19003", "19005"]
    assert len(debts.select_recent(dems, None)) == 4
    alloc = debts.allocate(dems, 220000)                                              # 1000 + 1200 so'm
    assert [(d["name"], p) for d, p in alloc] == [("19001", 100000), ("19002", 120000)]   # oxirgisi qisman


def test_pay_builds_linked_payment_per_organization_and_verifies(ms):
    dems = asyncio.run(debts.unpaid_demands("c1"))
    res = asyncio.run(debts.pay(AGENT, debts.allocate(dems, 220000) + [(dems[3], 50000)], "cashin", live=True))
    assert res["paid"] == 270000 and res["unverified"] == [] and res["live"]
    assert len(ms.posts) == 2                                                          # ikki tashkilot — ikki hujjat
    path, body = ms.posts[0]
    assert path == "/entity/cashin" and body["organization"]["meta"] == ORG1 and body["agent"]["meta"] == AGENT["meta"]
    assert body["sum"] == 220000 and body["applicable"] is True
    assert [(o["meta"]["href"].rsplit("/", 1)[-1], o["linkedSum"]) for o in body["operations"]] == [("d1", 100000), ("d2", 120000)]
    assert ms.posts[1][1]["organization"]["meta"] == ORG2 and ms.posts[1][1]["sum"] == 50000
    assert ms.d["d2"]["payedSum"] == 50000 + 120000                                    # qisman to'lov qo'shildi


def test_already_paid_elsewhere_is_skipped_not_double_paid(ms):
    dems = asyncio.run(debts.unpaid_demands("c1"))
    ms.d["d1"]["payedSum"] = 100000                                                    # shu orada boshqa joyda yopilgan
    res = asyncio.run(debts.pay(AGENT, [(dems[0], 100000), (dems[2], 300000)], "cashin", live=True))
    assert res["skipped"] == ["19001"] and res["paid"] == 300000
    assert [o["linkedSum"] for o in ms.posts[0][1]["operations"]] == [300000]


def test_unlinked_payment_is_detected(ms):
    ms.pay_works = False                                                               # hujjat yaratildi, lekin otgruzkaga bog'lanmadi
    dems = asyncio.run(debts.unpaid_demands("c1"))
    res = asyncio.run(debts.pay(AGENT, [(dems[2], 300000)], "cashin", live=True))
    assert res["unverified"] == ["19003"]


def test_dry_run_creates_nothing(ms):
    dems = asyncio.run(debts.unpaid_demands("c1"))
    res = asyncio.run(debts.pay(AGENT, [(dems[0], 100000)], "cashin", live=False))
    assert res["live"] is False and res["planned"] == 1 and ms.posts == []


def test_bank_type_and_unknown_type(ms):
    dems = asyncio.run(debts.unpaid_demands("c1"))
    asyncio.run(debts.pay(AGENT, [(dems[0], 100000)], "paymentin", live=True))
    assert ms.posts[0][0] == "/entity/paymentin"
    with pytest.raises(debts.DebtError):
        asyncio.run(debts.pay(AGENT, [(dems[0], 1)], "cashout", live=True))


def test_parse_amount():
    assert qarz.parse_amount("5000000") == 500000000
    assert qarz.parse_amount("5 000 000") == 500000000
    assert qarz.parse_amount("2,5 млн") == 250000000
    assert qarz.parse_amount("5 mln") == 500000000
    assert qarz.parse_amount("300 ming") == 30000000
    assert qarz.parse_amount("hech narsa") is None and qarz.parse_amount("0") is None


# ---------------- chat oqimi ----------------
def msg(text=None, uid=1):
    return SimpleNamespace(from_user=SimpleNamespace(id=uid, full_name="Admin"), answer=AsyncMock(), text=text)


def cb(data, uid=1):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid, full_name="Admin"), answer=AsyncMock(),
                           message=SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock()))


def btns(m):
    return [b.callback_data for row in m.answer.await_args.kwargs["reply_markup"].inline_keyboard for b in row]


@pytest.fixture
def chat(ms, monkeypatch):
    qarz._Q.clear(); qarz._QA.clear()

    async def sc(q, limit=5):
        return [{"id": "c1", "name": "Кокон Навои", "meta": AGENT["meta"]}] if "навои" in q.lower() else []
    monkeypatch.setattr(api, "search_counterparty", sc)
    return ms


def test_chat_flow_period_close(chat):
    m = msg()
    asyncio.run(qarz._start(m, 1, "Навои"))
    text = m.answer.await_args.args[0]
    assert "Кокон Навои" in text and "4 ta" in text and "31–90 kun" in text
    sid = next(iter(qarz._Q))
    c = cb(f"qm:{sid}:3")                                                              # so'nggi 3 oy
    asyncio.run(qarz.cb_mode(c))
    text = c.message.edit_text.await_args.args[0]
    assert "3 ta nakladnoy" in text and "№19001" not in text and "№19003" in text
    p = cb(f"qp:{sid}:cashin")
    asyncio.run(qarz.cb_pay(p))
    assert "Qarz yopildi" in p.message.edit_text.await_args.args[0]
    assert len(chat.posts) == 2 and chat.posts[0][0] == "/entity/cashin"
    p2 = cb(f"qp:{sid}:cashin")                                                        # ikkinchi bosish — hech narsa yaratmaydi
    asyncio.run(qarz.cb_pay(p2))
    assert len(chat.posts) == 2


def test_chat_amount_flow_and_cancel(chat):
    asyncio.run(qarz._start(msg(), 1))
    asyncio.run(qarz.on_text(msg("Навои")))
    sid = next(iter(qarz._Q))
    asyncio.run(qarz.cb_amount(cb(f"qs:{sid}")))
    too_big = msg("99 mln")
    asyncio.run(qarz.on_text(too_big))
    assert "katta" in too_big.answer.await_args.args[0]
    ok = msg("2200")                                                                   # 2 200 so'm = 1 000 + 1 200
    asyncio.run(qarz.on_text(ok))
    text = ok.answer.await_args.args[0]
    assert "qisman" in text and "2 ta nakladnoy" in text and "2 200" in text
    asyncio.run(qarz.cb_cancel(cb(f"qx:{sid}")))
    assert sid not in qarz._Q


def test_chat_pick_list_and_toggle(chat):
    asyncio.run(qarz._start(msg(), 1, "Навои"))
    sid = next(iter(qarz._Q))
    asyncio.run(qarz.cb_toggle(cb(f"qt:{sid}:2")))
    c = cb(f"ql:{sid}:0")
    asyncio.run(qarz.cb_list(c))
    assert "☑️ №19003" in str(c.message.edit_text.await_args.args[0]) or "Tanlanganlarni yopish (1 ta" in str(c.message.edit_text.await_args.kwargs["reply_markup"])
    k = cb(f"qk:{sid}")
    asyncio.run(qarz.cb_selected(k))
    assert "1 ta nakladnoy" in k.message.edit_text.await_args.args[0] and "3 000" in k.message.edit_text.await_args.args[0]


def test_sinov_mode_creates_nothing(chat, monkeypatch):
    monkeypatch.setattr(config, "DEBT_LIVE", False)
    asyncio.run(qarz._start(msg(), 1, "Навои"))
    sid = next(iter(qarz._Q))
    asyncio.run(qarz.cb_mode(cb(f"qm:{sid}:all")))
    p = cb(f"qp:{sid}:cashin")
    asyncio.run(qarz.cb_pay(p))
    assert chat.posts == [] and "Sinov" in p.message.answer.await_args.args[0] and "DEBT_LIVE=1" in p.message.answer.await_args.args[0]


def test_other_user_and_stale_session_rejected(chat):
    asyncio.run(qarz._start(msg(), 1, "Навои"))
    sid = next(iter(qarz._Q))
    c = cb(f"qm:{sid}:all", uid=2)
    asyncio.run(qarz.cb_mode(c))
    assert c.answer.await_args.kwargs.get("show_alert") is True
    no = msg()
    asyncio.run(qarz._start(no, 1, "yo'q-bunaqa"))
    assert "topilmadi" in no.answer.await_args.args[0]
