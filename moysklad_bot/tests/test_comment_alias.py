"""Izoh lug'ati: admin o'rgatgan so'zlar zakaz izohidan otgruzkaga to'g'ri o'tadi (AI ishlamasa ham)."""
import asyncio
import functools
import unittest
from unittest.mock import AsyncMock, patch

import pytest

import ai
import autoship
import comment_ai
import comment_alias
import comment_items
import database
import moysklad_api as api
import viloyat
from tests.ms_fake import FakeMS, install, make_order, meta, ROW
from tests.test_ship_api import auth, call

GOR = {"id": "pg", "name": "Горилла 12 шт", "meta": meta("product", "pg"), "uom": {"name": "шт"},
       "salePrices": [{"value": 1000000, "priceType": {"name": "Розница"}}]}
KOLA = {"id": "pk", "name": "Кола 0.5", "meta": meta("product", "pk"), "uom": {"name": "шт"},
        "salePrices": [{"value": 700000, "priceType": {"name": "Розница"}}]}
CATALOG = {"pg": GOR, "pk": KOLA}


def aio(fn):
    """pytest-asyncio o'rnatilmagan: async testni asyncio.run bilan yurgizadi (fixture'lar saqlanadi)."""
    @functools.wraps(fn)
    def wrap(*a, **kw):
        return asyncio.run(fn(*a, **kw))
    return wrap


def teach(phrase, product, per=1):
    database.comment_alias_set(comment_alias.key(phrase), phrase, product, per)


@pytest.fixture
def catalog(monkeypatch):
    async def search(query, limit=5):
        q = comment_alias.key(query)
        return [p for p in CATALOG.values() if comment_alias.key(p["name"]) == q or q in comment_alias.key(p["name"])]
    monkeypatch.setattr(api, "search_products", search)
    viloyat.clear_cache()


# ---------- sof funksiyalar ----------
def test_key_ignores_case_script_and_punctuation():
    assert comment_alias.key("Горилла") == comment_alias.key("gorilla") or comment_alias.key("Gorilla ") == comment_alias.key("gorilla")
    assert comment_alias.key("") == "" and comment_alias.key(None) == ""


def test_lookup_exact_typo_and_ambiguous():
    rows = [{"alias": comment_alias.key("gorila"), "phrase": "gorila", "product": "A", "per": 12},
            {"alias": comment_alias.key("pepsi"), "phrase": "pepsi", "product": "B", "per": 1}]
    assert comment_alias.lookup("Gorila", rows)["product"] == "A"
    assert comment_alias.lookup("fanta", rows) is None
    assert comment_alias.lookup("", rows) is None
    close = [{"alias": comment_alias.key("abcdefghijklm"), "phrase": "x", "product": "A", "per": 1},
             {"alias": comment_alias.key("abcdefghijkln"), "phrase": "y", "product": "B", "per": 1}]
    assert comment_alias.lookup("abcdefghijkl", close) is None                       # ikkita teng nomzod — taxmin qilinmaydi


def test_lookup_threshold_accepts_one_letter_typo_rejects_loose_match():
    rows = [{"alias": comment_alias.key("gorilla max"), "phrase": "gorilla max", "product": "A", "per": 1}]
    assert comment_alias.lookup("gorila max", rows)["product"] == "A"                  # 1 harflik xato — o'tadi
    assert comment_alias.lookup("gorilla mini", rows) is None                          # boshqa mahsulot — o'tmaydi
    assert comment_alias.lookup("gorilla", rows) is None                               # yarim nom — taxmin qilinmaydi


def test_final_qty_only_multiplies_pack_units():
    e = {"per": 12}
    assert comment_alias.final_qty(e, 2, "блок") == 24
    assert comment_alias.final_qty(e, 2, "quti") == 24
    assert comment_alias.final_qty(e, 2, "Коробка.") == 24
    assert comment_alias.final_qty(e, 24, "шт") == 24
    assert comment_alias.final_qty(e, 24, "dona") == 24
    assert comment_alias.final_qty(e, 3, None) == 3
    assert comment_alias.final_qty({}, 2, "блок") == 2


