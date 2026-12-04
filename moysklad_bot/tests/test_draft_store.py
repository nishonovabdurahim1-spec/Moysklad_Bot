import asyncio
import time

import pytest

import draft_store as ds
from tests.helpers import ms_row


def run(coro):
    return asyncio.run(coro)


# ---------- miqdor ----------
@pytest.mark.parametrize("raw,expected", [
    (10, 10), ("10", 10), ("2,5", 2.5), (3.0, 3), (None, 1), ("abc", 1), (0, 1), (-4, 1),
    ("10 dona", 1), (float("inf"), 1), (float("nan"), 1),
])
def test_to_quantity(raw, expected):
    assert ds.to_quantity(raw) == expected


# ---------- qoralama hayoti ----------
def test_create_get_delete():
    did, d = ds.create_draft("demand")
    assert ds.get_draft(did) is d and d["busy"] is False
    ds.delete_draft(did)
    assert ds.get_draft(did) is None
    ds.delete_draft(did)  # ikkinchi marta xato bermasligi kerak


def test_old_drafts_purged():
    old_id, old = ds.create_draft("demand")
    old["created"] = time.time() - ds._DRAFT_TTL - 1
    new_id, _ = ds.create_draft("supply")
    assert ds.get_draft(old_id) is None and ds.get_draft(new_id) is not None


# ---------- tashkilot / ombor ----------
def test_no_defaults_when_multiple(fake_ms):
    _, d = ds.create_draft("loss")
    run(ds.apply_defaults(d, 1))
    assert d["organization_id"] is None and d["store_id"] is None
    assert d["payment_attr"] is None  # 'loss' hujjatida maydon yo'q


def test_single_org_store_autoselected(fake_ms):
    fake_ms["orgs"] = fake_ms["orgs"][:1]
    fake_ms["stores"] = fake_ms["stores"][:1]
    _, d = ds.create_draft("loss")
    run(ds.apply_defaults(d, 1))
    assert (d["organization_id"], d["store_id"]) == ("O1", "S1")


def test_archived_excluded(fake_ms):
    fake_ms["orgs"][1]["archived"] = True
    items = run(ds.get_catalog("org"))
    assert [i["id"] for i in items] == ["O1"]


def test_selection_is_remembered_per_user(fake_ms):
    _, d = ds.create_draft("loss")
    assert run(ds.select_option("org", "O2", d, 1))
    assert run(ds.select_option("store", "S2", d, 1))
    assert (d["organization_name"], d["store_name"]) == ("Org Two", "Second")

    _, d2 = ds.create_draft("loss")
    run(ds.apply_defaults(d2, 1))
    assert (d2["organization_id"], d2["store_id"]) == ("O2", "S2")

    _, d3 = ds.create_draft("loss")          # boshqa foydalanuvchi — ta'sirlanmaydi
    run(ds.apply_defaults(d3, 2))
    assert d3["organization_id"] is None


def test_select_unknown_option_rejected(fake_ms):
    _, d = ds.create_draft("loss")
    assert run(ds.select_option("org", "NOPE", d, 1)) is False
    assert d["organization_id"] is None


def test_saved_choice_ignored_if_deleted_in_moysklad(fake_ms):
    _, d = ds.create_draft("loss")
    run(ds.select_option("org", "O2", d, 1))
    ds.clear_caches()
    fake_ms["orgs"] = [ms_row("organization", "O1", "Org One"), ms_row("organization", "O3", "Org 3")]
    _, d2 = ds.create_draft("loss")
    run(ds.apply_defaults(d2, 1))
    assert d2["organization_id"] is None


def test_moysklad_failure_does_not_crash(monkeypatch):
    from moysklad_api import MoySkladError

    async def boom(*a, **k): raise MoySkladError("down")
    monkeypatch.setattr(ds, "list_organizations", boom)
    monkeypatch.setattr(ds, "list_stores", boom)
    monkeypatch.setattr(ds, "list_attributes", boom)
    _, d = ds.create_draft("demand")
    run(ds.apply_defaults(d, 1))
    assert d["organization_id"] is None and d["payment_attr"] is None
    assert run(ds.select_option("org", "O1", d, 1)) is False


# ---------- to'lov turi ----------
def test_payment_all_five_options_and_default(fake_ms):
    pay = run(ds.get_payment_options("demand"))
    assert [o["name"] for o in pay["options"]] == [
        "Без оплаты", "Оплата на карту", "Оплата наличными", "Оплачено", "Перечисление"]
    assert pay["required"] is True

    _, d = ds.create_draft("demand")
    run(ds.apply_defaults(d, 1))
    assert d["payment_name"] == "Без оплаты" and d["payment_meta"]["type"] == "customentity"
    assert d["payment_attr"]["type"] == "attributemetadata"

    assert run(ds.select_payment(d, "v4")) and d["payment_name"] == "Перечисление"
    assert run(ds.select_payment(d, "zzz")) is False and d["payment_name"] == "Перечисление"


def test_payment_absent_for_other_doc_types(fake_ms):
    assert run(ds.get_payment_options("supply")) is None


