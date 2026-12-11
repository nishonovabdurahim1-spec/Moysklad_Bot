"""Quti nisbati (izoh), /quti, muddati o'tgan qarzdorlar eslatmasi, qarzni sinab ko'rish, viloyat matnini tahrirlash."""
import asyncio
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import comment_ai
import comment_items
import config
import database
import debt_report
import debts
import moysklad_api as api
from handlers import qarz, quti, viloyat_chat as vc

BASE = "https://api.moysklad.ru/api/remap/1.2"


def prod(pid, uom="шт", packs=None):
    p = {"id": pid, "name": f"Тов {pid}", "meta": {"href": f"{BASE}/entity/product/{pid}", "type": "product"},
         "salePrices": [{"value": 1000000, "priceType": {"name": "Розница"}}]}
    if packs is not None:
        p["packs"] = packs
    return p


def resolve_box(monkeypatch, product, uom, learned=None, uoms=None):
    async def match_line(item):
        return {**item, "status": "ok", "matches": [{"id": product["id"], "name": product["name"], "uom": uom, "score": .95}]}

    async def req(method, path, **kw):
        return product
    import abarot

    async def fake_uoms():
        return uoms or {}
    monkeypatch.setattr(comment_items, "match_line", match_line)
    monkeypatch.setattr(api, "_request", req)
    monkeypatch.setattr(abarot, "_uoms", fake_uoms)
    if learned:
        database.box_size_set(product["id"], product["name"], learned)
    return asyncio.run(comment_ai.resolve([{"name": "x", "quantity": 3.0, "unit": "quti"}], [], None))


def test_box_when_product_is_counted_in_boxes(monkeypatch):
    r = resolve_box(monkeypatch, prod("b1"), "Коробка")
    assert r["positions"][0]["quantity"] == 3 and r["skipped"] == []                   # tovar o'zi quti hisobida


def test_box_from_moysklad_packs(monkeypatch):
    pk = [{"quantity": 12, "uom": {"meta": {"href": f"{BASE}/entity/uom/u9"}}}]
    r = resolve_box(monkeypatch, prod("b2", packs=pk), "шт", uoms={"u9": "Коробка"})
    assert r["positions"][0]["quantity"] == 36 and "= 36" in r["added"][0]


def test_box_from_learned_ratio_and_unknown(monkeypatch):
    r = resolve_box(monkeypatch, prod("b3"), "шт", learned=24)
    assert r["positions"][0]["quantity"] == 72
    r = resolve_box(monkeypatch, prod("b4"), "шт")
    assert r["positions"] == [] and "/quti" in r["skipped"][0]


# ---------------- /quti ----------------
def msg(text=None, uid=1):
    return SimpleNamespace(from_user=SimpleNamespace(id=uid, full_name="Admin"), answer=AsyncMock(), text=text)


def cb(data, uid=1):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid, full_name="Admin"), answer=AsyncMock(),
                           message=SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock()))


def cmd(args):
    return SimpleNamespace(args=args)


def test_quti_command_teaches_and_lists(monkeypatch):
    async def ok(item):
        return {**item, "status": "ok", "matches": [{"id": "pq", "name": "Фанта 1.5л", "uom": "шт", "score": .9}]}
    monkeypatch.setattr(comment_items, "match_line", ok)
    m = msg()
    asyncio.run(quti.cmd_quti(m, cmd("Фанта 1.5 = 12")))
    assert database.box_size_get("pq") == 12 and "Eslab qoldim" in m.answer.await_args.args[0]
    lst = msg()
    asyncio.run(quti.cmd_quti(lst, cmd("")))
    assert "Фанта 1.5л" in lst.answer.await_args.args[0]
    bad = msg()
    asyncio.run(quti.cmd_quti(bad, cmd("Фанта 12")))
    assert "Shunday yozing" in bad.answer.await_args.args[0]


def test_quti_command_asks_when_unsure(monkeypatch):
    async def maybe(item):
        return {**item, "status": "maybe", "matches": [{"id": "a", "name": "Спрайт 1л", "uom": "шт", "score": .7}, {"id": "b", "name": "Спрайт 2л", "uom": "шт", "score": .65}]}
    monkeypatch.setattr(comment_items, "match_line", maybe)
    asyncio.run(quti.cmd_quti(msg(), cmd("Спрайт = 6")))
    c = cb("bq:1")
    asyncio.run(quti.cb_pick(c))
    assert database.box_size_get("b") == 6


