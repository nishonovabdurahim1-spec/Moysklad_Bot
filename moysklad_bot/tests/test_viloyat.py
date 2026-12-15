import asyncio

import pytest

import database
import moysklad_api as api
import viloyat

PRODUCTS = {
    "Смесь Ванильный": (30000, False), "Смесь Шоколадный": (30000, False), "Соус Малина": (20000, False), "Соус Шоколад": (21000, False),
    "Ягодное (Шарик)": (25000, False), "Старый тавар": (1000, True),
}


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    viloyat.clear_cache()
    database.vil_meta_set("seed", "999")                      # boshlang'ich lug'at testga aralashmasin
    database.vil_item_set("СМЕС ВАН", "Смесь Ванильный", 1, None, None)
    database.vil_item_set("СМЕС ШОК", "Смесь Шоколадный", 1, 31000, None)
    database.vil_item_set("СОУС М/Ш", "Соус Малина;Соус Шоколад", 1, None, None)
    database.vil_item_set("ШАРИК", "Ягодное (Шарик)", 3, None, None)
    database.vil_item_set("КОЛА 0.5", "Старый тавар", 1, None, None)
    database.vil_branch_set("ЗОМИН", "Зомин филиал")

    async def sp(q, limit=5):
        return [{"id": "p" + str(i), "name": n, "archived": arch, "meta": {"href": f"x/p{i}"},
                 "salePrices": [{"value": 99900, "priceType": {"name": "Цена продажи"}}, {"value": v * 100, "priceType": {"name": "Вилоят"}}]}
                for i, (n, (v, arch)) in enumerate(PRODUCTS.items()) if q.lower() in n.lower()]

    async def sc(q, limit=5):
        rows = [("Зомин филиал", "Вилоят"), ("Бухоро филиал", "")]
        return [{"id": f"c{i}", "name": n, "meta": {"href": f"x/c{i}"}, "priceType": {"name": pt}} for i, (n, pt) in enumerate(rows) if q.lower() in n.lower()]
    monkeypatch.setattr(api, "search_products", sp)
    monkeypatch.setattr(api, "search_counterparty", sc)

    import customers

    async def no_names():
        return {}
    monkeypatch.setattr(customers, "counterparty_names", no_names)


def run(branch, text, **kw):
    return asyncio.run(viloyat.preview(branch, text, **kw))


def test_key_normalizes():
    assert viloyat.key("ШАРИК 0,5") == viloyat.key("шарик 0.5") == "шарик 0.5"
    assert viloyat.key("smes van") == viloyat.key("СМЕС ВАН")


def test_basic_prices_and_total():
    r = run("ЗОМИН", "СМЕС ВАН 20\nСМЕС ШОК 10")
    assert r["agent"]["name"] == "Зомин филиал"
    a, b = r["lines"]
    assert a["status"] == "ok" and a["products"][0]["price"] == 30000 and a["products"][0]["src"] == "Вилоят"
    assert b["products"][0]["price"] == 31000 and b["products"][0]["src"] == "qo'lda"      # qo'lda narx ustun
    assert r["total"] == 20 * 30000 + 10 * 31000


def test_per_multiplier_and_multi_products():
    r = run("ЗОМИН", "ШАРИК 6\nсоус м/ш 2")
    assert r["lines"][0]["products"][0]["qty"] == 18          # 6 soni × 3 dona
    names = [p["name"] for p in r["lines"][1]["products"]]
    assert names == ["Соус Малина", "Соус Шоколад"] and all(p["qty"] == 2 for p in r["lines"][1]["products"])


def test_errors_unknown_noqty_archived():
    r = run("ЗОМИН", "НОНОНО 3\nСМЕС ВАН\nКОЛА 0.5 2")
    by = {x["raw"]: x for x in r["lines"]}
    assert by["НОНОНО 3"]["status"] == "none"
    assert by["СМЕС ВАН"]["status"] == "noqty"
    assert by["КОЛА 0.5 2"]["status"] == "bad"                # MoySklad'da faqat arxivdagi


def test_decimal_alias_not_mistaken_for_qty():
    database.vil_item_set("ШАРИК 0.5", "Смесь Ванильный", 1, None, None)
    r = run("ЗОМИН", "ШАРИК 0,5 4")
    assert r["lines"][0]["alias"] == "ШАРИК 0.5" and r["lines"][0]["qty"] == 4


def test_picks_resolve_ambiguity():
    r = run("ЗОМИН", "смес 5")
    assert r["lines"][0]["status"] == "maybe" and len(r["lines"][0]["candidates"]) >= 2
    r = run("ЗОМИН", "смес 5", picks={"смес 5": "СМЕС ШОК"})
    assert r["lines"][0]["status"] == "ok" and r["lines"][0]["alias"] == "СМЕС ШОК"


def test_unknown_branch():
    r = run("Нетакой", "СМЕС ВАН 1")
    assert r["agent"] is None and r["agents"] == []


