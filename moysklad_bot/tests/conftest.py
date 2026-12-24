"""Test sozlamalari: sozta (soxta) muhit o'zgaruvchilari, vaqtinchalik baza, soxta MoySklad."""
import os
import sys
import tempfile
from pathlib import Path

# config import qilinishidan OLDIN o'rnatilishi shart
_TMP = tempfile.mkdtemp()
os.environ.update(
    TELEGRAM_BOT_TOKEN="1:test",
    MOYSKLAD_TOKEN="ms-test",
    ANTHROPIC_API_KEY="ak-test",
    ADMIN_IDS="1,2",
    DB_PATH=str(Path(_TMP) / "test.db"),
    DEFAULT_ORGANIZATION_ID="",
    DEFAULT_STORE_ID="",
    PAYMENT_ATTR_NAME="Тип оплаты",
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

import database  # noqa: E402
import draft_store  # noqa: E402


from tests.helpers import PAYMENT_NAMES, ms_row  # noqa: E402


@pytest.fixture(autouse=True)
def no_retry_sleep(monkeypatch):
    """MoySklad qayta urinishlari testlarda kutib o'tirmasin."""
    import moysklad_api
    monkeypatch.setattr(moysklad_api, "_RETRY_DELAYS", (0, 0, 0))
    monkeypatch.setattr(moysklad_api, "_RATE_LIMIT_DELAYS", (0, 0, 0, 0, 0, 0))


@pytest.fixture(autouse=True)
def ai_fast(monkeypatch):
    """AI qayta urinishlari kutmasin, kesh testlar orasida tozalansin."""
    import ai
    monkeypatch.setattr(ai, "RETRY_DELAYS", (0, 0))
    ai._CACHE.clear()


@pytest.fixture(autouse=True)
def clean_state():
    database.init_db()
    draft_store._drafts.clear()
    draft_store.clear_caches()
    import sqlite3
    with sqlite3.connect(os.environ["DB_PATH"]) as c:
        c.execute("DELETE FROM user_settings")
        c.execute("DELETE FROM standards")
        c.execute("DELETE FROM vil_items")
        c.execute("DELETE FROM vil_branches")
        c.execute("DELETE FROM vil_meta")
        c.execute("DELETE FROM comment_aliases")
        c.execute("DELETE FROM box_sizes")
        c.execute("DELETE FROM chain_products")
        c.execute("DELETE FROM excel_orders")
    import standards
    standards.reset_cache()
    import viloyat
    viloyat.clear_cache()
    yield


@pytest.fixture
def fake_ms(monkeypatch):
    """draft_store ichidagi MoySklad chaqiruvlarini soxta ma'lumot bilan almashtiradi."""
    state = {
        "orgs": [ms_row("organization", "O1", "Org One"), ms_row("organization", "O2", "Org Two")],
        "stores": [ms_row("store", "S1", "Main"), ms_row("store", "S2", "Second")],
        "products": {},           # qidiruv matni -> [rows]
        "counterparties": {},     # qidiruv matni -> [rows]
        "payment_attr": True,
    }

    async def orgs(): return state["orgs"]
    async def stores(): return state["stores"]

    async def attrs(doc_type):
        if doc_type == "demand" and state["payment_attr"]:
            return [{"name": "Тип оплаты", "type": "customentity", "required": True,
                     "meta": {"href": "https://api/attr/1", "type": "attributemetadata"},
                     "customEntityMeta": {"href": "https://api/ctx/customEntities/CE1"}}]
        return []

    async def values(href):
        return [ms_row("customentity", f"v{i}", n) for i, n in enumerate(PAYMENT_NAMES)]

    async def products(q, limit=5): return state["products"].get(q, [])
    async def cps(q, limit=5): return state["counterparties"].get(q, [])

    monkeypatch.setattr(draft_store, "list_organizations", orgs)
    monkeypatch.setattr(draft_store, "list_stores", stores)
    monkeypatch.setattr(draft_store, "list_attributes", attrs)
    monkeypatch.setattr(draft_store, "list_custom_entity_values", values)
    monkeypatch.setattr(draft_store, "search_products", products)
    monkeypatch.setattr(draft_store, "search_counterparty", cps)
    return state


@pytest.fixture(autouse=True)
def no_group_catalog(monkeypatch):
    """Guruh zakazlari: AI'ga beriladigan MoySklad katalogi testlarda bo'sh (tarmoqqa chiqilmaydi)."""
    import group_learn

    async def empty():
        return []
    monkeypatch.setattr(group_learn, "product_names", empty)
    monkeypatch.setattr(group_learn, "counterparty_names", empty)


@pytest.fixture(autouse=True)
def no_group_merge(monkeypatch):
    """Guruh xabarlari testlarda darrov o'qiladi (ketma-ket xabarlarni kutish o'chiq)."""
    import config
    monkeypatch.setattr(config, "GROUP_MERGE_SEC", 0)


@pytest.fixture(autouse=True)
def fast_status(monkeypatch):
    """/oqish sinov keshi testlar orasida tozalanadi; MoySklad tezlik cheklovi testlarni sekinlashtirmaydi."""
    import moysklad_api
    from handlers import guruh
    guruh._checks.clear()
    monkeypatch.setattr(moysklad_api, "RATE_MAX", 10_000)
    moysklad_api._pause_until["t"] = 0.0
