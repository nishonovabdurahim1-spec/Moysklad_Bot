import asyncio

import pytest

import abarot
import autoship
import config
import standards


@pytest.mark.parametrize("name,qty,uom,want", [
    ("Птичье молоко Банан 380г", 7, None, 10), ("Птичье молоко Банан 380г", 15, None, 20), ("Птичье молоко Банан 380г", 10, None, 10),
    ("Птичье молоко Банан 160 гр.", 10, None, 15), ("Птичье молоко Банан 160 гр.", 20, None, 15), ("Птичье молоко Банан 160 гр.", 25, None, 30),
    ("Кофе собой коробка", 70, None, 100), ("Кофе собой коробка", 50, None, 50),
    ("Frozen 500мл.", 20, None, 34), ("Frozen 500мл.", 51, None, 51),
    ("Контейнер", 60, None, 70), ("Смесь", 20, None, 20), ("Смесь", 6, None, 5),
    ("Химия", 150, "гр", 200), ("Химия", 0.15, "кг", 0.2),
    ("Эскимо Манго New", 7, None, 7),                                    # standarti yo'q — o'zgarmaydi
])
def test_adjust(name, qty, uom, want):
    assert standards.adjust(name, qty, uom)[0] == pytest.approx(want)


def test_apply_standards_only_for_own_group(monkeypatch):
    async def group(): return {"own"}
    monkeypatch.setattr(abarot, "group_agent_ids", group)

    async def uoms(): return {}
    monkeypatch.setattr(abarot, "_uoms", uoms)

    def ctx(agent):
        rows = [{"quantity": 7, "price": 100, "assortment": {"name": "Птичье молоко Банан 380г", "meta": {"href": "x/p1"}}},
                {"quantity": 3, "price": 5, "assortment": {"name": "Что-то ещё", "meta": {"href": "x/p2"}}}]
        return {"agent": {"meta": {"href": f"https://x/counterparty/{agent}"}}, "rows": rows, "positions": []}
    c = ctx("own")
    assert asyncio.run(autoship.apply_standards(c)) == ["Птичье молоко Банан 380г: 7 → 10"]
    assert [p["quantity"] for p in c["positions"]] == [10, 3]
    c2 = ctx("stranger")
    assert asyncio.run(autoship.apply_standards(c2)) == [] and c2["positions"] == []
    monkeypatch.setattr(config, "STANDARDS", False)
    assert asyncio.run(autoship.apply_standards(ctx("own"))) == []


def test_check_against_moysklad(monkeypatch):
    import moysklad_api as api

    async def sp(q, limit=5):
        base = ["Frozen 500мл.", "Птичье молоко Шоколадный 380г", "Смесь"]
        return [{"name": n} for n in base if q.lower().split()[0][:4] in n.lower()]
    monkeypatch.setattr(api, "search_products", sp)
    res = {r["name"]: r for r in asyncio.run(standards.check_against_moysklad())}
    assert res["Frozen 500мл."]["ok"] and res["Смесь"]["ok"]
    bad = res["Птичье молоко Шоколадм 380г"]                      # Excel'dagi xato nom
    assert not bad["ok"] and "Птичье молоко Шоколадный 380г" in bad["suggestions"]
    assert not res["Лёд"]["ok"] and res["Лёд"]["suggestions"] == []


def test_comment_items_parse_and_match(monkeypatch):
    import comment_items as ci
    import moysklad_api as api
    got = {i["raw"]: i for i in ci.parse_comment("Кола 0.5 24шт\n+18 1 блок\nСалат 4 вида, Помидор 1 кг\nХод дог хлеб 5")}
    assert (got["Кола 0.5 24шт"]["name"], got["Кола 0.5 24шт"]["qty"], got["Кола 0.5 24шт"]["unit"]) == ("Кола 0.5", 24, "шт")
    assert got["+18 1 блок"]["name"] == "+18" and got["Помидор 1 кг"]["qty"] == 1
    assert "Ход дог хлеб 5" in got and "Салат 4 вида" in got

    async def sp(q, limit=5):
        base = ["Кола 0.5л", "Кола 1.5л", "Помидор", "Салат Цезарь"]
        return [{"id": n, "name": n, "meta": {"href": "x/" + n}} for n in base if q.lower().split()[0][:3] in n.lower()]

    async def uoms(): return {}
    import abarot
    monkeypatch.setattr(api, "search_products", sp)
    monkeypatch.setattr(abarot, "_uoms", uoms)
    res = {r["raw"]: r for r in asyncio.run(ci.preview("Кола 0.5 24шт\nПомидор 1 кг\nГарила 1 блок"))}
    assert res["Кола 0.5 24шт"]["matches"][0]["name"] == "Кола 0.5л"             # 1.5л emas
    assert res["Помидор 1 кг"]["status"] == "ok"
    assert res["Гарила 1 блок"]["status"] == "none"
