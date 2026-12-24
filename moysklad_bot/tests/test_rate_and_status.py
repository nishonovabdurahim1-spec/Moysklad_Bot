"""MoySklad tezlik cheklovi va /oqish darrov javob berishi."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import ai
import moysklad_api
from handlers import guruh


def test_throttle_limits_requests_per_window(monkeypatch):
    monkeypatch.setattr(moysklad_api, "RATE_MAX", 5)
    monkeypatch.setattr(moysklad_api, "RATE_WINDOW", 0.3)

    async def go():
        moysklad_api._stamps.clear()
        t0 = time.monotonic()
        for _ in range(11):
            await moysklad_api._throttle()
        return time.monotonic() - t0
    assert asyncio.run(go()) >= 0.55                       # 11 ta so'rov: 3 ta oyna


def test_pause_after_429_blocks_everyone(monkeypatch):
    async def go():
        loop = asyncio.get_running_loop()
        moysklad_api._pause_until["t"] = loop.time() + 0.2
        t0 = time.monotonic()
        await moysklad_api._throttle()
        return time.monotonic() - t0
    assert asyncio.run(go()) >= 0.18


def test_status_answers_first_then_edits(monkeypatch):
    async def slow_ping():
        await asyncio.sleep(0.05)
        return "ok"
    monkeypatch.setattr(ai, "ping", slow_ping)
    monkeypatch.setattr(ai, "voice_ping", AsyncMock(return_value="✅ Gemini"))
    sent = SimpleNamespace(edit_text=AsyncMock())
    m = SimpleNamespace(answer=AsyncMock(return_value=sent))
    asyncio.run(guruh.cmd_status(m))
    assert "tekshirilmoqda" in m.answer.await_args.args[0]
    assert "AI sinovi: ✅ ok" in sent.edit_text.await_args.args[0]
    # 5 daqiqa ichida qayta — darrov, keshdan
    m2 = SimpleNamespace(answer=AsyncMock())
    asyncio.run(guruh.cmd_status(m2))
    assert m2.answer.await_count == 1 and "AI sinovi: ✅ ok" in m2.answer.await_args.args[0]


def test_status_check_timeout(monkeypatch):
    async def hang():
        await asyncio.sleep(5)
    monkeypatch.setattr(guruh, "CHECK_TIMEOUT", 0.05)
    monkeypatch.setattr(ai, "ping", hang)
    monkeypatch.setattr(ai, "voice_ping", hang)
    res = asyncio.run(guruh.run_checks())
    assert all("javob kelmadi" in r for r in res)
