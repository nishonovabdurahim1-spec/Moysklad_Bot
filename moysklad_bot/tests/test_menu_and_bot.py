import asyncio
from unittest.mock import AsyncMock

import bot
from handlers import common


def run(coro):
    return asyncio.run(coro)


def flat(kb):
    return [b for row in kb.inline_keyboard for b in row]


def test_menu_without_webapp_url(monkeypatch):
    monkeypatch.setattr(common, "WEBAPP_URL", "")
    btns = flat(common.main_menu_kb())
    assert not any(b.web_app for b in btns) and len(btns) == 6


def test_menu_with_webapp_url_puts_app_button_first(monkeypatch):
    monkeypatch.setattr(common, "WEBAPP_URL", "https://bot.example.com")
    kb = common.main_menu_kb()
    first = kb.inline_keyboard[0]
    assert len(first) == 1 and first[0].web_app.url == "https://bot.example.com"
    assert len(flat(kb)) == 7
    assert all(b.callback_data for b in flat(kb)[1:])


def test_menu_button_not_set_without_url(monkeypatch):
    monkeypatch.setattr(bot.config, "WEBAPP_URL", "")
    b = AsyncMock()
    run(bot.setup_menu_button(b))
    b.set_chat_menu_button.assert_not_awaited()


def test_menu_button_set_with_url(monkeypatch):
    monkeypatch.setattr(bot.config, "WEBAPP_URL", "https://bot.example.com")
    b = AsyncMock()
    run(bot.setup_menu_button(b))
    mb = b.set_chat_menu_button.await_args.kwargs["menu_button"]
    assert mb.web_app.url == "https://bot.example.com"


def test_menu_button_failure_does_not_crash_bot(monkeypatch):
    monkeypatch.setattr(bot.config, "WEBAPP_URL", "http://not-https")
    b = AsyncMock()
    b.set_chat_menu_button.side_effect = RuntimeError("Bad Request: invalid url")
    run(bot.setup_menu_button(b))   # istisno ko'tarilmasligi kerak


def test_web_server_serves_health(monkeypatch):
    """start_web_server haqiqiy portda /health ga javob beradi."""
    import socket
    import aiohttp

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    monkeypatch.setattr(bot.config, "PORT", port)

    async def go():
        runner = await bot.start_web_server()
        try:
            async with aiohttp.ClientSession() as sess:
                async with sess.get(f"http://127.0.0.1:{port}/health") as r:
                    return r.status, await r.text()
        finally:
            await runner.cleanup()
    assert run(go()) == (200, "ok")
