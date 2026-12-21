"""Feed Up «Заказ» skrinshoti: o'qish natijasini tartiblash, ta'mlarni bo'lish, filialni kod bo'yicha topish."""
import asyncio
import json
from pathlib import Path

import pytest

import database
import feedup
import feedup_photo

PRODUCTS = ["Эскимо Манго New", "Эскимо Маракуйя New", "Эскимо Шоколадный New", "Эскимо Ягодный New"]

# 11 ta haqiqiy namuna (20.12.2026 skrinshotlaridan qo'lda ko'chirilgan)
SAMPLES = [
    ("01 Алгоритм(08)", "202600-08-9720", "21/12/2026 17:00", 2, "Assorti"),
    ("51 Сингапур(59)", "202600-59-8058", "21/12/2026 17:00", 2, "Miks"),
    ("32 Янгиюль(037)", "20260-037-6198", "21/12/2026 17:00", 2, "har hil"),
    ("20 Спутник(017)", "20260-017-9932", "21/12/2026 17:00", 1, ""),
    ("34 Максим горький(040)", "20260-040-9322", "21/12/2026 17:00", 2, "Mango-10 Rezavor-10 Marakuya-10 Shokolad-10"),
    ("12 Абай Кунанбаев(04)", "202600-04-9354", "21/12/2026 17:00", 2, ""),
    ("37 Альфраганус(44)", "202600-44-6006", "22/12/2026 17:00", 2, ""),
    ("11 Малика(023)", "20260-023-10720", "22/12/2026 17:00", 4, ""),
    ("41 Кани(49)", "202600-49-8088", "22/12/2026 17:00", 2, ""),
    ("21 Кибрай(018)", "20260-018-7242", "22/12/2026 17:00", 2, ""),
    ("04 Гор больница(010)", "20260-010-10487", "22/12/2026 17:00", 2, ""),
]


def ai_json(shop, no, deliv, qty, comment, code_in_name=True):
    return {"is_feedup": True, "shop": shop, "code": None, "order_no": no, "date": "20/12/2026", "delivery": deliv,
            "lines": [{"code": "07924", "name": "эскимо мороженное/Eskimo", "qty": qty, "pack": "уп-20шт",
                       "price": 136000, "sum": qty * 136000}], "total": qty * 136000, "comment": comment}


def test_build_extracts_code_and_keeps_leading_zero():
    o = feedup_photo.build(ai_json("32 Янгиюль(037)", "20260-037-6198", "21/12/2026 17:00", 2, "har hil"))
    assert o["shop"] == "32 Янгиюль" and o["code"] == "037" and o["packs"] == 2 and o["total"] == 272000
    assert o["warnings"] == []


def test_build_not_feedup():
    assert feedup_photo.build({"is_feedup": False}) is None


def test_build_warns_on_bad_arithmetic_and_unknown_product():
    j = ai_json("01 Алгоритм(08)", "x", "", 2, "")
    j["lines"][0]["sum"] = 270000
    j["lines"].append({"code": "99999", "name": "boshqa", "qty": 1, "price": 1, "sum": 1})
    o = feedup_photo.build(j)
    assert any("≠" in w for w in o["warnings"]) and any("99999" in w for w in o["warnings"])


@pytest.mark.parametrize("comment,expected,how", [
    ("", [10, 10, 10, 10], "teng"),
    ("Assorti", [10, 10, 10, 10], "teng («Assorti»)"),
    ("Miks", [10, 10, 10, 10], "teng («Miks»)"),
    ("har hil", [10, 10, 10, 10], "teng («har hil»)"),
    ("Mango-10 Rezavor-10 Marakuya-10 Shokolad-10", [10, 10, 10, 10], "izoh bo'yicha"),
    ("Mango-20 Shokolad-20", [20, 0, 20, 0], "izoh bo'yicha"),
    ("манго 15 ягодный 25", [15, 0, 0, 25], "izoh bo'yicha"),
])
def test_flavour_split(comment, expected, how):
    q, h = feedup_photo.flavour_split(comment, 2, PRODUCTS)
    assert q == expected and h == how


def test_flavour_split_wrong_total_falls_back_to_equal():
    q, h = feedup_photo.flavour_split("Mango-10 Shokolad-10", 2, PRODUCTS)
    assert q == [10, 10, 10, 10] and "jami 20" in h


def _agents(monkeypatch, names):
    agents = [{"id": str(i), "name": n, "price_type": "Feed Up"} for i, n in enumerate(names)]

    async def fa():
        return agents
    monkeypatch.setattr(feedup, "feed_agents", fa)
    return agents


def test_all_eleven_samples_resolve(monkeypatch):
    names = json.loads((Path(__file__).parent / "feedup_agents.json").read_text(encoding="utf-8"))
    _agents(monkeypatch, names)
    got = {}
    for shop, no, deliv, qty, comment in SAMPLES:
        o = feedup_photo.build(ai_json(shop, no, deliv, qty, comment))
        r = asyncio.run(feedup_photo.resolve(o))
        got[o["shop"]] = r["pick"]["name"] if r["pick"] else "SO'RALADI: " + ", ".join(c["name"] for c in r["candidates"][:2])
    assert got["01 Алгоритм"] == "Feed Up - Алгоритм"
    assert got["11 Малика"] == "Feed Up - Малика"
    assert got["04 Гор больница"] == "Feed Up - 1 гор. Больница"
    assert got["37 Альфраганус"].startswith("SO'RALADI")          # «Алфраганус» va «Альфрагус» — ikkalasi bor


