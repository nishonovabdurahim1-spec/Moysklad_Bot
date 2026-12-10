"""OpenAI-mos provayder (AnyModel, OpenRouter, ...), zaxira zanjiri, /ai_test va rasm handlerlari."""
import asyncio
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import ai
import config
import order_parser
from handlers import ai_test, zakaz
from tests.test_ai import GEM_OK, IMG, Resp, use

OAI_OK = json.dumps({"choices": [{"message": {"content": '{"ok": 2}'}, "finish_reason": "stop"}]})
ANT_OK = json.dumps({"content": [{"type": "text", "text": '{"ok": 3}'}]})
TXT = [{"type": "text", "text": "x"}]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def oai(monkeypatch):
    monkeypatch.setattr(config, "AI_PROVIDER", "openai")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "o-key")
    monkeypatch.setattr(config, "OPENAI_BASE_URL", "https://anymodel.org/v1")
    monkeypatch.setattr(config, "OPENAI_MODEL", "vision-test")
    monkeypatch.setattr(config, "AI_FALLBACK", "")


# ---------- so'rov va javob shakli ----------
def test_openai_request_shape_and_reply(monkeypatch, oai):
    sess = use(monkeypatch, Resp(200, OAI_OK))
    assert run(ai.ask("tizim", IMG)) == '{"ok": 2}'
    url, headers, body = sess.calls[0]
    assert url == "https://anymodel.org/v1/chat/completions" and headers["Authorization"] == "Bearer o-key"
    assert body["model"] == "vision-test" and body["max_tokens"] >= 4096 and "max_completion_tokens" not in body
    assert body["messages"][0] == {"role": "system", "content": "tizim"}
    parts = body["messages"][1]["content"]
    assert parts[0] == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}}
    assert parts[1] == {"type": "text", "text": "o'qi"}


def test_openai_full_url_is_normalized_and_official_uses_completion_tokens(monkeypatch, oai):
    monkeypatch.setattr(config, "OPENAI_BASE_URL", "https://api.openai.com/v1/chat/completions/")
    sess = use(monkeypatch, Resp(200, OAI_OK))
    run(ai.ask("s", TXT))
    url, _, body = sess.calls[0]
    assert url == "https://api.openai.com/v1/chat/completions"
    assert "max_completion_tokens" in body and "max_tokens" not in body


def test_openai_reply_variants(monkeypatch, oai):
    parts = json.dumps({"choices": [{"message": {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}}]})
    use(monkeypatch, Resp(200, parts))
    assert run(ai.ask("s", TXT)) == "ab"
    use(monkeypatch, Resp(200, json.dumps({"choices": [{"message": {"content": "x"}, "finish_reason": "content_filter"}]})))
    with pytest.raises(ai.AIError, match="bloklandi"):
        run(ai.ask("s", TXT))
    use(monkeypatch, Resp(200, json.dumps({"choices": []})))
    with pytest.raises(ai.AIError):
        run(ai.ask("s", TXT))
    use(monkeypatch, Resp(200, json.dumps({"error": {"message": "Incorrect API key provided"}})))
    with pytest.raises(ai.AIError, match="OPENAI_API_KEY"):
        run(ai.ask("s", TXT))                                   # 200 bilan qaytgan xato ham tushunarli


def test_openai_error_messages(monkeypatch, oai):
    cases = [(401, "{}", "OPENAI_API_KEY"), (402, "{}", "mablag'"), (429, "{}", "limit"), (404, "{}", "OPENAI_BASE_URL"),
             (413, "{}", "katta"), (400, '{"error":"this model does not support image input"}', "rasm o'qiy olmaydi")]
    for status, raw, expect in cases:
        use(monkeypatch, Resp(status, raw))
        with pytest.raises(ai.AIError, match=expect):
            run(ai.ask("s", TXT))


def test_openai_missing_key(monkeypatch, oai):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    with pytest.raises(ai.AIError, match="OPENAI_API_KEY"):
        run(ai.ask("s", TXT))


# ---------- tanlash va validatsiya ----------
def test_auto_selection_with_openai_only(monkeypatch):
    monkeypatch.setattr(config, "AI_PROVIDER", "")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "o")
    assert config.ai_provider() == "openai" and config.ai_configured() == ["openai"]
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    assert config.ai_provider() == "anthropic" and config.ai_configured() == []


def test_validate_asks_openai_key(monkeypatch, oai):
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    missing = config.validate()
    assert "OPENAI_API_KEY" in missing and "ANTHROPIC_API_KEY" not in missing
    monkeypatch.setattr(config, "OPENAI_API_KEY", "o")
    assert "OPENAI_API_KEY" not in config.validate()


