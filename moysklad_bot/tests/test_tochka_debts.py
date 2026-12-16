"""«Точка» holatidagi nakladnoylar qarzini bitta tugma bilan yopish: tanlash, guruhlash, to'lov, tekshiruv, qaytarish, chat oqimi."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import autoship
import config
import debts
import moysklad_api as api
import tochka_debts as td
from handlers import tochka_qarz as h

BASE = "https://api.moysklad.ru/api/remap/1.2"
ST_TOCHKA = f"{BASE}/entity/demand/metadata/states/st-t"
ST_UNPAID = f"{BASE}/entity/demand/metadata/states/st-u"
ORG1 = {"href": f"{BASE}/entity/organization/o1", "type": "organization"}
ORG2 = {"href": f"{BASE}/entity/organization/o2", "type": "organization"}
CH = {"href": f"{BASE}/entity/saleschannel/ch1", "type": "saleschannel"}


def ag(i):
    return {"href": f"{BASE}/entity/counterparty/c{i}", "type": "counterparty"}


def dem(i, total, paid=0, agent=1, org=ORG1, state=ST_TOCHKA, applicable=True, channel=None):
    d = {"id": f"d{i}", "name": f"{19000 + i}", "moment": "2026-06-12 07:52:00.000", "sum": total * 100,
         "payedSum": paid * 100, "applicable": applicable, "agent": {"meta": ag(agent)}, "organization": {"meta": org},
         "state": {"meta": {"href": state}}, "meta": {"href": f"{BASE}/entity/demand/d{i}", "type": "demand"}}
    if channel:
        d["salesChannel"] = {"meta": channel}
    return d


class FakeMS:
    def __init__(self, demands):
        self.d = {x["id"]: dict(x) for x in demands}
        self.posts, self.deleted, self.fail_post_at = [], [], None
        self.docs = {}

    async def __call__(self, method, path, *, params=None, json_body=None):
        p = path.replace(BASE, "")
        if method == "GET" and p == "/entity/demand":
            f = params["filter"]
            state = f.split("state=", 1)[1].split(";", 1)[0]
            assert "applicable=true" in f
            rows = [x for x in self.d.values() if x["state"]["meta"]["href"] == state and x["applicable"]]
            return {"rows": rows[params.get("offset", 0):params.get("offset", 0) + params["limit"]]}
        if method == "GET" and p.startswith("/entity/counterparty/"):
            return {"name": {"c1": "Алгоритм (Мондо)", "c2": "Чиланзар (Cono)"}[p.rsplit("/", 1)[-1]]}
        if method == "POST" and p == "/entity/cashin":
            if self.fail_post_at is not None and len(self.posts) == self.fail_post_at:
                raise api.MoySkladError("MoySklad xatosi (500).")
            self.posts.append(json_body)
            did = f"pay{len(self.posts)}"
            self.docs[did] = json_body
            for op in json_body["operations"]:
                self.d[op["meta"]["href"].rsplit("/", 1)[-1]]["payedSum"] += op["linkedSum"]
            return {"id": did, "name": f"0000{len(self.posts)}"}
        if method == "DELETE" and p.startswith("/entity/cashin/"):
            did = p.rsplit("/", 1)[-1]
            body = self.docs.pop(did)
            for op in body["operations"]:
                self.d[op["meta"]["href"].rsplit("/", 1)[-1]]["payedSum"] -= op["linkedSum"]
            self.deleted.append(did)
            return {}
        raise AssertionError(f"kutilmagan: {method} {p}")


@pytest.fixture
def ms(monkeypatch):
    f = FakeMS([dem(1, 750000, paid=268650), dem(2, 236000), dem(3, 325000, state=ST_UNPAID), dem(4, 100, paid=100),
                dem(5, 500, agent=2, channel=CH), dem(6, 700, agent=1, org=ORG2), dem(7, 900, applicable=False)])
    monkeypatch.setattr(api, "_request", f)
    monkeypatch.setattr(autoship, "get_demand_state_meta", AsyncMock(return_value={"href": ST_TOCHKA}))
    monkeypatch.setattr(config, "DEBT_LIVE", True)
    return f


def test_only_tochka_unpaid_applicable(ms):
    dems = asyncio.run(td.unpaid())
    assert [d["name"] for d in dems] == ["19001", "19002", "19005", "19006"]      # «Не оплачено», to'langan, o'tkazilmagan yo'q
    assert dems[0]["due"] == 481350 * 100                                          # qisman to'langan: faqat qolgani
    groups = td.by_agent(dems)
    assert groups[0][0].endswith("/c1") and groups[0][1] == 3
    names = asyncio.run(td.agent_names(dems))
    assert sorted(names.values()) == ["Алгоритм (Мондо)", "Чиланзар (Cono)"]


def test_plan_groups_by_agent_org_channel_and_chunks(ms, monkeypatch):
    dems = asyncio.run(td.unpaid())
    assert len(td.plan_docs(dems)) == 3                                            # c1/o1, c2/o1/kanal, c1/o2
    monkeypatch.setattr(debts, "MAX_OPS", 1)
    assert len(td.plan_docs(dems)) == 4


def test_pay_creates_cashin_and_verifies(ms):
    dems = asyncio.run(td.unpaid())
    res = asyncio.run(td.pay(dems, tag="abc"))
    assert res["live"] and res["count"] == 4 and not res["unverified"] and not res["skipped"]
    assert res["paid"] == (481350 + 236000 + 500 + 700) * 100
    assert len(ms.posts) == 3
    first = ms.posts[0]
    assert first["organization"]["meta"] == ORG1 and first["agent"]["meta"]["href"].endswith("/c1")
    assert [o["linkedSum"] for o in first["operations"]] == [48135000, 23600000]
    assert "#abc" in first["description"] and first["applicable"] is True
    assert any(p.get("salesChannel", {}).get("meta") == CH for p in ms.posts)       # savdo kanali nakladnoydan
    assert ms.d["d3"]["payedSum"] == 0                                             # «Не оплачено» tegilmagan
    assert asyncio.run(td.unpaid()) == []


def test_pay_skips_already_paid_and_never_overpays(ms):
    dems = asyncio.run(td.unpaid())
    ms.d["d2"]["payedSum"] = ms.d["d2"]["sum"]                                     # boshqa joyda yopilgan
    ms.d["d1"]["payedSum"] += 100000 * 100                                         # qisman to'langan
    res = asyncio.run(td.pay(dems))
    assert res["skipped"] == ["19002"]
    assert ms.posts[0]["operations"][0]["linkedSum"] == 381350 * 100
    assert ms.d["d1"]["payedSum"] == ms.d["d1"]["sum"]


def test_dry_run_creates_nothing(ms, monkeypatch):
    monkeypatch.setattr(config, "DEBT_LIVE", False)
    res = asyncio.run(td.pay(asyncio.run(td.unpaid())))
    assert not res["live"] and res["planned"] == 3 and ms.posts == []


def test_partial_error_keeps_created_and_undo(ms):
    ms.fail_post_at = 1
    dems = asyncio.run(td.unpaid())
    with pytest.raises(td.PartialError) as e:
        asyncio.run(td.pay(dems))
    assert len(e.value.docs) == 1
    ok, failed = asyncio.run(td.undo(e.value.docs))
    assert ok == 1 and not failed and ms.d["d1"]["payedSum"] == 268650 * 100


# ---------------- chat oqimi ----------------
class Msg:
    def __init__(self):
        self.edits, self.answers = [], []

    async def edit_text(self, text, reply_markup=None):
        self.edits.append((text, reply_markup))

    async def answer(self, text, reply_markup=None):
        self.answers.append((text, reply_markup))
        return self


def cb(data, msg):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=7), message=msg, answer=AsyncMock())


def buttons(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def test_chat_flow_all_then_undo(ms):
    m = Msg()
    asyncio.run(h.cmd_tochka_qarz(SimpleNamespace(from_user=SimpleNamespace(id=7), answer=m.answer)))
    text, kb = m.edits[-1]
    assert "4 ta" in text and "Алгоритм (Мондо)" in text and "Не оплачено" in text
    sid = buttons(kb)[0].split(":")[1]
    asyncio.run(h.cb_all(cb(f"tqa:{sid}", m)))
    assert "3 ta Приходный ордер" in m.edits[-1][0] and ms.posts == []              # tasdiqsiz hech narsa yo'q
    asyncio.run(h.cb_pay(cb(f"tqp:{sid}", m)))
    assert "qarzi yopildi" in m.edits[-1][0] and len(ms.posts) == 3
    asyncio.run(h.cb_pay(cb(f"tqp:{sid}", m)))                                        # ikkinchi bosish — takrorlanmaydi
    assert len(ms.posts) == 3
    asyncio.run(h.cb_undo(cb(f"tqv:{sid}", m)))
    assert len(ms.deleted) == 3 and "o'chirildi" in m.edits[-1][0]
    assert len(asyncio.run(td.unpaid())) == 4


def test_chat_flow_single_point(ms):
    m = Msg()
    asyncio.run(h.cmd_tochka_qarz(SimpleNamespace(from_user=SimpleNamespace(id=7), answer=m.answer)))
    sid = buttons(m.edits[-1][1])[0].split(":")[1]
    asyncio.run(h.cb_list(cb(f"tql:{sid}:0", m)))
    picks = [b for b in buttons(m.edits[-1][1]) if b.startswith("tqg:")]
    asyncio.run(h.cb_pick(cb(picks[1], m)))                                            # Чиланзар (Cono)
    assert "Чиланзар" in m.edits[-1][0]
    asyncio.run(h.cb_pay(cb(f"tqp:{sid}", m)))
    assert len(ms.posts) == 1 and ms.posts[0]["agent"]["meta"]["href"].endswith("/c2")


def test_other_user_cannot_press(ms):
    m = Msg()
    asyncio.run(h.cmd_tochka_qarz(SimpleNamespace(from_user=SimpleNamespace(id=7), answer=m.answer)))
    sid = buttons(m.edits[-1][1])[0].split(":")[1]
    c = cb(f"tqa:{sid}", m)
    c.from_user = SimpleNamespace(id=8)
    asyncio.run(h.cb_all(c))
    c2 = cb(f"tqp:{sid}", m)
    c2.from_user = SimpleNamespace(id=8)
    asyncio.run(h.cb_pay(c2))
    assert ms.posts == []
