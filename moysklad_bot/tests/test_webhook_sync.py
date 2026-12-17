"""sync_webhooks: server manzili o'zgarganda MoySklad webhook'lari yangi manzilga ko'chadi."""
import asyncio

import config
import moysklad_api as api
from handlers import ship_cb

BASE = "https://api.moysklad.ru/api/remap/1.2/entity/webhook/"


def _row(i, url, action):
    return {"meta": {"href": BASE + i}, "url": url, "action": action, "entityType": "customerorder"}


def _setup(monkeypatch, rows, url="https://new.example", secret="s3cret"):
    monkeypatch.setattr(config, "WEBAPP_URL", url)
    monkeypatch.setattr(config, "WEBHOOK_SECRET", secret)
    calls = {"create": [], "delete": []}

    async def list_webhooks():
        return rows

    async def create_webhook(u, action, entity):
        calls["create"].append((u, action, entity))

    async def delete_webhook(i):
        calls["delete"].append(i)

    monkeypatch.setattr(api, "list_webhooks", list_webhooks)
    monkeypatch.setattr(api, "create_webhook", create_webhook)
    monkeypatch.setattr(api, "delete_webhook", delete_webhook)
    return calls


def test_moves_old_webhooks_to_new_url(monkeypatch):
    old = "https://moysklad-bot.onrender.com/ms-webhook?secret=s3cret"
    rows = [_row("a", old, "UPDATE"), _row("b", old, "CREATE"),
            _row("c", "https://other.app/hook", "UPDATE")]
    calls = _setup(monkeypatch, rows)
    msg = asyncio.run(ship_cb.sync_webhooks())
    new = "https://new.example/ms-webhook?secret=s3cret"
    assert calls["create"] == [(new, "UPDATE", "customerorder"), (new, "CREATE", "customerorder")]
    assert calls["delete"] == ["a", "b"]          # begona webhook'ga tegilmaydi
    assert "ko'chirildi" in msg


def test_nothing_when_webhook_was_off(monkeypatch):
    calls = _setup(monkeypatch, [_row("c", "https://other.app/hook", "UPDATE")])
    asyncio.run(ship_cb.sync_webhooks())
    assert calls == {"create": [], "delete": []}


def test_nothing_when_url_same(monkeypatch):
    cur = "https://new.example/ms-webhook?secret=s3cret"
    calls = _setup(monkeypatch, [_row("a", cur, "UPDATE"), _row("b", cur, "CREATE")])
    assert asyncio.run(ship_cb.sync_webhooks()) == "manzil o'zgarmagan"
    assert calls == {"create": [], "delete": []}


def test_skips_without_url(monkeypatch):
    calls = _setup(monkeypatch, [], url="")
    asyncio.run(ship_cb.sync_webhooks())
    assert calls == {"create": [], "delete": []}