def test_chain_modes(monkeypatch):
    monkeypatch.setattr(config, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "a")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "o")
    for mode, expect in [("", ["gemini"]), ("off", ["gemini"]), ("auto", ["gemini", "anthropic", "openai"]),
                         ("openai,gemini,xxx", ["gemini", "openai"])]:
        monkeypatch.setattr(config, "AI_FALLBACK", mode)
        assert config.ai_chain() == expect, mode
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(config, "AI_FALLBACK", "openai")
    assert config.ai_chain() == ["gemini"]                       # kaliti yo'q provayder zanjirga kirmaydi


# ---------- zaxira zanjiri ----------
def chain_setup(monkeypatch, fallback):
    monkeypatch.setattr(config, "AI_PROVIDER", "anthropic")
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "a")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "o")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "OPENAI_BASE_URL", "https://anymodel.org/v1")
    monkeypatch.setattr(config, "AI_FALLBACK", fallback)


def test_fallback_used_when_primary_fails(monkeypatch):
    chain_setup(monkeypatch, "auto")
    sess = use(monkeypatch, Resp(401, "{}"), Resp(200, OAI_OK))
    assert run(ai.ask("s", IMG)) == '{"ok": 2}'
    assert "anthropic.com" in sess.calls[0][0] and "anymodel.org" in sess.calls[1][0]


def test_no_fallback_when_off(monkeypatch):
    chain_setup(monkeypatch, "")
    sess = use(monkeypatch, Resp(401, "{}"), Resp(200, OAI_OK))
    with pytest.raises(ai.AIError, match="ANTHROPIC_API_KEY"):
        run(ai.ask("s", TXT))
    assert len(sess.calls) == 1


def test_all_providers_fail_message_mentions_all(monkeypatch):
    chain_setup(monkeypatch, "auto")
    use(monkeypatch, Resp(401, "{}"), Resp(402, "{}"))
    with pytest.raises(ai.AIError) as e:
        run(ai.ask("s", TXT))
    assert "ANTHROPIC_API_KEY" in str(e.value) and "mablag'" in str(e.value) and "OpenAI-mos" in str(e.value)


def test_fallback_result_is_cached_for_images(monkeypatch):
    chain_setup(monkeypatch, "auto")
    sess = use(monkeypatch, Resp(401, "{}"), Resp(200, OAI_OK))
    run(ai.ask("s", IMG))
    run(ai.ask("s", IMG))
    assert len(sess.calls) == 2                                  # 2-rasm so'rovi keshdan: yangi chaqiruv yo'q


# ---------- /ai_test ----------
def fake_message():
    return SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=1))


def test_ai_test_reports_each_provider(monkeypatch):
    chain_setup(monkeypatch, "auto")
    use(monkeypatch, Resp(401, "{}"), Resp(200, OAI_OK))          # Claude kaliti noto'g'ri, OpenAI-mos ishlaydi
    m = fake_message()
    run(ai_test.cmd_ai_test(m))
    out = m.answer.await_args_list[-1].args[0]
    assert "❌ [asosiy] Claude" in out and "ANTHROPIC_API_KEY" in out
    assert "✅ [zaxira] OpenAI-mos (anymodel.org) (gpt-4o-mini)" in out or "✅ [zaxira] OpenAI-mos (anymodel.org)" in out


