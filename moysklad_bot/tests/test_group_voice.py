"""Guruh: ovozli zakazlar (ovoz -> matn -> zakaz)."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import ai
import config
import group_orders as go
import user_reader
from handlers import guruh

GROUP = -1004444


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    monkeypatch.setattr(config, "GROUP_NOTIFY_IDS", {1})
    monkeypatch.setattr(config, "VOICE_API_KEY", "")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(go, "watched_chats", lambda: {GROUP})
    import kirim
    monkeypatch.setattr(kirim, "watched_chats", lambda: set())
    user_reader._seen.clear()
    guruh._alerts.clear()


def voice_event(caption=""):
    sender = SimpleNamespace(id=555, first_name="Ali", last_name=None, username=None, bot=False)
    return SimpleNamespace(chat_id=GROUP, raw_text=caption, photo=None, out=False,
                           voice=SimpleNamespace(mime_type="audio/ogg"),
                           message=SimpleNamespace(id=3, date=None),
                           get_sender=AsyncMock(return_value=sender),
                           get_chat=AsyncMock(return_value=SimpleNamespace(title="Mijozlar", username=None)),
                           download_media=AsyncMock(return_value=b"OggS..."))


def test_backend_order(monkeypatch):
    assert ai.voice_backend() is None
    monkeypatch.setattr(config, "OPENAI_API_KEY", "k")
    monkeypatch.setattr(config, "OPENAI_BASE_URL", "https://anymodel.org/v1")
    assert ai.voice_backend() is None                               # AnyModel kabi shlyuzda Whisper bo'lmasligi mumkin
    monkeypatch.setattr(config, "OPENAI_BASE_URL", "https://api.openai.com/v1")
    assert ai.voice_backend() == "openai"
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    assert ai.voice_backend() == "gemini"
    monkeypatch.setattr(config, "VOICE_API_KEY", "v")
    assert ai.voice_backend() == "whisper"


def test_gemini_transcribe(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    post = AsyncMock(return_value=(200, json.dumps({"candidates": [{"content": {"parts": [{"text": "Пломбир 10 та"}]}}]}), None))
    monkeypatch.setattr(ai, "_post", post)
    assert run(ai.transcribe(b"x")) == "Пломбир 10 та"
    assert post.await_args.args[2]["contents"][0]["parts"][0]["inline_data"]["mime_type"] == "audio/ogg"


def test_voice_message_becomes_text_order(monkeypatch):
    monkeypatch.setattr(config, "VOICE_API_KEY", "v")
    monkeypatch.setattr(ai, "_whisper", AsyncMock(return_value="Bahor do'koniga plombir 10 ta"))
    pt = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", pt)
    run(user_reader._on_message(voice_event(), "BOT"))
    assert pt.await_args.args[1].text == "[ovozli xabar] Bahor do'koniga plombir 10 ta"


def test_voice_without_key_alerts_admin(monkeypatch):
    sent = []

    async def send_message(uid, text, **kw):
        sent.append(text)
    pt = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", pt)
    run(user_reader._on_message(voice_event(), SimpleNamespace(send_message=send_message)))
    pt.assert_not_called()
    assert "ovozli xabar" in sent[0] and "GEMINI_API_KEY" in sent[0]


def test_error_says_what_failed(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g-secret-key-123")
    raw = json.dumps({"error": {"code": 400, "message": "Invalid value at 'contents[0].parts[0]' key=g-secret-key-123",
                                "status": "INVALID_ARGUMENT"}})
    monkeypatch.setattr(ai, "_post", AsyncMock(return_value=(400, raw, None)))
    with pytest.raises(ai.AIError) as e:
        run(ai.transcribe(b"x"))
    msg = str(e.value)
    assert "HTTP 400" in msg and config.GEMINI_MODEL in msg and "Invalid value" in msg and "g-secret-key-123" not in msg


def test_location_not_supported(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    raw = json.dumps({"error": {"code": 400, "message": "User location is not supported for the API use.",
                                "status": "FAILED_PRECONDITION"}})
    monkeypatch.setattr(ai, "_post", AsyncMock(return_value=(400, raw, None)))
    with pytest.raises(ai.AIError) as e:
        run(ai.voice_ping())
    assert "hududingizdan ishlamaydi" in str(e.value)


def test_voice_ping_ok(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(ai, "_post", AsyncMock(return_value=(200, "{}", None)))
    assert "Gemini" in run(ai.voice_ping())


def test_status_shows_voice_error(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(ai, "ping", AsyncMock(return_value="ok"))
    monkeypatch.setattr(ai, "voice_ping", AsyncMock(side_effect=ai.AIError("HTTP 400: yomon")))
    m = SimpleNamespace(answer=AsyncMock())
    run(guruh.cmd_status(m))
    assert "Ovozli xabarlar: ❌ HTTP 400: yomon" in m.answer.await_args.args[0]
