"""«Точка» bosqichlari (tochka_close.py): hisobot, bo'lish, ortiqcha, taqsimlash, yopish, qaytarish va xavfsizlik."""
import copy
import itertools
import sqlite3
import os

import pytest

import config
import database
import moysklad_api as api
import tochka_close as tc
from handlers import tochka_bosqich as h

BASE = "https://api.moysklad.ru/api/remap/1.2"
ST_T = f"{BASE}/entity/demand/metadata/states/st-t"
ST_U = f"{BASE}/entity/demand/metadata/states/st-u"
ORG = f"{BASE}/entity/organization/o1"


def ag(i):
    return f"{BASE}/entity/counterparty/c{i}"


def dem(i, total, agent, moment, state=ST_T):
    return {"id": f"d{i}", "name": f"D{i}", "moment": moment, "sum": total * 100, "applicable": True,
            "agent": {"meta": {"href": ag(agent), "type": "counterparty"}}, "organization": {"meta": {"href": ORG, "type": "organization"}},
            "state": {"meta": {"href": state}}, "meta": {"href": f"{BASE}/entity/demand/d{i}", "type": "demand"}}


def pay(kind, i, total, agent, moment, ops=(), desc=""):
    return {"id": i, "name": i.upper(), "moment": moment, "sum": total * 100, "description": desc,
            "agent": {"meta": {"href": ag(agent), "type": "counterparty"}}, "organization": {"meta": {"href": ORG, "type": "organization"}},
            "meta": {"href": f"{BASE}/entity/{kind}/{i}", "type": kind},
            "operations": [{"meta": {"href": f"{BASE}/entity/demand/{d}", "type": "demand"}, "linkedSum": s * 100} for d, s in ops]}


