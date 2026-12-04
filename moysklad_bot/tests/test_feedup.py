import asyncio

import pytest

import feedup
import moysklad_api as api

NAMES = ["Feed Up - Шухрат", "Feed Up (Корасарой)", "Feed up Червак", "Feed Up - Чоштепа", "Feed Up - Ойбек", "Другой Mijoz"]
PRODS = ["Эскимо Манго New", "Эскимо Маракуйя New", "Эскимо Шоколадный New", "Эскимо Ягодный New"]


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    feedup.clear_cache()

    async def req(method, path, params=None, **kw):
        if path == "/entity/counterparty":
            return {"rows": [{"id": f"c{i}", "name": n, "meta": {"href": f"x/c{i}"}, "priceType": {"name": "Feed Up"}} for i, n in enumerate(NAMES)]}
        raise AssertionError(path)

    async def sp(q, limit=5):
        return [{"id": "p" + q[-6:], "name": q, "meta": {"href": "x/p"}, "salePrices": [{"value": 800000, "priceType": {"name": "Цена продажи"}},
                                                                                  {"value": 680000, "priceType": {"name": "Feed Up"}}]}]
    monkeypatch.setattr(api, "_request", req)
    monkeypatch.setattr(api, "search_products", sp)


def test_parse_lines():
    r = feedup.parse_lines("09 Корасу 2\nFeed Up - Ойбек x3\n12 Чилонзор 1,5\nшunga")
    assert [(x["name"], x["packs"]) for x in r] == [("09 Корасу", 2.0), ("Feed Up - Ойбек", 3.0), ("12 Чилонзор", 1.5), ("шunga", None)]


def test_preview_matches_and_items():
    r = asyncio.run(feedup.preview("09 Корасу 2\nОйбек 1\nЧилонзор 1\nbitta"))
    by = {x["raw"]: x for x in r["lines"]}
    assert by["09 Корасу 2"]["pick"] == "c1"            # «Корасарой» ga yaqin
    assert by["Ойбек 1"]["pick"] == "c4"
    assert by["Чилонзор 1"]["pick"] is None and by["Чилонзор 1"]["error"]
    assert by["bitta"]["error"]
    assert len(r["products"]) == 4 and r["per_pack"] == 5
    assert r["products"][0]["price"] == 8000                       # birinchi narx — «Цена продажи»
    c = by["09 Корасу 2"]["candidates"][0]
    assert c["price_type"] == "Feed Up" and tuple(c["prices"][0]) == (6800.0, True)   # lekin Feed Up'ga — o'z narxi
    assert r["agents"] == 5                                # «Другой Mijoz» kirmaydi


def test_missing_product(monkeypatch):
    async def sp(q, limit=5):
        return []
    monkeypatch.setattr(api, "search_products", sp)
    r = asyncio.run(feedup.preview("Ойбек 1"))
    assert len(r["missing"]) == 4


def test_real_feedup_names_matching():
    import json
    from pathlib import Path
    names = json.loads((Path(__file__).parent / "feedup_agents.json").read_text(encoding="utf-8"))
    agents = [{"id": str(i), "name": n} for i, n in enumerate(names)]

    def top(q):
        ln = feedup.parse_lines(q)[0]
        c = feedup.match(ln["name"], agents)
        return [x["name"] for x in c]
    assert top("09 Корасу 2")[0] == "Feed Up - Кора-сув"
    assert top("сергили 3 бекат 2")[0] == "Feed Up - Сергили 3 бекат"
    assert top("сергили 4 бекат 2")[0] == "Feed Up - Сергили 4 бекат"
    assert set(top("бекат 3")[:2]) == {"Feed Up - Сергили 3 бекат", "Feed Up - Сергили 4 бекат"}
    assert top("сергили 6 1")[0] == "Feed Up - Сергили 6"
    assert top("oybek 2")[0] == "Feed Up - Ойбек"                 # lotin yozuvi ham
    assert top("dream park 1")[0] == "Feed Up - Dream Park"
    assert top("1 гор больница 1")[0] == "Feed Up - 1 гор. Больница"
    assert top("12 Чимган 2")[0] == "Feed Up - Чимган"
