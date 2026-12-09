"""balance.py testlari: Green life minus qoldig'i -> manba omborlardan Перемещение (soxta MoySklad)."""
import asyncio

import autoship
import balance
import moysklad_api as api

B = "https://api.moysklad.ru/api/remap/1.2"


def m(t, i):
    return {"href": f"{B}/entity/{t}/{i}", "type": t}


STORES = [{"id": "G", "name": "Green life Склад", "meta": m("store", "G")},
          {"id": "N", "name": "Новый цех Склад", "meta": m("store", "N")},
          {"id": "S", "name": "Сергили Склад", "meta": m("store", "S")}]
ORG = {"id": "O", "name": "UNIGEL BIZNES", "meta": m("organization", "O")}


def prod(pid, name, stock):
    return {"meta": m("product", pid), "name": name, "stock": stock}


def fake_ms(monkeypatch, green_neg, n_pos, s_pos):
    calls = {"moves": []}

    async def fake(method, path, *, params=None, json_body=None):
        if path == "/entity/store":
            return {"rows": STORES}
        if path == "/entity/organization":
            return {"rows": [ORG]}
        if path == "/report/stock/all":
            sid = params["filter"].rsplit("/", 1)[-1]
            return {"rows": {"G": green_neg, "N": n_pos, "S": s_pos}[sid]}
        if method == "POST" and path == "/entity/move":
            calls["moves"].append(json_body)
            return {"name": str(len(calls["moves"]))}
        raise AssertionError(path)

    monkeypatch.setattr(api, "_request", fake)
    autoship.clear_cache()
    return calls


def test_plan_takes_largest_source_first_then_next_and_reports_shortage():
    meta = m("product", "P1")
    deficits = [{"id": "P1", "name": "Fanta", "meta": meta, "qty": 100},
                {"id": "P2", "name": "Cola", "meta": m("product", "P2"), "qty": 10}]
    n, s = STORES[1], STORES[2]
    moves, short = balance.plan_transfers(deficits, [(n, {"P1": 60}), (s, {"P1": 30})])
    assert moves["N"][0]["qty"] == 60 and moves["S"][0]["qty"] == 30      # eng ko'pidan boshlanadi
    assert short == [{"name": "Fanta", "short": 10}, {"name": "Cola", "short": 10}]


def test_dry_run_creates_no_documents(monkeypatch):
    calls = fake_ms(monkeypatch, [prod("P1", "Fanta", -40)], [prod("P1", "Fanta", 100)], [])
    text = asyncio.run(balance.run(live=False))
    assert calls["moves"] == [] and "sinov rejimi" in text and "Fanta: 40" in text


def test_live_creates_one_move_per_source_store(monkeypatch):
    calls = fake_ms(monkeypatch,
                    [prod("P1", "Fanta", -40), prod("P2", "Cola", -5)],
                    [prod("P1", "Fanta", 100)], [prod("P2", "Cola", 50)])
    text = asyncio.run(balance.run(live=True))
    assert len(calls["moves"]) == 2                                       # har manba uchun bittadan
    by_src = {mv["sourceStore"]["meta"]["href"].rsplit("/", 1)[-1]: mv for mv in calls["moves"]}
    assert by_src["N"]["positions"][0]["quantity"] == 40
    assert by_src["S"]["positions"][0]["quantity"] == 5
    assert all(mv["applicable"] and mv["targetStore"]["meta"]["href"].endswith("/G") for mv in calls["moves"])
    assert "Перемещение №1" in text


def test_nothing_to_do_when_no_negative_stock(monkeypatch):
    calls = fake_ms(monkeypatch, [], [prod("P1", "Fanta", 100)], [])
    assert "minus qoldiq yo'q" in asyncio.run(balance.run(live=True)) and calls["moves"] == []