# ---------------- muddati o'tgan qarzdorlar ----------------
def test_overdue_groups_by_agent_and_formats(monkeypatch):
    monkeypatch.setattr(debts, "today", lambda: date(2026, 12, 10))
    ag = lambda i: {"meta": {"href": f"{BASE}/entity/counterparty/{i}"}}
    rows = [{"sum": 100000, "payedSum": 0, "moment": "2026-09-01 10:00:00.000", "agent": ag("c1")},
            {"sum": 200000, "payedSum": 50000, "moment": "2026-10-01 10:00:00.000", "agent": ag("c1")},
            {"sum": 900000, "payedSum": 900000, "moment": "2026-10-02 10:00:00.000", "agent": ag("c2")},      # to'langan
            {"sum": 300000, "payedSum": 0, "moment": "2026-10-03 10:00:00.000", "agent": ag("c3")}]
    seen = {}

    async def req(method, path, params=None, json_body=None):
        if path.endswith("/entity/demand"):
            seen["filter"] = params["filter"]
            return {"rows": rows}
        return {"name": {"c1": "Кокон Навои", "c3": "Бахор"}[path.rsplit("/", 1)[-1]]}
    monkeypatch.setattr(api, "_request", req)
    rep = asyncio.run(debt_report.overdue(30))
    assert [(a["name"], a["due"], a["n"]) for a in rep["agents"]] == [("Кокон Навои", 250000, 2), ("Бахор", 300000, 1)][::-1] or \
        [(a["name"], a["due"], a["n"]) for a in rep["agents"]] == [("Бахор", 300000, 1), ("Кокон Навои", 250000, 2)]
    assert rep["total"] == 550000 and "moment<2026-11-09" in seen["filter"] and "applicable=true" in seen["filter"]
    text = debt_report.format_report(rep)
    assert "Бахор" in text and "Кокон Навои" in text and "eng eskisi 100 kun" in text and "5 500" in text
    assert [b.callback_data for row in debt_report.kb(rep).inline_keyboard for b in row] == ["qd:c3", "qd:c1"]
    assert "yo'q" in debt_report.format_report({"agents": [], "total": 0, "days": 30})


def test_next_run_weekly_schedule(monkeypatch):
    monkeypatch.setattr(config, "DEBT_REMIND", "mon 09:00")
    tz = debt_report.TASHKENT
    assert debt_report.next_run(datetime(2026, 12, 10, 12, 0, tzinfo=tz)) == datetime(2026, 12, 14, 9, 0, tzinfo=tz)       # chorshanba -> keyingi dushanba
    assert debt_report.next_run(datetime(2026, 12, 14, 8, 0, tzinfo=tz)) == datetime(2026, 12, 14, 9, 0, tzinfo=tz)       # dushanba, hali erta
    assert debt_report.next_run(datetime(2026, 12, 14, 9, 30, tzinfo=tz)) == datetime(2026, 12, 21, 9, 0, tzinfo=tz)      # o'tib ketgan -> keyingi hafta
    monkeypatch.setattr(config, "DEBT_REMIND", "")
    assert debt_report.next_run() is None


def test_debtor_button_opens_agent_flow(monkeypatch):
    qarz._Q.clear(); qarz._QA.clear()

    async def req(method, path, **kw):
        if path == "/entity/counterparty/c1":
            return {"id": "c1", "name": "Кокон Навои", "meta": {"href": f"{BASE}/entity/counterparty/c1"}}
        return {"rows": []}
    monkeypatch.setattr(api, "_request", req)

    async def unpaid(agent_id):
        return [{"id": "d1", "name": "19001", "day": date(2026, 6, 1), "sum": 100000, "due": 100000}]
    monkeypatch.setattr(debts, "unpaid_demands", unpaid)
    c = cb("qd:c1")
    asyncio.run(qarz.cb_debtor(c))
    assert "Кокон Навои" in c.message.answer.await_args.args[0] and "1 ta" in c.message.answer.await_args.args[0]


def test_dry_button_never_creates_even_in_live_mode(monkeypatch):
    qarz._Q.clear(); qarz._QA.clear()
    monkeypatch.setattr(config, "DEBT_LIVE", True)
    seen = []

    async def pay(agent, alloc, doc, live=None):
        seen.append((doc, live))
        return {"docs": [], "paid": 100000, "skipped": [], "unverified": [], "live": False, "planned": 1}
    monkeypatch.setattr(debts, "pay", pay)
    d = {"id": "d1", "name": "19001", "day": date(2026, 6, 1), "sum": 100000, "due": 100000}
    qarz._Q["s1"] = {"user": 1, "created": 9e12, "agent": {"id": "c1", "name": "A", "meta": {}}, "dems": [d], "sel": set(), "alloc": [(d, 100000)],
                     "busy": False, "done": False, "sid": "s1", "cands": []}
    c = cb("qp:s1:dry")
    asyncio.run(qarz.cb_pay(c))
    assert seen == [("cashin", False)] and "hech narsa yaratilmadi" in c.message.answer.await_args.args[0]


# ---------------- viloyat: matnni tahrirlash ----------------
def test_viloyat_text_edit_reruns_with_corrected_text(monkeypatch):
    vc._SESS.clear(); vc._AWAIT.clear()
    seen = []

    async def preview(branch, text, picks=None, agent_id=None):
        seen.append(text)
        return {"agent": {"id": "c1", "name": "A"}, "agents": [], "lines": [], "total": 0}
    monkeypatch.setattr(vc.viloyat, "preview", preview)
    vc._SESS["s1"] = {"user": 1, "created": 9e12, "branch": "X", "branch0": "X", "date": None, "text": "ШАРИК 2\nКОФЕ 5", "picks": {"a": "b"},
                      "skipped": {"q"}, "agent_id": None, "learn": False, "note": "", "done": {}, "busy": False, "warnings": []}
    c = cb("ve:s1")
    asyncio.run(vc.cb_edit(c))
    assert "ШАРИК 2" in c.message.answer.await_args.args[0] and vc._AWAIT[1]["stage"] == "edit"
    m = msg("ШАРИК 24\nКОФЕ СОБОЙ 5")
    asyncio.run(vc.on_answer(m))
    assert seen[-1] == "ШАРИК 24\nКОФЕ СОБОЙ 5" and vc._SESS["s1"]["picks"] == {} and vc._SESS["s1"]["skipped"] == set()