class FakeMS:
    def __init__(self):
        self.agents = {1: ("Tochka A", ["свои"]), 2: ("Tochka B", ["свои"]), 3: ("Склад Мондо", ["свои"]), 4: ("Boshqa", [])}
        self.base = {ag(2): 2000}                                  # boshqa hujjatlar: c2 da +20 so'm переплата
        self.demands = {d["id"]: d for d in [
            dem(1, 100, 1, "2026-01-01 10:00:00.000"), dem(2, 50, 1, "2026-02-01 10:00:00.000"),
            dem(3, 80, 2, "2026-01-05 10:00:00.000"), dem(4, 50, 2, "2026-01-06 10:00:00.000"),
            dem(5, 50, 2, "2026-03-01 10:00:00.000"), dem(9, 70, 1, "2026-01-01 10:00:00.000", state=ST_U)]}
        self.docs = {"cashin": {}, "paymentin": {}}
        for p in [pay("cashin", "lump1", 130, 2, "2026-01-07 10:00:00.000", [("d3", 80), ("d4", 50)]),
                  pay("cashin", "x1", 50, 2, "2026-03-02 10:00:00.000", [("d5", 50)]),
                  pay("paymentin", "p1", 30, 1, "2026-01-10 10:00:00.000")]:
            self.docs[p["meta"]["type"]][p["id"]] = p
        self.ids = itertools.count(1)
        self.calls = []
        self.fail_post = None            # "error" -> MoySkladError, POST bajarilmaydi
        self.post_executes_then_fails = False

    def _payed(self, did):
        return sum(o["linkedSum"] for k in self.docs for p in self.docs[k].values() for o in p["operations"]
                   if o["meta"]["href"].endswith("/" + did))

    def _balance(self, href):
        b = self.base.get(href, 0)
        b += sum(p["sum"] for k in self.docs for p in self.docs[k].values() if p["agent"]["meta"]["href"] == href)
        b -= sum(d["sum"] for d in self.demands.values() if d["agent"]["meta"]["href"] == href and d["applicable"])
        return b

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]

    async def __call__(self, method, path, *, params=None, json_body=None, **kw):
        p = path.replace(BASE, "")
        self.calls.append((method, p, copy.deepcopy(json_body)))
        off, lim = (params or {}).get("offset", 0), (params or {}).get("limit", 1000)
        page = lambda rows: {"rows": rows[off:off + lim]}            # noqa: E731
        if method == "GET":
            if p == "/entity/demand/metadata":
                return {"states": [{"name": "Точка", "meta": {"href": ST_T}}, {"name": "Не оплачено", "meta": {"href": ST_U}}]}
            if p == "/entity/cashin/metadata":
                return {"states": [{"name": "Оплачено", "meta": {"href": f"{BASE}/entity/cashin/metadata/states/s1"}}]}
            if p == "/entity/counterparty":
                return page([{"name": n, "tags": t, "meta": {"href": ag(i)}} for i, (n, t) in self.agents.items()])
            if p == "/entity/organization":
                return page([{"name": "Org", "meta": {"href": ORG}}])
            if p == "/report/counterparty":
                return page([{"counterparty": {"meta": {"href": ag(i)}}, "balance": self._balance(ag(i))} for i in self.agents])
            if p == "/entity/demand":
                st = params["filter"].split("state=")[1].split(";")[0]
                rows = [{**d, "payedSum": self._payed(d["id"])} for d in self.demands.values() if d["state"]["meta"]["href"] == st]
                return page(copy.deepcopy(rows))
            if p in ("/entity/cashin", "/entity/paymentin"):
                return page(copy.deepcopy(list(self.docs[p.split("/")[2]].values())))
            kind, i = p.split("/")[2], p.split("/")[3]
            if i not in self.docs[kind]:
                raise api.MoySkladNotFound("yo'q")
            return copy.deepcopy(self.docs[kind][i])
        if method == "POST" and p == "/entity/cashin":
            if self.fail_post == "error":
                raise api.MoySkladError("MoySklad xatosi (412)")
            out = []
            for b in (json_body if isinstance(json_body, list) else [json_body]):
                i = f"n{next(self.ids)}"
                doc = {**copy.deepcopy(b), "id": i, "name": b.get("name") or f"N{i}", "meta": {"href": f"{BASE}/entity/cashin/{i}", "type": "cashin"}}
                doc.setdefault("description", "")
                self.docs["cashin"][i] = doc
                out.append(doc)
            if self.post_executes_then_fails:
                raise api.MoySkladError("MoySklad bilan aloqa o'rnatib bo'lmadi")
            return out if isinstance(json_body, list) else out[0]
        if method == "POST" and p == "/entity/cashin/delete":
            for m in json_body:
                self.docs["cashin"].pop(m["meta"]["href"].rsplit("/", 1)[-1], None)
            return []
        if method == "PUT":
            kind, i = p.split("/")[2], p.split("/")[3]
            self.docs[kind][i].update(copy.deepcopy(json_body))
            return copy.deepcopy(self.docs[kind][i])
        if method == "DELETE":
            kind, i = p.split("/")[2], p.split("/")[3]
            if i not in self.docs[kind]:
                raise api.MoySkladNotFound("yo'q")
            del self.docs[kind][i]
            return {}
        raise AssertionError(f"kutilmagan so'rov {method} {p}")


@pytest.fixture
def ms(monkeypatch):
    fake = FakeMS()
    monkeypatch.setattr(api, "_request", fake)
    monkeypatch.setattr(config, "DEBT_LIVE", True)
    monkeypatch.setattr(tc.asyncio, "sleep", _nosleep)
    with sqlite3.connect(os.environ["DB_PATH"]) as c:
        for t in ("tochka_pko", "tochka_actions", "tochka_backup"):
            c.execute(f"DELETE FROM {t}")
    return fake


async def _nosleep(*a, **k):
    return None


def _bot_pko(doc_id, step="yopish", demand="d5", agent=2, s=50):
    with sqlite3.connect(os.environ["DB_PATH"]) as c:
        c.execute("INSERT INTO tochka_pko (id, name, step, demand_id, demand_name, agent, sum, created_at) VALUES (?,?,?,?,?,?,?,0)",
                  (doc_id, doc_id.upper(), step, demand, "D5", ag(agent), s * 100))


