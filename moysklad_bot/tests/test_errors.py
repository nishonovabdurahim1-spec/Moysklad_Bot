"""Kutilmagan xato: bot indamay qolmasdan foydalanuvchiga xabar beradi."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from handlers.errors import on_error


def run(c):
    return asyncio.run(c)


def test_message_update_gets_error_reply():
    msg = SimpleNamespace(answer=AsyncMock())
    ev = SimpleNamespace(exception=KeyError("x<b>"), update=SimpleNamespace(message=msg, callback_query=None))
    assert run(on_error(ev)) is True
    text = msg.answer.call_args.args[0]
    assert "Kutilmagan xato" in text and "KeyError" in text and "<b>" not in text.replace("<code>", "").replace("</code>", "")


def test_callback_update_answers_callback_and_message():
    cb = SimpleNamespace(answer=AsyncMock(), message=SimpleNamespace(answer=AsyncMock()))
    ev = SimpleNamespace(exception=RuntimeError("boom"), update=SimpleNamespace(message=None, callback_query=cb))
    assert run(on_error(ev)) is True
    cb.answer.assert_awaited()
    cb.message.answer.assert_awaited()


def test_failure_to_notify_does_not_raise():
    msg = SimpleNamespace(answer=AsyncMock(side_effect=RuntimeError("telegram down")))
    ev = SimpleNamespace(exception=ValueError("v"), update=SimpleNamespace(message=msg, callback_query=None))
    assert run(on_error(ev)) is True
