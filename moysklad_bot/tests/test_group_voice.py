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
    monkeypatch.setattr(config, "VOICE_CHAIN", "")
    monkeypatch.setattr(config, "VOICE_CHAT_MODEL", "")
    monkeypatch.setattr(config, "GEMINI_VOICE_MODELS", "")
    monkeypatch.setattr(ai, "VOICE_RETRY_DELAYS", (0, 0))
    ai._VOICE_SKIP.clear()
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
    assert ai.voice_backends() == ["chat"] and ai.voice_chat_model() == "ag/gemini-3-flash"
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    assert ai.voice_backends() == ["chat", "gemini"]
    monkeypatch.setattr(config, "VOICE_API_KEY", "v")
    assert ai.voice_backends() == ["whisper", "chat", "gemini"]
    monkeypatch.setattr(config, "VOICE_CHAIN", "gemini,chat")
    assert ai.voice_backends() == ["gemini", "chat"]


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
    sent = SimpleNamespace(edit_text=AsyncMock())
    m = SimpleNamespace(answer=AsyncMock(return_value=sent))
    run(guruh.cmd_status(m))
    assert "Ovozli xabarlar: ❌ HTTP 400: yomon" in sent.edit_text.await_args.args[0]


def test_anymodel_chat_audio_used_first(monkeypatch):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "k")
    monkeypatch.setattr(config, "OPENAI_BASE_URL", "https://anymodel.org/v1")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(ai, "_to_mp3", AsyncMock(return_value=None))
    post = AsyncMock(return_value=(200, json.dumps({"choices": [{"message": {"content": "Пломбир 5"}}]}), None))
    monkeypatch.setattr(ai, "_post", post)
    assert run(ai.transcribe(b"OggS", "audio/ogg")) == "Пломбир 5"
    url, _, body = post.await_args.args
    assert url == "https://anymodel.org/v1/chat/completions" and body["model"] == "ag/gemini-3-flash"
    part = body["messages"][0]["content"][1]
    assert part["type"] == "input_audio" and part["input_audio"]["format"] == "ogg"


def test_chat_unsupported_falls_back_to_gemini_and_is_skipped(monkeypatch):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "k")
    monkeypatch.setattr(config, "OPENAI_BASE_URL", "https://anymodel.org/v1")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(ai, "_to_mp3", AsyncMock(return_value=b"mp3"))
    gem_ok = (200, json.dumps({"candidates": [{"content": {"parts": [{"text": "Эскимо 3"}]}}]}), None)
    post = AsyncMock(side_effect=[(400, json.dumps({"error": {"message": "audio not supported"}}), None), gem_ok, gem_ok])
    monkeypatch.setattr(ai, "_post", post)
    assert run(ai.transcribe(b"OggS")) == "Эскимо 3"
    assert "chat" in ai._VOICE_SKIP
    assert run(ai.transcribe(b"OggS")) == "Эскимо 3"                 # chat endi sinalmaydi
    assert post.await_count == 3


def test_gemini_busy_retries_then_second_model(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    busy = (503, json.dumps({"error": {"message": "This model is currently experiencing high demand."}}), None)
    ok = (200, json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}), None)
    post = AsyncMock(side_effect=[busy, busy, busy, ok])
    monkeypatch.setattr(ai, "_post", post)
    assert run(ai.transcribe(b"x")) == "ok"
    urls = [c.args[0] for c in post.await_args_list]
    assert config.GEMINI_MODEL in urls[0] and "gemini-flash-lite-latest" in urls[3]


def test_voice_ping_lists_each(monkeypatch):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "k")
    monkeypatch.setattr(config, "OPENAI_BASE_URL", "https://anymodel.org/v1")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    busy = (503, json.dumps({"error": {"message": "busy"}}), None)
    post = AsyncMock(side_effect=[(200, json.dumps({"choices": [{"message": {"content": ""}}]}), None)] + [busy] * 6)
    monkeypatch.setattr(ai, "_post", post)
    out = run(ai.voice_ping())
    assert out.startswith("✅ anymodel.org (ag/gemini-3-flash)") and "❌ Gemini" in out
    assert post.await_args_list[0].args[2]["messages"][0]["content"][1]["input_audio"]["format"] == "wav"