def test_yunusobod_asks_then_remembers_code(monkeypatch):
    _agents(monkeypatch, ["Feed Up - Юнус-Обод Зенит", "Feed Up - Юнусобод круг", "Feed Up - Малика"])
    o = feedup_photo.build(ai_json("15 Юнусобод(021)", "n1", "", 2, ""))
    r = asyncio.run(feedup_photo.resolve(o))
    assert r["pick"] is None and {c["name"] for c in r["candidates"][:2]} == {"Feed Up - Юнус-Обод Зенит", "Feed Up - Юнусобод круг"}
    feedup_photo.remember_agent("021", "0", "Feed Up - Юнус-Обод Зенит")
    r = asyncio.run(feedup_photo.resolve(o))
    assert r["pick"]["name"] == "Feed Up - Юнус-Обод Зенит" and r["by"] == "kod"
    o2 = feedup_photo.build(ai_json("16 Юнусобод(022)", "n2", "", 2, ""))      # boshqa kod — yana so'raladi
    assert asyncio.run(feedup_photo.resolve(o2))["pick"] is None
    database.chain_store_set("feedup:021", "", "")


def test_create_demand_uses_feedup_rules(monkeypatch):
    import autoship
    import config
    import draft_store
    import moysklad_api as api
    monkeypatch.setattr(config, "FEEDUP_ORG_KEYWORDS", ["vertuno"])

    async def cat(kind, refresh=False):
        return [{"id": "O1", "name": "Green life"}, {"id": "O2", "name": "Vertuno MChJ"}]

    async def pay(doc_type, refresh=False):
        return {"attr_meta": {"href": "attr"}, "required": True,
                "options": [{"id": "1", "name": "Наличные", "meta": {"href": "n"}}, {"id": "2", "name": "Перечисление", "meta": {"href": "p"}}]}

    async def st(name=None):
        return {"href": "st/" + name}

    async def prods():
        return ([{"id": f"P{i}", "name": n, "price": 8000, "prices": {"feed up": 6800}} for i, n in enumerate(PRODUCTS)], [])

    async def apt(agent_id):
        return "Feed Up"
    made = {}

    async def create(**kw):
        made.update(kw)
        return {"id": "D1", "name": "00123"}
    monkeypatch.setattr(draft_store, "get_catalog", cat)
    monkeypatch.setattr(draft_store, "get_payment_options", pay)
    monkeypatch.setattr(autoship, "get_demand_state_meta", st)
    monkeypatch.setattr(feedup, "feed_products", prods)
    monkeypatch.setattr(feedup, "agent_price_type", apt)
    monkeypatch.setattr(api, "create_document", create)
    doc = asyncio.run(feedup.create_demand("A1", "S1", [20, 0, 20, 0], "Feed Up №1"))
    assert doc["name"] == "00123"
    assert made["organization_id"] == "O2" and made["store_id"] == "S1" and made["agent_id"] == "A1"
    assert made["attributes"][0]["value"]["meta"]["href"] == "p"
    assert made["state_meta"] == {"href": "st/Договор"}
    assert [(i["product_id"], i["quantity"], i["price"]) for i in made["items"]] == [("P0", 20, 6800), ("P2", 20, 6800)]
    assert made["description"] == "Feed Up №1" and made["moment"]


@pytest.mark.parametrize("line,code,shop,full", [
    ("44 = Feed Up - Алфраганус", "44", None, "Feed Up - Алфраганус"),
    ("034 → Feed Up - Учтепа", "034", None, "Feed Up - Учтепа"),
    ("37 Альфраганус(44) = Алфраганус", "44", "37 Альфраганус", "Алфраганус"),
    ("Альфраганус: Feed Up - Алфраганус", None, "Альфраганус", "Feed Up - Алфраганус"),
])
def test_parse_set_lines(line, code, shop, full):
    r = feedup_photo.parse_set_lines(line)[0]
    assert (r["error"], r["code"], r["shop"], r["full"]) == (None, code, shop, full)


def test_parse_set_lines_bad():
    assert feedup_photo.parse_set_lines("shunchaki matn")[0]["error"]


def test_name_memory_and_list(monkeypatch):
    _agents(monkeypatch, ["Feed Up - Алфраганус", "Feed up Альфрагус"])
    agent, _ = asyncio.run(feedup_photo.find_full_name("feed up - алфраганус"))
    assert agent["name"] == "Feed Up - Алфраганус"
    feedup_photo.remember_agent(None, agent["id"], agent["name"], "Альфраганус")
    o = feedup_photo.build(ai_json("37 Альфраганус(44)", "x1", "", 2, ""))
    r = asyncio.run(feedup_photo.resolve(o))
    assert r["pick"]["name"] == "Feed Up - Алфраганус" and r["by"] == "kod"
    rows = feedup_photo.saved_names()
    assert any(x["by"] == "nom" and x["key"] == "альфраганус" for x in rows)
    assert database.chain_store_delete(feedup_photo.name_key("Альфраганус"))


def test_find_full_name_unknown(monkeypatch):
    _agents(monkeypatch, ["Feed Up - Малика"])
    agent, cands = asyncio.run(feedup_photo.find_full_name("Feed Up - Марс"))
    assert agent is None
