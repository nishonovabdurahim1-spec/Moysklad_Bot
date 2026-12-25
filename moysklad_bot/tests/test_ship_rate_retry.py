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


def test_429_stays_queued_quietly(monkeypatch):
    monkeypatch.setattr(autoship, "check_order", AsyncMock(side_effect=api.MoySkladRateLimit("So'rovlar limiti (429).")))
    notify = AsyncMock()
    monkeypatch.setattr(ship_api, "_notify", notify)

    async def go():
        await ship_api.handle_order("BOT", "o2")
        for _ in range(30):
            await asyncio.sleep(0.01)
    asyncio.run(go())
    assert notify.await_count == 0                                    # har bir zakazga ogohlantirish yo'q
    row = [r for r in ship_api.retry_list() if r["order_id"] == "o2"][0]
    assert row["status"] == "kutmoqda"
    ship_api._unmark("o2")


def test_resume_gives_up_after_a_day_with_one_message(monkeypatch):
    import time
    ship_api._mark("old1", "kutmoqda", 6, "429")
    ship_api._mark("old2", "kutmoqda", 6, "429")
    for oid in ("old1", "old2"):
        r = [x for x in ship_api.retry_list() if x["order_id"] == oid][0]
        import json
        ship_api.database.vil_meta_set(ship_api.RETRY_PREFIX + oid, json.dumps({**{k: v for k, v in r.items() if k != "order_id"},
                                                                              "first": time.time() - 25 * 3600}))
    notify = AsyncMock()
    monkeypatch.setattr(ship_api, "_notify", notify)
    monkeypatch.setattr(ship_api, "retry_orders", AsyncMock())
    asyncio.run(ship_api.resume_pending("BOT", delay=0))
    assert notify.await_count == 1 and "2 ta zakaz" in notify.await_args.args[1]
    assert all(r["status"] == "tayyorlanmadi" for r in ship_api.retry_list() if r["order_id"] in ("old1", "old2"))
    ship_api._unmark("old1"); ship_api._unmark("old2")


def test_webhook_updates_of_one_order_are_coalesced(monkeypatch):
    calls = []

    async def slow(bot, oid, attempt=0):
        calls.append(oid)
        await asyncio.sleep(0.05)
    monkeypatch.setattr(ship_api, "handle_order", slow)

    async def go():
        t = asyncio.create_task(ship_api._handle_coalesced("BOT", "x1"))
        await asyncio.sleep(0.01)
        for _ in range(5):                       # 5 ta webhook ish davomida keldi
            ship_api._again.add("x1")
        await t
    asyncio.run(go())
    assert calls == ["x1", "x1"]                 # 6 emas, 2 marta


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
    assert row and row[0]["status"] == "kutmoqda"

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


def test_note_429_keeps_code():
    api._note_429("/entity/customerorder/abc", '{"errors":[{"code":1049,"error":"Превышено ограничение"}]}',
                  {"X-RateLimit-Remaining": "0"})
    assert api.last_429["code"] == 1049 and api.last_429["remaining"] == "0"


def test_stats_counts_429():
    import time
    api._log.clear()
    api._log.append((time.time(), "entity/customerorder", 200))
    api._log.append((time.time(), "entity/customerorder", 429))
    api._log.append((time.time() - 3600, "entity/product", 200))
    st = api.stats(10)
    assert st["total"] == 2 and st["r429"] == 1 and st["top"][0] == ("entity/customerorder", 2)


def test_retry_cmd_shows_list_then_runs_on_press(monkeypatch):
    from handlers import ship_cb
    order = {"id": "s" * 36, "name": "20600", "agent": "Cafe", "moment": "2026-12-25 10:00", "sum": 150000.0}
    monkeypatch.setattr(autoship, "collected_without_demand", AsyncMock(return_value=[order]))
    got = AsyncMock()
    monkeypatch.setattr(ship_api, "retry_orders", got)
    msg = AsyncMock()
    msg.bot = "BOT"
    msg.chat.id = 7
    asyncio.run(ship_cb.cmd_ship_retry(msg, None))
    assert got.await_count == 0                                  # tugma bosilmaguncha hech narsa qilinmaydi
    text = msg.answer.await_args.args[0]
    assert "20600" in text and "Cafe" in text

    cb = AsyncMock()
    cb.data = "srq:go"
    cb.message = msg
    asyncio.run(ship_cb.cb_ship_retry.__wrapped__(cb) if hasattr(ship_cb.cb_ship_retry, "__wrapped__")
                else ship_cb.cb_ship_retry(cb))
    assert got.await_args.args[1] == ["s" * 36]


def test_retry_cmd_with_ids_runs_at_once(monkeypatch):
    from handlers import ship_cb
    got = AsyncMock()
    monkeypatch.setattr(ship_api, "retry_orders", got)
    msg = AsyncMock()
    msg.bot = "BOT"
    cmd = AsyncMock()
    cmd.args = "a" * 36
    asyncio.run(ship_cb.cmd_ship_retry(msg, cmd))
    assert got.await_args.args[1] == ["a" * 36]


def test_batch_keeps_orders_on_429(monkeypatch):
    monkeypatch.setattr(ship_api, "BATCH_EVERY", 0)
    calls = []

    async def brief(ids):
        calls.append(ids)
        if len(calls) == 1:
            raise api.MoySkladRateLimit("429")
        return {i: {"collected": False, "has_demand": False} for i in ids}
    monkeypatch.setattr(autoship, "orders_state_brief", brief)
    monkeypatch.setattr(ship_api.database, "ship_forget", lambda oid: None)
    slept = []

    async def fake_sleep(t):
        slept.append(t)
        if len(slept) > 4:
            raise asyncio.CancelledError
    monkeypatch.setattr(ship_api.asyncio, "sleep", fake_sleep)
    ship_api._pending.clear()
    ship_api._pending["q1"] = 1.0
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(ship_api._batch_loop("BOT"))
    assert len(calls) >= 2 and slept[1] >= 5          # 429 dan keyin kutdi va qayta urindi
    assert "q1" not in ship_api._pending
