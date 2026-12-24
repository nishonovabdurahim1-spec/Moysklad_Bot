"""Guruhlarni o'qishning ishonchliligi: o'zi tekshirish (poll), qayta ishga tushganda oradagi xabarlar,
uzilishda adminga xabar, o'z nakladnoyingiz, katta rasm, AI javobi JSON bo'lmasa, /oqish."""
import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import ai
import config
import database
import group_orders as go
import kirim
import user_reader
from handlers import guruh

GROUP, SNAB = -1001111, -1002222
NOW = datetime.now(UTC).timestamp()


def run(coro):
    return asyncio.run(coro)


def fake_bot():
    sent = []

    async def send_message(chat_id, text, reply_markup=None, **kw):
        sent.append({"chat_id": chat_id, "text": text})
        return SimpleNamespace(message_id=1)
    return SimpleNamespace(send_message=send_message, sent=sent)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    monkeypatch.setattr(config, "GROUP_NOTIFY_IDS", {1})
    monkeypatch.setattr(config, "KIRIM_NOTIFY_IDS", {1})
    monkeypatch.setattr(config, "GROUP_CATCHUP_HOURS", 6)
    monkeypatch.setattr(go, "watched_chats", lambda: {GROUP})
    monkeypatch.setattr(kirim, "watched_chats", lambda: {SNAB})
    user_reader._seen.clear()
    user_reader._profiles.clear()
    user_reader._last_id.clear()
    guruh._alerts.clear()
    guruh._seen.clear()
    with database._conn() as c:
        c.execute("DELETE FROM vil_meta WHERE k LIKE 'tg_last:%'")


def msg(mid, chat=GROUP, text="Пломбир 10 ta", ts=None, out=False, photo=None, uid=555):
    sender = SimpleNamespace(id=uid, first_name="Ali", last_name=None, username=None, bot=False)
    chat_o = SimpleNamespace(id=chat, title="Guruh", username=None)
    return SimpleNamespace(
        id=mid, chat_id=chat, raw_text=text, photo=photo, document=None, out=out,
        date=datetime.fromtimestamp(ts or NOW, UTC),
        get_sender=AsyncMock(return_value=sender), get_chat=AsyncMock(return_value=chat_o),
        download_media=AsyncMock(return_value=b"\xff\xd8jpeg"),
    )


class Client:
    def __init__(self, history):
        self.history = history          # chat -> [msg]
        self.connected = True
        self.disconnect = AsyncMock()

    def is_connected(self):
        return self.connected

    async def get_messages(self, chat, limit=1, min_id=0):
        rows = sorted((m for m in self.history.get(chat, []) if m.id > min_id), key=lambda m: -m.id)
        return rows[:limit]


def test_first_poll_does_not_read_old_messages(monkeypatch):
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)
    c = Client({GROUP: [msg(10), msg(11)], SNAB: []})
    assert run(user_reader.poll_once(1, c, "BOT")) == 0
    seen.assert_not_called()
    assert database.vil_meta_get(f"tg_last:1:{GROUP}") == "11"


def test_poll_catches_missed_messages_in_order(monkeypatch):
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)
    c = Client({GROUP: [msg(10)], SNAB: []})
    run(user_reader.poll_once(1, c, "BOT"))
    c.history[GROUP] += [msg(12, text="Эскимо 5"), msg(11, text="Пломбир 3")]
    assert run(user_reader.poll_once(1, c, "BOT")) == 2
    assert [call.args[1].message_id for call in seen.await_args_list] == [11, 12]
    assert run(user_reader.poll_once(1, c, "BOT")) == 0          # takror o'qilmaydi


def test_restart_reads_messages_posted_while_bot_was_off(monkeypatch):
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)
    database.vil_meta_set(f"tg_last:1:{GROUP}", "20")
    old = NOW - 10 * 3600
    c = Client({GROUP: [msg(20), msg(21, ts=old, text="eski 5 ta"), msg(22, text="Пломбир 4")], SNAB: []})
    assert run(user_reader.poll_once(1, c, "BOT")) == 1          # 10 soatlik eski xabar o'tkazib yuborildi
    assert seen.await_args.args[1].message_id == 22


def test_event_and_poll_do_not_double_process(monkeypatch):
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)
    c = Client({GROUP: [msg(10)], SNAB: []})
    run(user_reader.poll_once(1, c, "BOT"))
    m = msg(11)
    c.history[GROUP].append(m)
    run(user_reader._on_message(user_reader._MsgEvent(m), "BOT"))   # hodisa orqali keldi
    user_reader._note_seen(1, GROUP, 11)
    run(user_reader.poll_once(1, c, "BOT"))
    assert seen.await_count == 1


def test_own_invoice_in_snabjeniya_is_read_but_own_order_text_is_not(monkeypatch):
    inv = AsyncMock()
    txt = AsyncMock()
    import handlers.kirim as kirim_h
    monkeypatch.setattr(kirim_h, "process_image", inv)
    monkeypatch.setattr(guruh, "process_text", txt)
    run(user_reader._on_message(user_reader._MsgEvent(msg(5, chat=SNAB, text="", photo=object(), out=True)), "BOT"))
    run(user_reader._on_message(user_reader._MsgEvent(msg(6, chat=GROUP, out=True)), "BOT"))
    assert inv.await_count == 1
    txt.assert_not_called()


