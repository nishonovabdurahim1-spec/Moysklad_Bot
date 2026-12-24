"""Kechki xulosa: guruh zakazlari va Snabjeniya bo'yicha kun yakuni."""
import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import config
import daily_summary as ds
import database
import group_orders as go
import kirim
import user_reader
from handlers import guruh


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    monkeypatch.setattr(config, "GROUP_NOTIFY_IDS", {1})
    monkeypatch.setattr(go, "watched_chats", lambda: {-1})
    monkeypatch.setattr(kirim, "watched_chats", lambda: {-2})
    user_reader._profiles.clear()
    with database._conn() as c:
        c.execute("DELETE FROM vil_meta WHERE k LIKE 'grp_stat:%'")
        c.execute("DELETE FROM kirim_log")


def test_counts_and_names():
    ds.bump("checked", 3)
    ds.bump("orders")
    ds.bump("created")
    ds.bump("unresolved_names:plombir shok|eskimo")
    ds.bump("unresolved_names:eskimo")
    rep = ds.collect()
    assert rep["group"]["checked"] == 3 and rep["group"]["names"] == ["plombir shok", "eskimo"]
    text = ds.format_report(rep)
    assert "Tekshirilgan xabarlar: 3" in text and "plombir shok" in text


def test_quiet_day_is_reported():
    text = ds.format_report(ds.collect())
    assert "zakaz kelmadi" in text


def test_kirim_pending_and_today():
    database.kirim_log_save("a", supplier="Shakar MChJ", status="kutilmoqda")
    database.kirim_log_save("b", supplier="Sut", status="tasdiqlandi")
    k = ds.collect()["kirim"]
    assert k["new"] == 2 and k["ok"] == 1 and k["pending"] == 1 and k["pending_names"] == ["Shakar MChJ"]


def test_profile_down_warning(monkeypatch):
    monkeypatch.setattr(user_reader, "statuses", lambda: [{"n": 1, "state": "unauthorized", "error": "", "name": ""}])
    assert "1-profil ulanmagan" in ds.format_report(ds.collect())


def test_stat_from_handlers():
    guruh.stat("orders")
    assert ds.collect()["group"]["orders"] == 1


def test_next_run(monkeypatch):
    monkeypatch.setattr(config, "GROUP_SUMMARY_AT", "21:00")
    now = datetime(2026, 12, 24, 22, 0, tzinfo=ds.TASHKENT)
    assert ds.next_run(now).day == 25
    monkeypatch.setattr(config, "GROUP_SUMMARY_AT", "")
    assert ds.next_run(now) is None


def test_send_and_command(monkeypatch):
    sent = []

    async def send_message(uid, text, **kw):
        sent.append((uid, text))
    assert run(ds.send(SimpleNamespace(send_message=send_message)))
    assert sent[0][0] == 1 and "Kun yakuni" in sent[0][1]
    m = SimpleNamespace(answer=AsyncMock())
    run(guruh.cmd_summary(m))
    assert "Kun yakuni" in m.answer.await_args.args[0]


def test_nothing_watched_sends_nothing(monkeypatch):
    monkeypatch.setattr(go, "watched_chats", lambda: set())
    monkeypatch.setattr(kirim, "watched_chats", lambda: set())
    assert ds.format_report(ds.collect()) == ""


def test_session_alert_names_right_env():
    import asyncio as _a
    sent = []

    async def send_message(uid, text, **kw):
        sent.append(text)
    user_reader._profiles.clear()
    _a.run(user_reader._alert_state(SimpleNamespace(send_message=send_message), 2, "unauthorized", "x"))
    assert "telegram_login.py 2" in sent[0] and "TG_SESSION_2 ni almashtiring" in sent[0]
