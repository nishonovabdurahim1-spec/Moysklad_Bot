"""Guruh: bir odamning ketma-ket xabarlari bitta zakaz, tahrirlangan xabar, zakaz qatorlarini yangilash."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import config
import draft_store
import group_orders as go
import moysklad_api
from handlers import guruh

GROUP = -1003333


def run(coro):
    return asyncio.run(coro)


def gm(mid, text="", uid=555):
    return guruh.GroupMsg(chat_id=GROUP, chat_title="Mijozlar", message_id=mid, sender_id=uid, sender_name="Ali", text=text)


def fake_bot():
    sent = []

    async def send_message(uid, text, reply_markup=None, **kw):
        sent.append({"uid": uid, "text": text, "kb": reply_markup})
        return SimpleNamespace(message_id=len(sent), answer=AsyncMock())
    return SimpleNamespace(send_message=send_message, sent=sent)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    monkeypatch.setattr(config, "GROUP_NOTIFY_IDS", {1})
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "test")
    guruh._seen.clear()
    guruh._buffers.clear()
    guruh._records.clear()
    guruh._updates.clear()

    async def build_draft(parsed, **kw):
        did, d = draft_store.create_draft("customerorder")
        d.update(items=[{"name": i["name"], "quantity": i.get("quantity", 1), "product_id": "P", "price": 1}
                        for i in parsed["items"]], unresolved=[], organization_id="O", store_id="S",
                 counterparty_id="C", counterparty_name="Bahor")
        return did, d
    monkeypatch.setattr(go, "build_draft", build_draft)


def test_split_messages_become_one_order(monkeypatch):
    monkeypatch.setattr(config, "GROUP_MERGE_SEC", 30)
    detect = AsyncMock(return_value={"is_order": True, "items": [{"name": "Пломбир", "quantity": 10}]})
    monkeypatch.setattr(go, "detect_text", detect)
    bot = fake_bot()

    async def scenario():
        await guruh.process_text(bot, gm(1, "Bahor do'koni"))       # miqdorsiz — yolg'iz bo'lsa AI'ga bormasdi
        await guruh.process_text(bot, gm(2, "Пломбир 10 ta"))
        assert detect.await_count == 0                               # hali kutilyapti
        await guruh.flush(bot, (GROUP, 555))
    run(scenario())
    assert detect.await_count == 1
    assert detect.await_args.args[0] == "Bahor do'koni\nПломбир 10 ta"
    assert "(2 ta xabar)" in bot.sent[0]["text"]


def test_several_photos_go_in_one_ai_call(monkeypatch):
    monkeypatch.setattr(config, "GROUP_MERGE_SEC", 30)
    det = AsyncMock(return_value={"is_order": False, "items": []})
    monkeypatch.setattr(go, "detect_images", det)
    bot = fake_bot()

    async def scenario():
        await guruh.process_image(bot, gm(1), "AAA", "image/jpeg")
        await guruh.process_image(bot, gm(2, "shu"), "BBB", "image/jpeg")
        await guruh.flush(bot, (GROUP, 555))
    run(scenario())
    assert det.await_args.args[0] == [("AAA", "image/jpeg"), ("BBB", "image/jpeg")]


def test_edit_before_order_resends_updated_draft(monkeypatch):
    detect = AsyncMock(side_effect=[{"is_order": True, "items": [{"name": "Пломбир", "quantity": 10}]},
                                    {"is_order": True, "items": [{"name": "Пломбир", "quantity": 12}]}])
    monkeypatch.setattr(go, "detect_text", detect)
    bot = fake_bot()
    run(guruh.process_text(bot, gm(1, "Пломбир 10")))
    run(guruh.process_edit(bot, gm(1, "Пломбир 12")))
    assert "tahrirlandi" in bot.sent[-1]["text"] and detect.await_count == 2
    run(guruh.process_edit(bot, gm(1, "Пломбир 12")))                # matn o'zgarmagan — jim
    assert detect.await_count == 2


def test_edit_after_order_offers_update_and_replaces_positions(monkeypatch):
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "auto")
    monkeypatch.setattr(go, "auto_problems", lambda d: [])
    monkeypatch.setattr(go, "create_order", AsyncMock(return_value={"id": "ORD1", "name": "00077"}))
    detect = AsyncMock(side_effect=[{"is_order": True, "items": [{"name": "Пломбир", "quantity": 10}]},
                                    {"is_order": True, "items": [{"name": "Пломбир", "quantity": 15}]}])
    monkeypatch.setattr(go, "detect_text", detect)
    bot = fake_bot()
    run(guruh.process_text(bot, gm(1, "Пломбир 10")))
    assert "Zakaz yaratildi" in bot.sent[0]["text"]
    run(guruh.process_edit(bot, gm(1, "Пломбир 15")))
    msg = bot.sent[-1]
    assert "№00077 uchun xabar tahrirlandi" in msg["text"]
    rep = AsyncMock()
    monkeypatch.setattr(moysklad_api, "replace_positions", rep)
    data = msg["kb"].inline_keyboard[0][0].callback_data
    cbm = SimpleNamespace(edit_reply_markup=AsyncMock(), answer=AsyncMock())
    run(guruh.cb_update_order(SimpleNamespace(data=data, answer=AsyncMock(), message=cbm)))
    assert rep.await_args.args[:2] == ("customerorder", "ORD1")
    assert rep.await_args.args[2][0]["quantity"] == 15


def test_edit_of_unseen_message_is_checked_as_new(monkeypatch):
    detect = AsyncMock(return_value={"is_order": False, "items": []})
    monkeypatch.setattr(go, "detect_text", detect)
    run(guruh.process_edit(fake_bot(), gm(9, "Эскимо 5 ta")))
    assert detect.await_count == 1


def test_replace_positions_restores_old_on_failure(monkeypatch):
    calls = []

    async def req(method, path, *, params=None, json_body=None):
        calls.append((method, path, json_body))
        if method == "GET":
            return {"rows": [{"meta": {"href": "h1"}, "quantity": 2, "price": 500, "assortment": {"meta": {"href": "a1"}}}]}
        if path.endswith("/positions") and json_body and json_body[0].get("assortment", {}).get("meta", {}).get("href") != "a1":
            raise moysklad_api.MoySkladError("yomon")
        return {}
    monkeypatch.setattr(moysklad_api, "_request", req)
    with pytest.raises(moysklad_api.MoySkladError):
        run(moysklad_api.replace_positions("customerorder", "X", [{"product_id": "P1", "quantity": 3}]))
    assert calls[1][1].endswith("/positions/delete")
    assert calls[-1][2][0]["assortment"]["meta"]["href"] == "a1"       # eski qator qaytarildi


def test_reader_passes_edits(monkeypatch):
    import user_reader
    monkeypatch.setattr(go, "watched_chats", lambda: {GROUP})
    pe = AsyncMock()
    monkeypatch.setattr(guruh, "process_edit", pe)
    sender = SimpleNamespace(id=555, first_name="Ali", last_name=None, username=None, bot=False)
    ev = SimpleNamespace(chat_id=GROUP, out=False, raw_text="Пломбир 12", message=SimpleNamespace(id=4),
                         get_sender=AsyncMock(return_value=sender),
                         get_chat=AsyncMock(return_value=SimpleNamespace(title="Mijozlar", username=None)))
    run(user_reader._on_edit(ev, "BOT"))
    assert pe.await_args.args[1].text == "Пломбир 12"