def test_db_roundtrip_and_upsert():
    teach("gorila", "Горилла 12 шт", 12)
    teach("Gorila", "Горилла 12 шт", 6)                                                # shu kalit — yangilanadi
    rows = database.comment_aliases_all()
    assert len(rows) == 1 and rows[0]["per"] == 6
    assert database.comment_alias_delete(comment_alias.key("gorila")) is True
    assert database.comment_alias_delete("yo'q") is False and database.comment_aliases_all() == []


def test_prompt_knows_admin_annotation():
    assert "ADMIN" in comment_ai.SYSTEM_PROMPT and "=" in comment_ai.SYSTEM_PROMPT


# ---------- resolve ----------
@aio
async def test_resolve_uses_dictionary_and_pack_multiplier(catalog, monkeypatch):
    teach("gorila", "Горилла 12 шт", 12)
    monkeypatch.setattr(api, "_request", AsyncMock(side_effect=lambda m, p, **kw: CATALOG[p.rsplit("/", 1)[-1]]))
    r = await comment_ai.resolve([{"name": "gorila", "quantity": 2, "unit": "блок"}], [], None)
    assert [x["quantity"] for x in r["positions"]] == [24] and r["positions"][0]["price"] == 1000000 and r["skipped"] == []
    r = await comment_ai.resolve([{"name": "gorila", "quantity": 24, "unit": "шт"}], [], None)
    assert r["positions"][0]["quantity"] == 24                                         # dona — ko'paytirilmaydi


@aio
async def test_resolve_dictionary_beats_box_skip_and_fuzzy(catalog, monkeypatch):
    teach("gorila", "Горилла 12 шт", 12)
    monkeypatch.setattr(api, "_request", AsyncMock(side_effect=lambda m, p, **kw: CATALOG[p.rsplit("/", 1)[-1]]))
    with patch.object(comment_items, "match_line", AsyncMock(side_effect=AssertionError("taxmin ishlatilmasin"))):
        r = await comment_ai.resolve([{"name": "gorila", "quantity": 1, "unit": "quti"}], [], None)
    assert r["positions"][0]["quantity"] == 12


@aio
async def test_resolve_multi_product_missing_and_duplicate(catalog, monkeypatch):
    teach("set", "Горилла 12 шт;Кола 0.5;Yo'q mahsulot", 1)
    monkeypatch.setattr(api, "_request", AsyncMock(side_effect=lambda m, p, **kw: CATALOG[p.rsplit("/", 1)[-1]]))
    r = await comment_ai.resolve([{"name": "set", "quantity": 2, "unit": "шт"}], [], None)
    assert sorted(x["quantity"] for x in r["positions"]) == [2, 2] and len(r["positions"]) == 2
    assert any("Yo'q mahsulot" in s and "topilmadi" in s for s in r["skipped"])
    rows = [{"assortment": {"meta": GOR["meta"]}}]                                      # Горилла buyurtmada bor
    r = await comment_ai.resolve([{"name": "set", "quantity": 2, "unit": "шт"}], rows, None)
    assert len(r["positions"]) == 1 and any("allaqachon bor" in s for s in r["skipped"])


@aio
async def test_resolve_unknown_still_not_guessed(catalog, monkeypatch):
    teach("gorila", "Горилла 12 шт", 12)
    with patch.object(comment_items, "match_line", AsyncMock(return_value={"status": "none", "matches": []})):
        r = await comment_ai.resolve([{"name": "fanta", "quantity": 3, "unit": "шт"}], [], None)
    assert r["positions"] == [] and any("fanta" in s for s in r["skipped"])