async def _run(step, hammasini=False, live=True):
    D = await tc.load()
    plan = tc.step_plan(D, step, hammasini)
    R, plan2 = await tc.execute(step, dan=tc.DEFAULT_DAN, hammasini=hammasini, sig=plan["sig"], run_id="r1", user_id=1, live=live)
    return R, plan2


@pytest.mark.asyncio
async def test_hisobot_counts_and_files(ms):
    _bot_pko("x1")
    rep = tc.hisobot(await tc.load())
    s = rep["summary"]
    assert (s["lumps"], s["bolish_rows"]) == (1, 2)
    assert s["ortiqcha"] == 1 and s["ortiqcha_sum"] == 2000        # x1 50 -> 30
    assert s["taqsim"] == 1 and s["taqsim_sum"] == 3000            # p1 30 -> d1
    assert s["yopish"] == 2 and s["yopish_sum"] == 12000           # d1 70 + d2 50, «Не оплачено» d9 kirmaydi
    names = [n for n, _ in rep["files"]]
    assert "reja_yopish.csv" in names and "balanslar.csv" in names
    assert not ms.writes()                                         # hisobot hech narsa yozmaydi
    assert "4️⃣ Yopish: 2 ta" in tc.summary_text(s)


@pytest.mark.asyncio
async def test_yopish_one_pko_per_demand_no_comment_and_qaytarish(ms):
    del ms.docs["paymentin"]["p1"]                                 # qarz 150: ikkalasi to'liq
    R, _ = await _run("yopish")
    posts = [c for c in ms.writes() if c[0] == "POST"]
    bodies = posts[0][2]
    assert len(bodies) == 2 and all(len(b["operations"]) == 1 for b in bodies)
    assert all("description" not in b for b in bodies)            # izoh yozilmaydi
    assert sorted(b["sum"] for b in bodies) == [5000, 10000]
    assert len(R.created) == 2 and set(tc.bot_pkos().values()) == {"yopish"}
    # qaytarish faqat shularni o'chiradi (lump1, x1 qoladi)
    R2, plan = await _run("qaytarish")
    assert plan["count"] == 2 and len(R2.deleted) == 2
    assert set(ms.docs["cashin"]) == {"lump1", "x1"}
    assert tc.bot_pkos() == {}
    assert b"qaytarish" in tc.backups_json()


@pytest.mark.asyncio
async def test_yopish_capped_by_real_debt(ms):
    ms.base[ag(1)] = 16000                                         # c1 qarzi: 220 (d9 ham) - 30 - 160 = 30 so'm
    D = await tc.load()
    rows = tc.step_plan(D, "yopish")["items"]
    assert [(r["demand"]["id"], r["amt"]) for r in rows] == [("d1", 3000)]
    assert len(tc.step_plan(await tc.load(), "yopish", hammasini=True)["items"]) == 2


@pytest.mark.asyncio
async def test_changed_plan_does_nothing(ms):
    D = await tc.load()
    plan = tc.step_plan(D, "yopish")
    ms.demands["d2"]["sum"] = 6000                                 # reja ko'rsatilgandan keyin o'zgardi
    R, newplan = await tc.execute("yopish", dan=tc.DEFAULT_DAN, hammasini=False, sig=plan["sig"], run_id="r", user_id=1, live=True)
    assert R is None and newplan["sig"] != plan["sig"]
    assert not ms.writes()


@pytest.mark.asyncio
async def test_dry_run_writes_nothing(ms):
    R, plan = await _run("yopish", live=False)
    assert R.live is False and plan["count"] == 2 and not ms.writes()


@pytest.mark.asyncio
async def test_bolish_splits_and_backs_up(ms):
    R, _ = await _run("bolish")
    assert "lump1" not in ms.docs["cashin"] and R.deleted == ["LUMP1"]
    new = [d for i, d in ms.docs["cashin"].items() if i.startswith("n")]
    assert sorted((d["operations"][0]["meta"]["href"].rsplit("/", 1)[-1], d["sum"]) for d in new) == [("d3", 8000), ("d4", 5000)]
    assert all(not d.get("description") for d in new)
    assert all(d["moment"] == "2026-01-07 10:00:00" for d in new)  # katta ПКО sanasi saqlanadi
    assert set(tc.bot_pkos().values()) == {"bolish"}
    assert b"lump1" in tc.backups_json()