def test_payment_attr_name_case_insensitive(fake_ms, monkeypatch):
    monkeypatch.setattr(ds, "PAYMENT_ATTR_NAME", "ТИП ОПЛАТЫ")
    assert run(ds.get_payment_options("demand")) is not None


def test_non_customentity_attr_ignored(fake_ms, monkeypatch):
    async def attrs(dt): return [{"name": "Тип оплаты", "type": "string", "meta": {}}]
    monkeypatch.setattr(ds, "list_attributes", attrs)
    assert run(ds.get_payment_options("demand")) is None


# ---------- kontragent ----------
def test_counterparty_exact_match_preferred(fake_ms):
    fake_ms["counterparties"]["akmal"] = [
        ms_row("counterparty", "C1", "Akmal Savdo"), ms_row("counterparty", "C2", "Akmal")]
    _, d = ds.create_draft("demand")
    assert run(ds.resolve_counterparty(d, "akmal")) is True
    assert d["counterparty_id"] == "C2" and d["counterparty_name"] == "Akmal"


def test_counterparty_fallback_first_and_notfound(fake_ms):
    fake_ms["counterparties"]["ali"] = [ms_row("counterparty", "C9", "Ali Valiyev")]
    _, d = ds.create_draft("demand")
    assert run(ds.resolve_counterparty(d, "ali")) is True and d["counterparty_id"] == "C9"
    _, d2 = ds.create_draft("demand")
    assert run(ds.resolve_counterparty(d2, "yo'q")) is False
    assert d2["counterparty_name"] == "yo'q" and d2["counterparty_id"] is None
    assert run(ds.resolve_counterparty(d2, "")) is False


# ---------- mahsulotlar ----------
def test_resolve_items_single_exact_multiple_none(fake_ms):
    fake_ms["products"]["fanta"] = [ms_row("product", "P1", "Fanta 0.5", salePrices=[{"value": 500000}])]
    fake_ms["products"]["cola"] = [ms_row("product", "P2", "Cola 0.5"), ms_row("product", "P3", "Cola 1.5")]
    fake_ms["products"]["pepsi"] = [ms_row("product", "P4", "Pepsi"), ms_row("product", "P5", "Pepsi Max")]
    _, d = ds.create_draft("demand")
    run(ds.resolve_items(d, [
        {"name": "fanta", "quantity": "10"},
        {"name": "cola", "quantity": 2},
        {"name": "pepsi", "quantity": 1},      # aniq nom mos -> avtomatik
        {"name": "yo'q", "quantity": 1},
        {"name": "  ", "quantity": 1},          # bo'sh nom tashlab ketiladi
    ]))
    by_name = {i["name"]: i for i in d["items"]}
    assert by_name["Fanta 0.5"]["quantity"] == 10 and by_name["Fanta 0.5"]["price"] == 5000
    assert "Pepsi" in by_name and by_name["Pepsi"]["product_id"] == "P4"
    queries = {u["query"]: u for u in d["unresolved"]}
    assert set(queries) == {"cola", "yo'q"}
    assert len(queries["cola"]["options"]) == 2 and queries["yo'q"]["options"] == []


def test_resolve_items_resets_previous_state(fake_ms):
    _, d = ds.create_draft("demand")
    d["items"] = [{"x": 1}]
    d["unresolved"] = [{"y": 1}]
    run(ds.resolve_items(d, []))
    assert d["items"] == [] and d["unresolved"] == []


def test_add_resolved_item():
    _, d = ds.create_draft("demand")
    ds.add_resolved_item(d, {"name": "N", "price": 7, "product_id": "P"}, 3, "kg")
    assert d["items"] == [{"name": "N", "quantity": 3, "unit": "kg", "price": 7,
                           "product_id": "P", "matched": True}]


# ---------- MoySklad xatolariga chidamlilik ----------
def test_missing_customentity_does_not_crash(fake_ms, monkeypatch):
    """«Тип оплаты» spravochnigi 404 bersa — None qaytadi (xato emas), boshqa narsalarga halal bermaydi."""
    import asyncio
    import draft_store
    from moysklad_api import MoySkladNotFound

    async def boom(href): raise MoySkladNotFound("404")
    monkeypatch.setattr(draft_store, "list_custom_entity_values", boom)
    assert asyncio.run(draft_store.get_payment_options("demand")) is None
    # qisqa muddat eslab qolinadi: ikkinchi chaqiruv MoySklad'ga bormaydi
    monkeypatch.setattr(draft_store, "list_custom_entity_values", lambda h: (_ for _ in ()).throw(AssertionError("so'ralmasligi kerak")))
    assert asyncio.run(draft_store.get_payment_options("demand")) is None


def test_stale_cache_used_when_moysklad_down(fake_ms, monkeypatch):
    import asyncio
    import draft_store
    from moysklad_api import MoySkladError

    first = asyncio.run(draft_store.get_catalog("org"))
    async def down(): raise MoySkladError("503")
    monkeypatch.setattr(draft_store, "list_organizations", down)
    assert asyncio.run(draft_store.get_catalog("org", refresh=True)) == first
