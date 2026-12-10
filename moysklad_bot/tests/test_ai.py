"""ai.py testlari: provayder tanlash, Gemini so'rov/javob shakli, qayta urinish, kesh, xato xabarlari."""
import asyncio
import json

import pytest

import ai
import config
import waybill


class Resp:
    def __init__(self, status, text, headers=None):
        self.status, self._t, self.headers = status, text, headers or {}

    async def text(self): return self._t
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


class Session:
    """Ketma-ket javoblar beradi va yuborilgan so'rovlarni eslab qoladi."""
    def __init__(self, resps):
        self.resps, self.calls = list(resps), []

    def post(self, url, headers=None, json=None):
        self.calls.append((url, headers, json))
        return self.resps.pop(0) if len(self.resps) > 1 else self.resps[0]

    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


def use(monkeypatch, *resps):
    sess = Session(resps)
    monkeypatch.setattr(ai.aiohttp, "ClientSession", lambda **k: sess)
    return sess


GEM_OK = json.dumps({"candidates": [{"content": {"parts": [{"text": '{"ok": 1}'}]}}]})
IMG = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}},
       {"type": "text", "text": "o'qi"}]


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setattr(config, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g-key")
    monkeypatch.setattr(config, "GEMINI_MODEL", "gemini-test")


def test_provider_auto_selection(monkeypatch):
    monkeypatch.setattr(config, "AI_PROVIDER", "")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "a")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    assert config.ai_provider() == "anthropic"                      # ikkalasi bor: eskisi saqlanadi
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    assert config.ai_provider() == "gemini"
    monkeypatch.setattr(config, "AI_PROVIDER", "anthropic")
    assert config.ai_provider() == "anthropic"                      # aniq tanlov ustun


def test_validate_requires_key_of_chosen_provider(monkeypatch):
    monkeypatch.setattr(config, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    assert "GEMINI_API_KEY" in config.validate() and "ANTHROPIC_API_KEY" not in config.validate()
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    assert "GEMINI_API_KEY" not in config.validate()


def test_gemini_request_shape_and_reply(monkeypatch, gemini):
    sess = use(monkeypatch, Resp(200, GEM_OK))
    assert asyncio.run(ai.ask("tizim", IMG)) == '{"ok": 1}'
    url, headers, body = sess.calls[0]
    assert "gemini-test:generateContent" in url and headers["x-goog-api-key"] == "g-key"
    assert body["systemInstruction"]["parts"][0]["text"] == "tizim"
    parts = body["contents"][0]["parts"]
    assert parts[0]["inline_data"] == {"mime_type": "image/jpeg", "data": "QUJD"} and parts[1]["text"] == "o'qi"
    assert body["generationConfig"]["responseMimeType"] == "application/json"


def test_retries_on_429_then_succeeds(monkeypatch, gemini):
    sess = use(monkeypatch, Resp(429, "{}"), Resp(503, "{}"), Resp(200, GEM_OK))
    assert asyncio.run(ai.ask("s", [{"type": "text", "text": "x"}])) == '{"ok": 1}' and len(sess.calls) == 3


def test_gives_up_after_retries_with_clear_message(monkeypatch, gemini):
    sess = use(monkeypatch, Resp(429, '{"error":"quota"}'))
    with pytest.raises(ai.AIError, match="limit"):
        asyncio.run(ai.ask("s", [{"type": "text", "text": "x"}]))
    assert len(sess.calls) == 3                                      # 1 + 2 qayta urinish


def test_bad_key_message_and_no_retry(monkeypatch, gemini):
    sess = use(monkeypatch, Resp(400, '{"error":{"message":"API key not valid"}}'))
    with pytest.raises(ai.AIError, match="kaliti noto'g'ri"):
        asyncio.run(ai.ask("s", [{"type": "text", "text": "x"}]))
    assert len(sess.calls) == 1                                      # 400 da qayta urinilmaydi


def test_image_request_is_cached_text_is_not(monkeypatch, gemini):
    sess = use(monkeypatch, Resp(200, GEM_OK))
    asyncio.run(ai.ask("s", IMG))
    asyncio.run(ai.ask("s", IMG))
    assert len(sess.calls) == 1                                      # ikkinchi rasm so'rovi keshdan
    txt = [{"type": "text", "text": "x"}]
    asyncio.run(ai.ask("s", txt))
    asyncio.run(ai.ask("s", txt))
    assert len(sess.calls) == 3                                      # matn so'rovi har safar yuboriladi


def test_blocked_or_empty_gemini_reply(monkeypatch, gemini):
    use(monkeypatch, Resp(200, json.dumps({"promptFeedback": {"blockReason": "SAFETY"}})))
    with pytest.raises(ai.AIError, match="bloklandi"):
        asyncio.run(ai.ask("s", [{"type": "text", "text": "x"}]))
    use(monkeypatch, Resp(200, json.dumps({"candidates": []})))
    with pytest.raises(ai.AIError):
        asyncio.run(ai.ask("s", [{"type": "text", "text": "x"}]))


def test_missing_key_message(monkeypatch):
    monkeypatch.setattr(config, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    with pytest.raises(ai.AIError, match="GEMINI_API_KEY"):
        asyncio.run(ai.ask("s", [{"type": "text", "text": "x"}]))


def test_ping_ok_and_waybill_uses_provider(monkeypatch, gemini):
    use(monkeypatch, Resp(200, GEM_OK))
    assert "Gemini" in asyncio.run(ai.ping()) and "gemini-test" in asyncio.run(ai.ping())
    wb = json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(
        {"to": "ТЕРМИЗ", "date": "07.12.2026", "rows": [{"name": "НОН ГР", "qty": 2, "price": 32000, "total": 64000}]})}]}}]})
    use(monkeypatch, Resp(200, wb))
    assert asyncio.run(waybill.read("QUJD"))["text"] == "НОН ГР 2"


def test_waybill_maps_ai_error(monkeypatch, gemini):
    use(monkeypatch, Resp(401, "{}"))
    with pytest.raises(waybill.WaybillError, match="kaliti"):
        asyncio.run(waybill.read("QUJD"))