def test_big_image_is_reported_not_dropped_silently(monkeypatch):
    inv = AsyncMock()
    import handlers.kirim as kirim_h
    monkeypatch.setattr(kirim_h, "process_image", inv)
    monkeypatch.setattr(user_reader, "_shrink", lambda data, limit=0: None)
    m = msg(5, chat=SNAB, text="", photo=object())
    m.download_media = AsyncMock(return_value=b"x" * 5_000_000)
    bot = fake_bot()
    run(user_reader._on_message(user_reader._MsgEvent(m), bot))
    inv.assert_not_called()
    assert "juda katta" in bot.sent[0]["text"]


def test_big_image_is_shrunk_when_possible(monkeypatch):
    import io

    from PIL import Image
    inv = AsyncMock()
    import handlers.kirim as kirim_h
    monkeypatch.setattr(kirim_h, "process_image", inv)
    monkeypatch.setattr(user_reader, "_MAX_IMAGE", 200_000)
    buf = io.BytesIO()
    Image.effect_noise((1600, 1600), 90).convert("RGB").save(buf, "PNG")
    m = msg(5, chat=SNAB, text="", photo=object())
    m.download_media = AsyncMock(return_value=buf.getvalue())
    run(user_reader._on_message(user_reader._MsgEvent(m), fake_bot()))
    assert inv.await_count == 1 and inv.await_args.args[3] == "image/jpeg"


def test_watch_reconnects_after_repeated_failures(monkeypatch):
    monkeypatch.setattr(config, "GROUP_POLL_SEC", 0)
    c = Client({})
    c.connected = False
    run(asyncio.wait_for(user_reader._watch(1, c, "BOT"), 2))
    c.disconnect.assert_awaited()


def test_profile_down_and_up_alerts_once(monkeypatch):
    bot = fake_bot()
    run(user_reader._alert_state(bot, 1, "unauthorized", "TG_SESSION eskirgan"))
    run(user_reader._alert_state(bot, 1, "unauthorized", "TG_SESSION eskirgan"))
    assert len(bot.sent) == 1 and "seans ishlamayapti" in bot.sent[0]["text"]
    run(user_reader._alert_state(bot, 1, "ok"))
    run(user_reader._alert_state(bot, 1, "ok"))
    assert len(bot.sent) == 2 and "qayta ulandi" in bot.sent[1]["text"]


def test_reader_alert_throttled(monkeypatch):
    bot = fake_bot()
    run(guruh.reader_alert(bot, "a", key="k"))
    run(guruh.reader_alert(bot, "b", key="k"))
    assert len(bot.sent) == 1


def test_empty_ai_answer_is_an_error_not_silent(monkeypatch):
    monkeypatch.setattr(ai, "ask", AsyncMock(return_value=""))
    with pytest.raises(ai.AIError):
        run(go.detect_text("Пломбир 10"))


def test_broken_json_is_retried(monkeypatch):
    ask = AsyncMock(side_effect=['{"is_order": true, "items": [', '{"is_order": true, "items": [{"name": "Пломбир", "quantity": 10}]}'])
    monkeypatch.setattr(ai, "ask", ask)
    r = run(go.detect_text("Пломбир 10"))
    assert r["is_order"] and r["items"][0]["quantity"] == 10 and ask.await_count == 2


def test_kirim_json_retry(monkeypatch):
    good = '{"is_invoice": true, "supplier": "X", "rows": [{"name": "Сахар", "qty": 2, "price": 5, "total": 10}]}'
    ask = AsyncMock(side_effect=["kechirasiz", good])
    monkeypatch.setattr(ai, "ask", ask)
    inv = run(kirim.read("AAAA"))
    assert inv["is_invoice"] and ask.await_count == 2


@pytest.mark.parametrize("text", ["Zakaz: plombir", "Пломбир шоколадный нужно", "eskimo kerak"])
def test_prefilter_lets_order_words_through(text):
    assert go.worth_checking(text)


def test_status_command(monkeypatch):
    monkeypatch.setattr(ai, "ping", AsyncMock(return_value="Claude (m) ishlayapti, rasm qabul qiladi."))
    guruh.note_ai("kirim", False, "AI kaliti noto'g'ri")
    sent = SimpleNamespace(edit_text=AsyncMock())
    m = SimpleNamespace(answer=AsyncMock(return_value=sent))
    run(guruh.cmd_status(m))
    text = sent.edit_text.await_args.args[0]
    assert "Snabjeniya AI: ❌" in text and "AI sinovi: ✅" in text


def test_unknown_group_refreshes_dialogs_and_other_errors_skip(monkeypatch):
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)

    class C(Client):
        calls = 0

        async def get_messages(self, chat, limit=1, min_id=0):
            if chat == SNAB:
                raise RuntimeError("CHANNEL_PRIVATE")      # guruhdan chiqarilgan: boshqalari o'qilaveradi
            C.calls += 1
            if C.calls == 1:
                raise ValueError("Could not find the input entity")
            return await super().get_messages(chat, limit=limit, min_id=min_id)
    c = C({GROUP: [msg(10)]})
    c.get_dialogs = AsyncMock()
    run(user_reader.poll_once(1, c, "BOT"))
    c.get_dialogs.assert_awaited()
    assert database.vil_meta_get(f"tg_last:1:{GROUP}") == "10"


def test_network_error_propagates_for_reconnect():
    class C(Client):
        async def get_messages(self, chat, limit=1, min_id=0):
            raise ConnectionError("net")
    with pytest.raises(ConnectionError):
        run(user_reader.poll_once(1, C({}), "BOT"))
