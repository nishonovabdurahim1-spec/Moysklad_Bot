"""Qoldiq ro'yxatini tenglashtirish: parser (haqiqiy ro'yxat), moslash, reja, hujjatlar."""
import asyncio
import os

import pytest

import comment_items
import moysklad_api as api
import stock_sync as ss

LIST = os.path.join(os.path.dirname(__file__), "data", "ostatka_list.txt")


def run(c):
    return asyncio.run(c)


def text():
    with open(LIST, encoding="utf-8") as f:
        return f.read()


# ---------- parser ----------
def test_real_list_is_detected_and_parsed():
    t = text()
    assert ss.looks_like_stock_list(t)
    rows = ss.parse_stock_list(t)
    parsed = [r for r in rows if r.qty is not None]
    assert len(parsed) == 66
    bad = {r.raw: r.problem for r in rows if r.qty is None}
    assert len(bad) == 5 and any("Рангли" in k and v == "unparsed" for k, v in bad.items())


@pytest.mark.parametrize("line,name,qty,unit", [
    ("Клубника-34 дона", "Клубника", 34, "дона"),
    ("Ваниль- 11дона", "Ваниль", 11, "дона"),
    ("Персик 12 дона", "Персик", 12, "дона"),
    ("Кофе 3в 1. 17 почка", "Кофе 3в 1", 17, "почка"),
    ("Салфетка настольная 60. 20 почка", "Салфетка настольная 60", 20, "почка"),
    ("Джус боллы Клубника 3 кг. - 1 дона", "Джус боллы Клубника 3 кг", 1, "дона"),
    ("Орех Арахис 8 кг", "Орех Арахис", 8, "кг"),
    ("Салфетка простой.0 дона", "Салфетка простой", 0, "дона"),
    ("Мусорный пакет маленький- 20 дон", "Мусорный пакет маленький", 20, "дон"),
    ("Клубника-0дона", "Клубника", 0, "дона"),
])
def test_line_parsing(line, name, qty, unit):
    (r,) = ss.parse_stock_list(line)
    assert (r.name, r.qty, r.unit) == (name, qty, unit)


def test_sections_and_prefix():
    rows = ss.parse_stock_list("СИРОБЛАР\nКлубника-1 дона\nВИЛЛИ ВОНКА СИРОБЛАР\nВишня-2 дона\nХОЗ ТОВАРЛАР\nГубка-3 дона")
    assert [r.section for r in rows] == ["СИРОБЛАР", "ВИЛЛИ ВОНКА СИРОБЛАР", "ХОЗ ТОВАРЛАР"]
    assert [ss.section_prefix(r.section) for r in rows] == ["Сироп", "Вилли Вонка Сироп", ""]


def test_normal_order_text_is_not_a_stock_list():
    assert not ss.looks_like_stock_list("Кола 0.5 24шт\nФанта 1л 10шт\nСпрайт 12шт\nДобрый день")
    assert not ss.looks_like_stock_list("Остаток нет")


# ---------- moslash + reja ----------
class Catalog:
    """Soxta MoySklad: nom -> (id, status)."""
    def __init__(self, table):
        self.table = table

    async def match_line(self, item):
        for key, (pid, st, name) in self.table.items():
            if key in item["name"].lower():
                return {**item, "status": st, "matches": [{"id": pid, "name": name, "uom": "шт", "score": 0.95 if st == "ok" else 0.7}]}
        return {**item, "status": "none", "matches": []}


@pytest.fixture
def catalog(monkeypatch):
    cat = Catalog({
        "сироп клубника": ("p1", "ok", "Сироп Клубника"),
        "сироп вишня": ("p2", "ok", "Сироп Вишня"),
        "гель": ("p3", "ok", "Гель для посуды"),
        "мята": ("p4", "maybe", "Сироп Мята 1л"),
        "губка": ("p3", "ok", "Гель для посуды"),            # ataylab dublikat
    })
    monkeypatch.setattr(comment_items, "match_line", cat.match_line)
    return cat


def _rows():
    return ss.parse_stock_list("СИРОБЛАР\nКлубника-34 дона\nВишня-4 дона\nМята-5 дона\nЛимон-3 дона\nХОЗ ТОВАРЛАР\nГель-5 дона\nГубка-9 дона\nЧековая бумага")


def test_match_and_plan(catalog):
    rows = _rows()
    run(ss.match_items(rows))
    plan = ss.build_plan(rows, {"p1": 40.0, "p2": 4.0, "p3": 2.0, "p4": 1.0})
    assert [(r.product_name, r.diff) for r in plan.loss] == [("Сироп Клубника", -6.0)]       # 40 -> 34: ortig'i spisanie
    assert [(r.product_name, r.diff) for r in plan.enter] == [("Гель для посуды", 3.0)]      # 2 -> 5: kami oprixodovanie
    assert [r.product_name for r in plan.same] == ["Сироп Вишня"]                               # 4 == 4
    assert [r.name for r in plan.maybe] == ["Мята"]                                             # aniq emas — kiritilmaydi
    assert [r.name for r in plan.none] == ["Лимон"]
    assert [r.name for r in plan.skipped] == ["Чековая бумага"]
    assert [r.name for r in plan.duplicates] == ["Губка"]                                       # bir mahsulotga ikkinchi qator


