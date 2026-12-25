"""Otgruzka (MoySklad webhook): 429 bo'lsa xato emas — navbatga qo'yiladi va o'zi qayta urinadi."""
import asyncio
from unittest.mock import AsyncMock

import pytest

import autoship
import moysklad_api as api
from webapp import ship_api


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(ship_api, "RATE_RETRY_DELAYS", (0, 0, 0))
    ship_api._rate_retry.clear()
    ship_api._last_error.clear()


def test_429_is_retried_then_succeeds(monkeypatch):
    check = AsyncMock(side_effect=[api.MoySkladRateLimit("limit"), api.MoySkladRateLimit("limit"), "PREVIEW"])
    monkeypatch.setattr(autoship, "check_order", check)
    notify = AsyncMock()
    monkeypatch.setattr(ship_api, "_notify", notify)

    async def go():
        await ship_api.handle_order("BOT", "o1")
        for _ in range(20):
            await asyncio.sleep(0.01)
    asyncio.run(go())
    assert check.await_count == 3
    notify.assert_awaited_once_with("BOT", "PREVIEW", "o1")          # ogohlantirish yo'q, faqat natija


def test_429_gives_up_after_retries_with_hint(monkeypatch):
    monkeypatch.setattr(autoship, "check_order", AsyncMock(side_effect=api.MoySkladRateLimit("So'rovlar limiti (429).")))
    notify = AsyncMock()
    monkeypatch.setattr(ship_api, "_notify", notify)

    async def go():
        await ship_api.handle_order("BOT", "o2")
        for _ in range(30):
            await asyncio.sleep(0.01)
    asyncio.run(go())
    assert notify.await_count == 1
    text = notify.await_args.args[1]
    assert "3 marta qayta urinildi" in text and "Собран" in text


def test_other_errors_still_reported_at_once(monkeypatch):
    monkeypatch.setattr(autoship, "check_order", AsyncMock(side_effect=api.MoySkladError("boshqa xato")))
    notify = AsyncMock()
    monkeypatch.setattr(ship_api, "_notify", notify)
    asyncio.run(ship_api.handle_order("BOT", "o3"))
    assert "boshqa xato" in notify.await_args.args[1]


def test_request_raises_rate_limit_class(monkeypatch):
    class Resp:
        status = 429
        headers = {}

        async def text(self):
            return "{}"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Sess:
        def request(self, *a, **k):
            return Resp()
    monkeypatch.setattr(api, "_get_session", lambda: Sess())
    monkeypatch.setattr(api, "_RATE_LIMIT_DELAYS", (0,))
    with pytest.raises(api.MoySkladRateLimit):
        asyncio.run(api._request("GET", "/entity/customerorder/x"))


def test_failed_order_kept_in_list_and_retry_clears_it(monkeypatch):
    monkeypatch.setattr(autoship, "check_order", AsyncMock(side_effect=api.MoySkladRateLimit("limit")))
    monkeypatch.setattr(ship_api, "_notify", AsyncMock())

    async def go():
        await ship_api.handle_order("BOT", "o9")
        for _ in range(30):
            await asyncio.sleep(0.01)
    asyncio.run(go())
    row = [r for r in ship_api.retry_list() if r["order_id"] == "o9"]
    assert row and row[0]["status"] == "tayyorlanmadi"

    monkeypatch.setattr(autoship, "check_order", AsyncMock(return_value="PREVIEW"))
    monkeypatch.setattr(ship_api.asyncio, "sleep", AsyncMock())
    asyncio.run(ship_api.retry_orders("BOT", ["o9"]))
    assert not [r for r in ship_api.retry_list() if r["order_id"] == "o9"]


def test_resume_picks_only_waiting(monkeypatch):
    ship_api._mark("w1", "kutmoqda", 1)
    ship_api._mark("f1", "tayyorlanmadi", 0, "x")
    got = AsyncMock(return_value=[])
    monkeypatch.setattr(ship_api, "retry_orders", got)
    asyncio.run(ship_api.resume_pending("BOT", delay=0))
    assert got.await_args.args[1] == ["w1"]
    ship_api._unmark("w1"); ship_api._unmark("f1")


def test_stats_counts_429():
    import time
    api._log.clear()
    api._log.append((time.time(), "entity/customerorder", 200))
    api._log.append((time.time(), "entity/customerorder", 429))
    api._log.append((time.time() - 3600, "entity/product", 200))
    st = api.stats(10)
    assert st["total"] == 2 and st["r429"] == 1 and st["top"][0] == ("entity/customerorder", 2)
