"""counting.py testlari: sanash -> kunlik Оприходование/Списание hujjati (soxta MoySklad)."""
import asyncio

import pytest

import counting
import database
import moysklad_api as api


@pytest.fixture
def ms(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "t.db"))
    database.init_db()
    st = {"stock": {"P1": 120, "P2": 10, "P3": 50}, "posts": [], "n": 0}

    async def fake(method, path, *, params=None, json_body=None):
        if path == "/report/stock/all":
            pid = params["filter"].split("product=")[-1].split(";")[0].rsplit("/", 1)[-1] \
                if "product=" in params["filter"] else None
            return {"rows": [{"stock": st["stock"][pid], "price": 150000}]}
        if method == "POST" and path in ("/entity/enter", "/entity/loss", "/entity/move"):
            st["n"] += 1
            st["posts"].append(("create", path, json_body))
            return {"id": f"D{st['n']}", "name": f"{st['n']:05d}"}
        if method == "POST" and path.endswith("/positions"):
            st["posts"].append(("append", path, json_body))
            return []
        raise AssertionError((method, path))

    monkeypatch.setattr(api, "_request", fake)
    return st


def run(items, store="S1"):
    return asyncio.run(counting.apply(store, "Green life Склад", "O1", items, 7))


def test_preview_shows_difference_and_writes_nothing(ms):
    rows = asyncio.run(counting.preview("S1", [{"product_id": "P1", "name": "Fanta", "counted": 95}]))
    assert rows[0]["system"] == 120 and rows[0]["diff"] == -25 and rows[0]["kind"] == "loss"
    assert ms["posts"] == []


def test_surplus_makes_enter_and_shortage_makes_loss(ms):
    res = run([{"product_id": "P1", "name": "Fanta", "counted": 95},
               {"product_id": "P2", "name": "Cola", "counted": 15}])
    kinds = {p[1] for p in ms["posts"]}
    assert kinds == {"/entity/enter", "/entity/loss"} and res["changed"] == 2
    loss = next(p[2] for p in ms["posts"] if p[1] == "/entity/loss")
    assert loss["positions"][0]["quantity"] == 25 and loss["applicable"] is True


def test_second_save_same_day_appends_to_same_document(ms):
    run([{"product_id": "P1", "name": "Fanta", "counted": 95}])
    run([{"product_id": "P3", "name": "Sok", "counted": 40}])
    creates = [p for p in ms["posts"] if p[0] == "create"]
    appends = [p for p in ms["posts"] if p[0] == "append"]
    assert len(creates) == 1 and len(appends) == 1                         # bitta hujjat, ikkinchisi qo'shildi
    assert appends[0][1] == "/entity/loss/D1/positions"


def test_unchanged_product_creates_nothing(ms):
    res = run([{"product_id": "P1", "name": "Fanta", "counted": 120}])
    assert ms["posts"] == [] and res["changed"] == 0 and res["unchanged"] == 1


def test_big_difference_flag_and_validation(ms):
    rows = asyncio.run(counting.preview("S1", [{"product_id": "P1", "name": "Fanta", "counted": 5}]))
    assert rows[0]["big"] is True
    with pytest.raises(counting.CountError):
        asyncio.run(counting.preview("S1", [{"product_id": "P1", "name": "Fanta", "counted": -1}]))


def test_history_is_logged(ms):
    run([{"product_id": "P1", "name": "Fanta", "counted": 95}])
    h = database.count_log_list()
    assert h[0]["name"] == "Fanta" and h[0]["system"] == 120 and h[0]["counted"] == 95


def test_surplus_from_other_store_makes_transfer_not_enter(ms):
    ms["stock"]["P1"] = 10                                   # soxta: har ombor uchun bir xil son (sodda)
    res = run([{"product_id": "P1", "name": "Fanta", "counted": 35, "from_store": "S2"}])
    kinds = [p[1] for p in ms["posts"]]
    assert kinds == ["/entity/move"] and res["docs"][0]["label"] == "Перемещение"
    body = ms["posts"][0][2]
    assert body["sourceStore"]["meta"]["href"].endswith("/S2") and body["targetStore"]["meta"]["href"].endswith("/S1")
    assert body["positions"][0]["quantity"] == 25


def test_transfer_second_save_same_pair_appends(ms):
    ms["stock"]["P1"] = 10
    run([{"product_id": "P1", "name": "Fanta", "counted": 15, "from_store": "S2"}])
    ms["stock"]["P3"] = 10
    run([{"product_id": "P3", "name": "Sok", "counted": 14, "from_store": "S2"}])
    assert [p[0] for p in ms["posts"]] == ["create", "append"]
    assert ms["posts"][1][1].startswith("/entity/move/") and ms["posts"][1][1].endswith("/positions")


def test_transfer_warns_when_source_short(ms):
    ms["stock"]["P1"] = 10
    rows = asyncio.run(counting.preview("S1", [{"product_id": "P1", "name": "Fanta", "counted": 40, "from_store": "S2"}]))
    assert rows[0]["kind"] == "move" and rows[0]["short"] is True        # manbada tizim bo'yicha 10 ta, kerak 30


def test_manual_move_between_stores(ms):
    res = asyncio.run(counting.apply_move("S2", "Сергили Склад", "S1", "Green life Склад", "O1",
                                          [{"product_id": "P2", "name": "Cola", "qty": 4}], 7))
    assert res["docs"][0]["label"] == "Перемещение" and ms["posts"][0][1] == "/entity/move"
    assert database.count_log_list()[0]["kind"] == "move"
    with pytest.raises(counting.CountError):
        asyncio.run(counting.preview_move("S1", "S1", [{"product_id": "P2", "name": "Cola", "qty": 4}]))
    with pytest.raises(counting.CountError):
        asyncio.run(counting.preview_move("S1", "S2", [{"product_id": "P2", "name": "Cola", "qty": 0}]))
