"""Guruh zakazlari: nomlarni o'rganish (lug'at), AI'ga katalog, o'xshash nomlar, sinov rejimida o'rgatish."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import ai
import config
import database
import group_learn
import group_orders as go
from handlers import guruh, zakaz


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    monkeypatch.setattr(config, "GROUP_NOTIFY_IDS", {1})
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "test")
    with database._conn() as c:
        c.execute("DELETE FROM vil_meta WHERE k LIKE 'grp_%'")
    guruh._teach.clear()


def test_learn_lookup_forget():
    group_learn.learn("Plombir shok", "P1", "Пломбир шоколадный 80гр")
    assert group_learn.lookup("plombir  SHOK")["id"] == "P1"
    assert group_learn.aliases()[0]["name"] == "Пломбир шоколадный 80гр"
    assert group_learn.forget("plombir shok")
    assert group_learn.lookup("plombir shok") is None


def _patch_resolve(monkeypatch, found: set):
    seen = []

    async def resolve_items(draft, raw):
        seen.extend(r["name"] for r in raw)
        draft["items"] = [{"name": r["name"], "quantity": r.get("quantity", 1), "product_id": "P"} for r in raw if r["name"] in found]
        draft["unresolved"] = [{"query": r["name"], "quantity": 1, "unit": "dona", "options": []} for r in raw if r["name"] not in found]

    async def apply_defaults(draft, uid):
        draft.update(organization_id="O", store_id="S", user_id=uid)

    monkeypatch.setattr(go, "resolve_items", resolve_items)
    monkeypatch.setattr(go, "apply_defaults", apply_defaults)
    monkeypatch.setattr(go, "resolve_counterparty", AsyncMock(return_value=False))
    return seen


def test_learned_name_used_instead_of_text(monkeypatch):
    group_learn.learn("plombir shok", "P1", "Пломбир шоколадный")
    seen = _patch_resolve(monkeypatch, {"Пломбир шоколадный"})
    _, d = run(go.build_draft({"items": [{"name": "Plombir shok", "quantity": 3}]}, sender_id=None, sender_name="",
                              source="g", original=""))
    assert seen == ["Пломбир шоколадный"] and d["learned"] == 1 and not d["unresolved"]


def test_ai_catalog_name_used_only_if_in_catalog(monkeypatch):
    async def names():
        return ["Эскимо Ваниль 70гр"]
    monkeypatch.setattr(group_learn, "product_names", names)
    monkeypatch.setattr(group_learn, "suggestions", AsyncMock(return_value=[]))
    seen = _patch_resolve(monkeypatch, set())
    run(go.build_draft({"items": [{"name": "eskimo vanil", "ms_name": "Эскимо Ваниль 70гр"},
                                  {"name": "xyz", "ms_name": "Uydirma nom"}]},
                       sender_id=None, sender_name="", source="g", original=""))
    assert seen == ["Эскимо Ваниль 70гр", "xyz"]


def test_unresolved_keeps_original_query_and_gets_suggestions(monkeypatch):
    _patch_resolve(monkeypatch, set())
    monkeypatch.setattr(group_learn, "suggestions", AsyncMock(return_value=[{"id": "P9", "name": "Пломбир Шоколад", "score": .8}]))
    monkeypatch.setattr(go, "search_products", AsyncMock(return_value=[
        {"id": "P9", "name": "Пломбир Шоколад", "meta": {"href": "https://x/entity/product/P9"}, "salePrices": []}]))
    _, d = run(go.build_draft({"items": [{"name": "plombir shokolad"}]}, sender_id=None, sender_name="",
                              source="g", original=""))
    u = d["unresolved"][0]
    assert u["query"] == "plombir shokolad" and u["options"][0]["name"] == "Пломбир Шоколад"


def test_catalog_prompt_lists_names(monkeypatch):
    async def names():
        return ["Пломбир 80гр", "Эскимо 70гр"]
    monkeypatch.setattr(group_learn, "product_names", names)
    txt = run(group_learn.catalog_prompt())
    assert "Пломбир 80гр" in txt and "ms_name" in txt


def test_catalog_goes_into_ai_prompt(monkeypatch):
    monkeypatch.setattr(group_learn, "catalog_prompt", AsyncMock(return_value="\nKATALOG: Пломбир"))
    ask = AsyncMock(return_value='{"is_order": false, "items": []}')
    monkeypatch.setattr(ai, "ask", ask)
    run(go.detect_text("Пломбир 5"))
    assert "KATALOG: Пломбир" in ask.await_args.args[0]


def test_pick_in_group_draft_teaches(monkeypatch):
    import draft_store
    did, d = draft_store.create_draft("customerorder")
    d.update(group_source="g", items=[], unresolved=[{"query": "plombir shok", "quantity": 2, "unit": "dona",
                                                      "options": [{"name": "Пломбир Шок", "price": 1, "product_id": "P5"}]}])
    monkeypatch.setattr(zakaz, "_ask_next_unresolved", AsyncMock())
    monkeypatch.setattr(zakaz, "_delete_quietly", AsyncMock())
    cb = SimpleNamespace(data=f"pick:{did}:0", answer=AsyncMock(), message=SimpleNamespace())
    run(zakaz.cb_pick(cb))
    assert group_learn.lookup("plombir shok")["id"] == "P5"
    assert "eslab qolindi" in cb.answer.await_args.args[0]


def test_test_mode_offers_teach_buttons(monkeypatch):
    sent = []

    async def send_message(uid, text, reply_markup=None, **kw):
        sent.append({"text": text, "kb": reply_markup})
        return SimpleNamespace(message_id=1)
    bot = SimpleNamespace(send_message=send_message)
    draft = {"unresolved": [{"query": "plombir shok", "options": [{"name": "Пломбир Шок", "product_id": "P5"}]}]}
    run(guruh.offer_teach(bot, draft))
    btn = sent[0]["kb"].inline_keyboard[0][0]
    cb = SimpleNamespace(data=btn.callback_data, answer=AsyncMock(), message=SimpleNamespace(edit_text=AsyncMock()))
    run(guruh.cb_teach(cb))
    assert group_learn.lookup("plombir shok")["name"] == "Пломбир Шок"


def test_counterparty_text_is_learned_on_create(monkeypatch):
    go.remember_sender({"group_cp_text": "Bahor", "counterparty_id": "C1", "counterparty_name": "Магазин Бахор"})
    assert group_learn.lookup_counterparty("bahor")["id"] == "C1"


def test_alias_commands(monkeypatch):
    group_learn.learn("plombir shok", "P1", "Пломбир")
    m = SimpleNamespace(answer=AsyncMock())
    run(guruh.cmd_aliases(m))
    assert "plombir shok" in m.answer.await_args.args[0]
    run(guruh.cmd_alias_delete(m, SimpleNamespace(args="plombir shok")))
    assert group_learn.lookup("plombir shok") is None
