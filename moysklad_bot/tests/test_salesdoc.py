"""salesdoc_api.py va salesdoc_sync.py: Sales Doctor'ga MoySklad qoldig'ini yozish."""
import asyncio

import pytest

import config
import salesdoc_api as sd
import salesdoc_sync as ss


def ms(pid, name, stock, reserve=0, code="", article=""):
    return {"meta": {"href": f"https://x/entity/product/{pid}"}, "name": name, "stock": stock, "reserve": reserve,
            "code": code, "article": article}


def sdp(sid, name, qty, code=""):
    return {"SD_id": sid, "name": name, "quantity": qty, "code_1C": code, "active": "Y"}


# --- omborlarni moslash ---

def test_map_single_salesdoc_wh_uses_all_moysklad_stores():
    pairs, skipped = ss.map_stores([{"SD_id": "d0_1", "name": "Основной"}],
                                   [{"id": "A", "name": "Green life"}, {"id": "B", "name": "Новый цех"}])
    assert [s["id"] for s in pairs[0][1]] == ["A", "B"] and skipped == []


def test_map_by_rule_and_skip_unknown():
    whs = [{"SD_id": "1", "name": "Склад Ташкент"}, {"SD_id": "2", "name": "Склад Самарканд"}]
    stores = [{"id": "A", "name": "Green life"}, {"id": "B", "name": "Сергили"}]
    pairs, skipped = ss.map_stores(whs, stores, "ташкент=green life, сергили")
    assert len(pairs) == 1 and [s["id"] for s in pairs[0][1]] == ["A", "B"]
    assert skipped == ["Склад Самарканд"]


def test_inactive_salesdoc_wh_ignored():
    pairs, skipped = ss.map_stores([{"SD_id": "1", "name": "X", "active": "N"}], [{"id": "A", "name": "X"}])
    assert pairs == [] and skipped == []


# --- mahsulotlarni moslash va farq ---

def test_plan_matches_by_code_then_name_and_uses_available():
    w = {"SD_id": "d0_1", "name": "Основной", "products": [
        sdp("p1", "Кола 1.5", 10, code="000015"),       # kod bo'yicha
        sdp("p2", "Фанта  1,5", 3),                      # nom bo'yicha (bo'sh joy, vergul farqi)
        sdp("p3", "Йўқ товар", 5),                       # topilmaydi
        sdp("p4", "Сок", 7)]}                            # farqi yo'q
    rows = [[ms("a", "Coca-Cola", 30, reserve=5, code="000015"), ms("b", "Фанта 1.5", 2), ms("c", "Сок", 7)],
            [ms("a", "Coca-Cola", 4)]]
    p = ss.plan_warehouse(w, ["G", "C"], rows)
    assert p.matched == 3 and p.unmatched == ["Йўқ товар"]
    got = {c["SD_id"]: (c["old"], c["new"]) for c in p.changes}
    assert got == {"p1": (10, 29.0), "p2": (3, 2.0)}           # 30+4−5 = 29


def test_plan_negative_becomes_zero_and_stock_mode():
    w = {"SD_id": "1", "name": "W", "products": [sdp("p1", "Какао", 4)]}
    p = ss.plan_warehouse(w, ["G"], [[ms("a", "Какао", 3, reserve=8)]])
    assert p.changes[0]["new"] == 0 and p.zeroing == 1
    p2 = ss.plan_warehouse(w, ["G"], [[ms("a", "Какао", 3, reserve=8)]], use="stock")
    assert p2.changes[0]["new"] == 3


def test_safety_blocks_mass_zeroing():
    p = ss.Plan(whs=[ss.WhPlan("1", "W", ["G"], matched=20, zeroing=10)])
    assert "0 ga" in ss.check_safety(p, 0.3)
    p.whs[0].zeroing = 2
    assert ss.check_safety(p, 0.3) == ""