def test_include_maybe_adds_uncertain_rows(catalog):
    rows = _rows()
    run(ss.match_items(rows))
    plan = ss.build_plan(rows, {"p1": 40.0, "p2": 4.0, "p3": 2.0, "p4": 1.0}, include_maybe=True)
    assert "Сироп Мята 1л" in [r.product_name for r in plan.enter] and not plan.maybe


def test_missing_stock_row_counts_as_zero(catalog):
    rows = ss.parse_stock_list("СИРОБЛАР\nКлубника-3 дона")
    run(ss.match_items(rows))
    plan = ss.build_plan(rows, {})
    assert plan.enter and plan.enter[0].diff == 3.0


def test_section_prefix_is_used_in_search(monkeypatch):
    seen = []

    async def ml(item):
        seen.append(item["name"])
        return {**item, "status": "none", "matches": []}
    monkeypatch.setattr(comment_items, "match_line", ml)
    rows = ss.parse_stock_list("СИРОБЛАР\nКлубника-1 дона\nВИЛЛИ ВОНКА СИРОБЛАР\nВишня-2 дона\nХОЗ ТОВАРЛАР\nГубка-3 дона")
    run(ss.match_items(rows))
    assert sorted(seen) == ["Вилли Вонка Сироп Вишня", "Губка", "Сироп Клубника"]


# ---------- hujjatlar ----------
def test_apply_creates_loss_and_enter_with_positive_quantities(monkeypatch, catalog):
    calls = []

    async def create(doc_type, org, store, items, **kw):
        calls.append((doc_type, org, store, items, kw.get("description")))
        return {"name": f"{doc_type}-1"}

    async def req(method, path, **kw):
        return {"buyPrice": {"value": 450000}}
    monkeypatch.setattr(api, "create_document", create)
    monkeypatch.setattr(api, "_request", req)
    rows = _rows()
    run(ss.match_items(rows))
    plan = ss.build_plan(rows, {"p1": 40.0, "p2": 4.0, "p3": 2.0})
    res = run(ss.apply_plan(plan, "ORG", "STORE", "izoh"))
    assert res["errors"] == [] and res["loss"]["name"] == "loss-1" and res["enter"]["name"] == "enter-1"
    loss = next(c for c in calls if c[0] == "loss")
    enter = next(c for c in calls if c[0] == "enter")
    assert loss[3] == [{"product_id": "p1", "quantity": 6.0}]                       # spisanie miqdori musbat
    assert enter[3] == [{"product_id": "p3", "quantity": 3.0, "price": 4500.0}]    # kirim narxi buyPrice'dan (kopeykadan so'mga)
    assert loss[1:3] == ("ORG", "STORE") and loss[4] == "izoh"


def test_enter_failure_is_reported_and_loss_is_kept(monkeypatch, catalog):
    async def create(doc_type, *a, **k):
        if doc_type == "enter":
            raise api.MoySkladError("narx majburiy")
        return {"name": "loss-9"}

    async def req(*a, **k):
        return {}
    monkeypatch.setattr(api, "create_document", create)
    monkeypatch.setattr(api, "_request", req)
    rows = _rows()
    run(ss.match_items(rows))
    res = run(ss.apply_plan(ss.build_plan(rows, {"p1": 40.0, "p3": 2.0}), "O", "S", "c"))
    assert res["loss"] and res["enter"] is None and "Оприходование" in res["errors"][0]


def test_nothing_to_change_creates_nothing(monkeypatch, catalog):
    async def create(*a, **k):
        raise AssertionError("hujjat yaratilmasligi kerak")
    monkeypatch.setattr(api, "create_document", create)
    rows = ss.parse_stock_list("СИРОБЛАР\nВишня-4 дона")
    run(ss.match_items(rows))
    res = run(ss.apply_plan(ss.build_plan(rows, {"p2": 4.0}), "O", "S", "c"))
    assert res == {"loss": None, "enter": None, "errors": []}


def test_enter_document_type_is_allowed_without_agent(monkeypatch):
    sent = {}

    async def req(method, path, *, params=None, json_body=None):
        sent.update(method=method, path=path, body=json_body)
        return {"name": "1"}
    monkeypatch.setattr(api, "_request", req)
    run(api.create_document("enter", "O", "S", [{"product_id": "p", "quantity": 2, "price": 10}]))
    assert sent["path"] == "/entity/enter" and "agent" not in sent["body"] and sent["body"]["positions"][0]["price"] == 1000