@pytest.mark.asyncio
async def test_bolish_post_fails_restores_lump(ms):
    ms.fail_post = "error"
    D = await tc.load()
    plan = tc.step_plan(D, "bolish")
    ms.fail_post = None
    calls = {"n": 0}
    orig = ms.__call__

    async def flaky(method, path, **kw):                          # bo'laklar POST'i xato, tiklash POST'i o'tadi
        if method == "POST" and path.endswith("/entity/cashin") and isinstance(kw.get("json_body"), list):
            calls["n"] += 1
            raise api.MoySkladError("MoySklad xatosi (412)")
        return await orig(method, path, **kw)
    import moysklad_api
    moysklad_api._request = flaky
    try:
        R, _ = await tc.execute("bolish", dan=tc.DEFAULT_DAN, hammasini=False, sig=plan["sig"], run_id="r", user_id=1, live=True)
    finally:
        moysklad_api._request = ms
    assert R.stopped and calls["n"] == 1                          # takrorlanmadi
    restored = [d for d in ms.docs["cashin"].values() if d.get("name") == "LUMP1"]
    assert len(restored) == 1 and restored[0]["sum"] == 13000
    assert any("tiklandi" in p for p in R.problems)


@pytest.mark.asyncio
async def test_post_unknown_result_is_reconciled_not_retried(ms):
    del ms.docs["paymentin"]["p1"]
    ms.post_executes_then_fails = True                             # MoySklad yaratdi, lekin javob kelmadi
    R, _ = await _run("yopish")
    assert len([c for c in ms.writes() if c[0] == "POST"]) == 1   # ikkinchi marta yuborilmadi
    assert len(R.created) == 2 and not R.problems                  # qayta o'qib topildi va bazaga yozildi
    assert len(tc.bot_pkos()) == 2


@pytest.mark.asyncio
async def test_ortiqcha_reduces_only_our_pko(ms):
    _bot_pko("x1")
    R, plan = await _run("ortiqcha")
    assert plan["deletes"] == 0 and R.changed == ["X1"]
    assert ms.docs["cashin"]["x1"]["sum"] == 3000 and ms.docs["cashin"]["x1"]["operations"][0]["linkedSum"] == 3000
    assert ms.docs["cashin"]["lump1"]["sum"] == 13000              # bot yaratmagan ПКОga tegilmadi


@pytest.mark.asyncio
async def test_ortiqcha_ignores_unmarked_and_mondo(ms):
    plan = tc.step_plan(await tc.load(), "ortiqcha")               # x1 bot bazasida ham, belgida ham yo'q
    assert plan["count"] == 0
    ms.docs["cashin"]["x1"]["description"] = "eski #tochka-yopish"  # eski skript belgisi taniladi
    assert tc.step_plan(await tc.load(), "ortiqcha")["count"] == 1
    ms.agents[2] = ("Склад Мондо", ["свои"])
    assert tc.step_plan(await tc.load(), "ortiqcha")["count"] == 0


@pytest.mark.asyncio
async def test_taqsimlash_appends_links(ms):
    R, plan = await _run("taqsimlash")
    ops = ms.docs["paymentin"]["p1"]["operations"]
    assert [(o["meta"]["href"].rsplit("/", 1)[-1], o["linkedSum"]) for o in ops] == [("d1", 3000)]
    assert plan["count"] == 1 and not [c for c in ms.writes() if c[0] == "POST"]


def test_args_parse():
    class C:
        def __init__(self, a):
            self.args = a
    assert h._args(C("2026-01-01 hammasi")) == ("2026-01-01", True, None)
    assert h._args(C(None)) == (tc.DEFAULT_DAN, False, None)
    assert h._args(C("abc"))[2]


def test_daily_toggle():
    tc.set_daily(False)
    assert not tc.daily_enabled()
    tc.set_daily(True)
    assert tc.daily_enabled() == bool(config.TOCHKA_CLOSE_REPORT_AT)
    database.vil_meta_set(tc.DAILY_KEY, "1")