def test_ai_test_without_any_key(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setattr(config, k, "")
    m = fake_message()
    run(ai_test.cmd_ai_test(m))
    assert "OPENAI_API_KEY" in m.answer.await_args.args[0]


# ---------- rasm handlerlari ----------
def fake_bot():
    return SimpleNamespace(get_file=AsyncMock(return_value=SimpleNamespace(file_path="p")),
                           download_file=AsyncMock(return_value=io.BytesIO(b"IMG")))


def image_msg(**kw):
    base = dict(answer=AsyncMock(), caption=None, from_user=SimpleNamespace(id=1), photo=None, document=None)
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def parsed_spy(monkeypatch):
    parse = AsyncMock(return_value={"direction": "demand", "items": []})
    monkeypatch.setattr(zakaz, "parse_image_order", parse)
    monkeypatch.setattr(zakaz, "_process_parsed", AsyncMock())
    return parse


def test_photo_caption_is_passed_to_ai(parsed_spy):
    msg = image_msg(photo=[SimpleNamespace(file_id="small"), SimpleNamespace(file_id="big")], caption="Akmal uchun")
    run(zakaz.on_photo_order(msg, fake_bot()))
    parsed_spy.assert_awaited_once()
    assert parsed_spy.await_args.kwargs == {"media_type": "image/jpeg", "caption": "Akmal uchun"}
    zakaz._process_parsed.assert_awaited_once()


def test_image_document_png_is_read(parsed_spy):
    doc = SimpleNamespace(file_id="d", mime_type="image/png", file_size=1000)
    bot = fake_bot()
    run(zakaz.on_image_document(image_msg(document=doc), bot))
    bot.get_file.assert_awaited_once_with("d")
    assert parsed_spy.await_args.kwargs["media_type"] == "image/png"


def test_image_document_unsupported_or_huge(parsed_spy):
    m = image_msg(document=SimpleNamespace(file_id="d", mime_type="image/heic", file_size=10))
    run(zakaz.on_image_document(m, fake_bot()))
    assert "JPG yoki PNG" in m.answer.await_args.args[0]
    m = image_msg(document=SimpleNamespace(file_id="d", mime_type="image/png", file_size=9_000_000))
    run(zakaz.on_image_document(m, fake_bot()))
    assert "katta" in m.answer.await_args.args[0]
    parsed_spy.assert_not_awaited()


def test_ai_error_is_shown_to_user(monkeypatch):
    monkeypatch.setattr(zakaz, "parse_image_order", AsyncMock(side_effect=ai.AIError("AI hisobida mablag' tugagan.")))
    process = AsyncMock()
    monkeypatch.setattr(zakaz, "_process_parsed", process)
    m = image_msg(photo=[SimpleNamespace(file_id="x")])
    run(zakaz.on_photo_order(m, fake_bot()))
    assert "mablag' tugagan" in m.answer.await_args.args[0]
    process.assert_not_awaited()


def test_parse_image_order_adds_caption_block(monkeypatch):
    seen = {}

    async def fake_ask(system, blocks, max_tokens=4096):
        seen["blocks"] = blocks
        return '{"direction":"demand","items":[{"name":"Fanta","quantity":2}]}'

    monkeypatch.setattr(order_parser.ai, "ask", fake_ask)
    out = run(order_parser.parse_image_order("QUJD", "image/png", caption="Bahor do'koni"))
    assert out["items"][0]["name"] == "Fanta"
    assert seen["blocks"][0]["source"]["media_type"] == "image/png" and "Bahor do'koni" in seen["blocks"][1]["text"]
    run(order_parser.parse_image_order("QUJD"))
    assert "izoh" not in seen["blocks"][1]["text"]


def test_gemini_provider_still_works_with_openai_key_present(monkeypatch):
    monkeypatch.setattr(config, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "o")
    monkeypatch.setattr(config, "AI_FALLBACK", "")
    sess = use(monkeypatch, Resp(200, GEM_OK))
    assert run(ai.ask("s", TXT)) == '{"ok": 1}' and "generativelanguage" in sess.calls[0][0]


def test_image_document_routing_and_access():
    """Fayl sifatida yuborilgan rasm adminga yetib boradi, begonaga yetmaydi; rasm bo'lmagan fayl e'tiborsiz."""
    from aiogram import Bot, Dispatcher
    from aiogram.dispatcher.event.bases import UNHANDLED
    from aiogram.types import Chat, Document, Message, Update, User

    from handlers import all_routers

    dp = Dispatcher()
    for r in all_routers:
        dp.include_router(r)
    bot = Bot("1:test")

    def feed(uid, mime):
        msg = Message(message_id=1, date=0, chat=Chat(id=uid, type="private"), from_user=User(id=uid, is_bot=False, first_name="x"),
                      document=Document(file_id="d", file_unique_id="d", mime_type=mime, file_size=10))
        return run(dp.feed_update(bot, Update(update_id=1, message=msg)))

    zakaz_calls = AsyncMock()
    mp = pytest.MonkeyPatch()
    try:
        assert feed(99, "image/png") is UNHANDLED                # begona foydalanuvchi
        assert feed(1, "application/pdf") is UNHANDLED           # rasm emas
        assert feed(1, None) is UNHANDLED                        # tur noma'lum
        mp.setattr(zakaz, "_order_from_image", zakaz_calls)
        assert feed(1, "image/png") is not UNHANDLED
    finally:
        mp.undo()
        for r in all_routers:                                    # routerlar umumiy: boshqa testlar ham ulay olsin
            r._parent_router = None
    zakaz_calls.assert_awaited_once()