def test_apply_refuses_blocked_plan():
    with pytest.raises(sd.SalesDocError):
        asyncio.run(ss.apply_plan(ss.Plan(blocked="sabab")))


def test_build_plan_blocks_on_empty_moysklad(monkeypatch):
    async def stock():
        return [{"SD_id": "1", "name": "W", "products": [sdp("p1", "Кола", 5)]}]

    async def cat(kind, refresh=False):
        return [{"id": "A", "name": "W"}]

    async def rows(store_id):
        return []
    monkeypatch.setattr(sd, "get_stock", stock)
    monkeypatch.setattr(ss, "get_catalog", cat)
    monkeypatch.setattr(ss, "_store_rows", rows)
    plan = asyncio.run(ss.build_plan())
    assert "bo'sh" in plan.blocked
    assert "Yozilmaydi" in ss.format_plan(plan)


# --- API: kirish, qayta kirish, setStock bo'laklari ---

@pytest.fixture
def sd_env(monkeypatch):
    monkeypatch.setattr(config, "SALESDOC_URL", "mondo.salesdoc.io")
    monkeypatch.setattr(config, "SALESDOC_LOGIN", "bot")
    monkeypatch.setattr(config, "SALESDOC_PASSWORD", "x")
    monkeypatch.setattr(sd, "SET_PAUSE", 0)
    sd.forget_token()
    calls = []
    yield calls
    sd.forget_token()


def test_endpoint_normalized(sd_env):
    assert sd.endpoint() == "https://mondo.salesdoc.io/api/v2"


def test_relogin_on_401(monkeypatch, sd_env):
    state = {"logins": 0, "fail": True}

    async def post(body):
        sd_env.append(body["method"])
        if body["method"] == "login":
            state["logins"] += 1
            return {"status": True, "result": {"userId": "d0_1", "token": f"t{state['logins']}"}}
        if state["fail"]:
            state["fail"] = False
            raise sd.SalesDocError("bad token", 401)
        assert body["auth"]["token"] == "t2"
        return {"status": True, "result": {"warehouse": []}}
    monkeypatch.setattr(sd, "_post", post)
    assert asyncio.run(sd.get_warehouses()) == []
    assert sd_env == ["login", "getWarehouse", "login", "getWarehouse"]


def test_set_stock_batches_and_never_zeroes_others(monkeypatch, sd_env):
    sent = []

    async def post(body):
        if body["method"] == "login":
            return {"status": True, "result": {"userId": "u", "token": "t"}}
        wh = body["data"]["warehouse"][0]
        assert wh["dont_zero_others"] is True and wh["SD_id"] == "d0_1"
        sent.append(len(wh["products"]))
        return {"status": True, "result": {}}
    monkeypatch.setattr(sd, "_post", post)
    prods = [{"SD_id": f"p{i}", "quantity": -1 if i == 0 else i} for i in range(260)]
    assert asyncio.run(sd.set_stock("d0_1", prods)) == 260
    assert sent == [250, 10]


def test_get_stock_merges_pages(monkeypatch, sd_env):
    pages = {1: [{"SD_id": "1", "name": "W", "products": [sdp("a", "A", 1)]}],
             2: [{"SD_id": "1", "name": "W", "products": [sdp("b", "B", 2)]}]}

    async def post(body):
        if body["method"] == "login":
            return {"status": True, "result": {"userId": "u", "token": "t"}}
        pg = body["params"]["page"]
        return {"status": True, "result": {"warehouse": pages[pg]}, "pagination": {"limit": 1, "total": 2, "page": pg}}
    monkeypatch.setattr(sd, "_post", post)
    whs = asyncio.run(sd.get_stock())
    assert len(whs) == 1 and [p["SD_id"] for p in whs[0]["products"]] == ["a", "b"]


def test_not_configured_raises(monkeypatch):
    monkeypatch.setattr(config, "SALESDOC_LOGIN", "")
    sd.forget_token()
    with pytest.raises(sd.SalesDocError):
        asyncio.run(sd.login())