def test_seed_merges_without_overwriting():
    database.vil_meta_set("seed", "0")
    database.vil_item_set("ШАРИК", "Мой ручной тавар", 3, 5000, "izoh")           # qo'lda yozilgan — o'zgarmasligi kerak
    viloyat.ensure_seed()
    items = {i["alias"]: i for i in database.vil_items_all()}
    assert len(items) > 500 and len(database.vil_branches_all()) > 250
    assert items["ШАРИК"]["product"] == "Мой ручной тавар" and items["ШАРИК"]["price"] == 5000
    assert any(not i["product"] for i in items.values())                          # yozilmagan nomlar ham qo'shildi
    assert any(i["hint"] for i in items.values())                                 # bot takliflari bilan
    assert next(i for i in items.values() if i["alias"] == "СОУС М/Ш")["product"] == "Соус Малина;Соус Шоколад"
    n = len(items)
    database.vil_item_delete("СМЕС БАН")
    viloyat.ensure_seed()                                                         # versiya o'zgarmagan — qayta qo'shilmaydi
    assert len(database.vil_items_all()) == n - 1


def test_unmapped_item_is_error_with_hint():
    database.vil_item_add_missing("ПЕЧЕНИЕ", "", 1, "Печенье Орео")
    r = run("ЗОМИН", "ПЕЧЕНИЕ 3")
    l = r["lines"][0]
    assert l["status"] == "bad" and "yozilmagan" in l["error"] and l["hint"] == "Печенье Орео" and r["total"] == 0


def test_check_items():
    r = {i["alias"]: i for i in asyncio.run(viloyat.check_items())}
    assert r["СМЕС ВАН"]["ok"] and not r["КОЛА 0.5"]["ok"]
    database.vil_item_add_missing("БОШ", "", 1, None)
    assert "БОШ" not in {i["alias"] for i in asyncio.run(viloyat.check_items())}      # yozilmaganlar tekshirilmaydi


def test_groups_only_listed_products_are_konditor(monkeypatch):
    """Konditor — faqat config.VILOYAT_KOND_PRODUCTS dagi to'liq MoySklad nomi; qolgan hamma narsa (jem/topping ham) — viloyat."""
    import config
    assert config.VILOYAT_KOND_PRODUCTS == ["Чизкейк (12-шт.)"]
    assert viloyat.is_kond_product("Чизкейк (12-шт.)") and viloyat.is_kond_product("  чизкейк (12-шт.) ")
    assert not viloyat.is_kond_product("Чизкейк (6-шт.)") and not viloyat.is_kond_product("Топпинг Мондо")
    assert viloyat.group_of_products("Чизкейк (12-шт.)") == "kond" and viloyat.group_of_products("Смесь Ванильный") == "vil"
    assert viloyat.group_of_products("Смесь Ванильный;Чизкейк (12-шт.)") == "kond"       # ro'yxatda bittasi bo'lsa ham
    monkeypatch.setattr(config, "VILOYAT_KOND_PRODUCTS", ["Смесь Шоколадный"])
    database.vil_item_set("ЖЭМ КЛУБНИКА", "Смесь Ванильный", 1, None, None, "kond")      # eski belgi (grp='kond') endi hisobga olinmaydi
    r = run("ЗОМИН", "СМЕС ВАН 2\nСМЕС ШОК 3\nЖЭМ КЛУБНИКА 1")
    assert [l["grp"] for l in r["lines"]] == ["kond", "kond", "kond"]            # yuk xati BITTA nakladnoy: bitta konditor tovari bor -> hammasi konditor
    assert r["totals"] == {"vil": 0, "kond": 183000}
    r = run("ЗОМИН", "СМЕС ВАН 2\nЖЭМ КЛУБНИКА 1")                               # konditor tovari yo'q -> hammasi viloyat (jem ham)
    assert [l["grp"] for l in r["lines"]] == ["vil", "vil"] and r["totals"]["kond"] == 0
    r = run("ЗОМИН", "СМЕС ВАН 2\nСМЕС ШОК 3", groups={"СМЕС ВАН 2": "kond"})          # qo'lda tanlash baribir ishlaydi
    assert [l["grp"] for l in r["lines"]] == ["kond", "kond"] and r["totals"]["vil"] == 0
    r = run("ЗОМИН", "СМЕС ШОК 3", groups={"СМЕС ШОК 3": "vil"})
    assert r["lines"][0]["grp"] == "vil"


def test_similar_aliases_pick_the_literal_one():
    """«ЖЭМ ФИС.» va «ЖЕМ ФИС.» normallashgach bir xil, lekin turli tovar: yozilganiga harfma-harf mos kelgani tanlanadi."""
    aliases = [{"alias": "ЖЕМ ФИС.", "product": "Джем фисташка"}, {"alias": "ЖЭМ ФИС.", "product": "Джем Фисташка (Сан. Себ.)"}]
    r = viloyat.match_alias("ЖЭМ ФИС.", aliases)
    assert r[0]["alias"] == "ЖЭМ ФИС." and r[0]["score"] == 1.0 and r[1]["score"] < 0.999
    r = viloyat.match_alias("ЖЕМ ФИС.", aliases)
    assert r[0]["alias"] == "ЖЕМ ФИС."
    r = viloyat.match_alias("жэм фис", aliases)                  # ikkalasi ham bir xil yaqin -> avto tanlanmaydi (so'raladi)
    assert r[0]["score"] < 0.999 and r[1]["score"] < 0.999 and abs(r[0]["score"] - r[1]["score"]) < 0.08
    assert viloyat.match_alias("СМЕС ВАН.", [{"alias": "СМЕС ВАН", "product": "x"}])[0]["score"] == 1.0   # yagona bo'lsa — aniq