# ---------- AI ishlamasa ----------
@aio
async def test_extract_falls_back_to_dictionary_when_ai_down(catalog):
    teach("gorila", "Горилла 12 шт", 12)
    with patch.object(ai, "ask", AsyncMock(side_effect=ai.AIError("limit"))):
        items = await comment_ai.extract("gorila 2 блок, fanta 5")
    assert [i["name"].lower() for i in items] == ["gorila"] and items[0]["quantity"] == 2
    with patch.object(ai, "ask", AsyncMock(side_effect=ai.AIError("limit"))):
        assert await comment_ai.extract("fanta 5") == []                               # lug'atda yo'q — hech narsa to'qilmaydi


# ---------- izoh tekshiruvi (preview) ----------
@aio
async def test_preview_marks_learned_and_bad(catalog):
    teach("gorila", "Горилла 12 шт", 12)
    teach("eski", "Yo'q mahsulot", 1)
    out = await comment_items.preview("gorila 2 блок\neski 3 шт")
    by = {i.get("name", "").lower(): i for i in out}
    g = by["gorila"]
    assert g["status"] == "ok" and g["learned"] and g["final_qty"] == 24
    assert by["eski"]["status"] == "bad" and by["eski"]["error"]


# ---------- butun otgruzka ----------
class ShipWithAlias(unittest.IsolatedAsyncioTestCase):
    async def test_shipment_adds_taught_item(self):
        teach("gorila", "Горилла 12 шт", 12)
        fake = FakeMS()
        fake.rows = [dict(ROW)]
        fake.order = make_order(description="Gorila 2 блок. Tel 90 123 45 67")
        self.addCleanup(install(fake))
        orig = api._request

        async def req(method, path, *, params=None, json_body=None):
            if method == "GET" and path.startswith("/entity/product/"):
                return CATALOG[path.rsplit("/", 1)[-1]]
            return await orig(method, path, params=params, json_body=json_body)
        api._request = req
        self.addCleanup(lambda: setattr(api, "_request", orig))

        async def search(query, limit=5):
            return [GOR] if "гор" in query.lower() else []
        with patch.object(api, "search_products", search), \
                patch.object(ai, "ask", AsyncMock(return_value='{"items":[{"name":"Gorila","quantity":2,"unit":"блок"}]}')):
            viloyat.clear_cache()
            demand = await autoship.create_shipment("ord1")
        positions = fake.posts[0]["positions"]
        self.assertEqual(len(positions), 2)
        self.assertEqual(positions[1]["quantity"], 24)
        self.assertTrue(any("Горилла 12 шт × 24" in n for n in demand["_notes"]))


# ---------- API ----------
def test_api_requires_admin():
    assert call("GET", "/api/comment-aliases")[0] == 401
    import config
    config.WORKER_IDS = {2}
    try:
        for m in ("GET", "POST", "DELETE"):
            assert call(m, "/api/comment-aliases", headers=auth(2))[0] == 403
    finally:
        config.WORKER_IDS = set()


def test_api_save_list_delete(catalog):
    st, out = call("POST", "/api/comment-aliases", headers=auth(), json={"phrase": "Gorila", "product": "Горилла 12 шт", "per": "12"})
    assert st == 200 and out["per"] == 12
    st, out = call("GET", "/api/comment-aliases", headers=auth())
    assert [(i["phrase"], i["per"]) for i in out["items"]] == [("Gorila", 12)]
    st, out = call("DELETE", "/api/comment-aliases?alias=GORILA", headers=auth())
    assert st == 200 and out["deleted"] is True and database.comment_aliases_all() == []


@pytest.mark.parametrize("body", [
    {"phrase": "", "product": "Горилла 12 шт"}, {"phrase": "g", "product": "Горилла 12 шт"}, {"phrase": "gorila", "product": ""},
    {"phrase": "gorila", "product": "Горилла 12 шт", "per": "abc"}, {"phrase": "gorila", "product": "Горилла 12 шт", "per": 0},
    {"phrase": "gorila", "product": "Горилла 12 шт", "per": -3}, {"phrase": "gorila", "product": "Mavjud emas"},
])
def test_api_validation(catalog, body):
    assert call("POST", "/api/comment-aliases", headers=auth(), json=body)[0] == 400
    assert database.comment_aliases_all() == []
