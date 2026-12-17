"""stock_alert.py: kunlik «kam qolgan / tugagan» eslatmasi va /kamqoldi."""
import asyncio
from datetime import datetime

import config
import stock_alert


def r(pid, name, total):
    return {"id": pid, "name": name, "total": total}


ROWS = [r("a", "Смесь Ванильная", 120), r("b", "Фанта 1.5", 14), r("c", "Какао", 3),
        r("d", "Сироп Мята", 0), r("e", "Кола", -2), r("f", "Сок", 20)]


def fake(monkeypatch, rows=ROWS):
    async def cat(kind, refresh=False):
        assert kind == "store"
        return [{"id": "S1", "name": "Green life"}]

    async def table(stores, query="", flt="all", limit=300):
        assert flt == "all" and limit >= len(rows)
        return {"rows": list(rows)}
    monkeypatch.setattr(stock_alert, "get_catalog", cat)
    monkeypatch.setattr(stock_alert, "stock_table", table)


def test_collect_splits_low_and_out(monkeypatch):
    fake(monkeypatch)
    monkeypatch.setattr(config, "STOCK_LOW_TOTAL", 20)
    rep = asyncio.run(stock_alert.collect())
    assert [x["name"] for x in rep["low"]] == ["Какао", "Фанта 1.5", "Сок"]       # eng kami birinchi; 20 ham kiradi
    assert {x["name"] for x in rep["out"]} == {"Сироп Мята", "Кола"}


def test_out_section_can_be_turned_off(monkeypatch):
    fake(monkeypatch)
    monkeypatch.setattr(config, "STOCK_ALERT_OUT", False)
    rep = asyncio.run(stock_alert.collect())
    assert rep["out"] == [] and "⛔" not in stock_alert.format_report(rep)


def test_report_marks_new_items_only_after_first_alert(monkeypatch):
    fake(monkeypatch)
    monkeypatch.setattr(config, "STOCK_LOW_TOTAL", 20)
    rep = asyncio.run(stock_alert.collect())
    first = stock_alert.format_report(rep)
    assert "🆕" not in first and "Kam qolgan" in first and "Какао — <b>3</b>" in first
    again = stock_alert.format_report(rep, seen={"c", "d", "e"})                  # «Фанта» va «Сок» yangi
    lines = again.splitlines()
    assert "• 🆕 Фанта 1.5 — <b>14</b>" in lines and "• Какао — <b>3</b>" in lines
    assert lines.index("• 🆕 Фанта 1.5 — <b>14</b>") < lines.index("• Какао — <b>3</b>")   # yangilari oldinda


def test_report_all_fine_and_escapes_html(monkeypatch):
    assert stock_alert.format_report({"low": [], "out": [], "low_total": 20}).startswith("✅")
    txt = stock_alert.format_report({"low": [r("x", "<b>Tort</b>", 2)], "out": [], "low_total": 20})
    assert "&lt;b&gt;Tort&lt;/b&gt;" in txt


def test_long_lists_are_never_cut(monkeypatch):
    low = [r(str(i), f"Tovar nomi juda uzun bolishi mumkin {i:03}", 1) for i in range(300)]
    out = [r(f"o{i}", f"Tugagan {i:03}", 0) for i in range(60)]
    txt = stock_alert.format_report({"low": low, "out": out, "low_total": 20})
    assert "va yana" not in txt
    import tg_text
    parts = tg_text.split(txt)
    assert len(parts) > 1 and all(len(p) <= 4096 for p in parts)
    joined = "\n".join(parts)
    assert all(f"Tovar nomi juda uzun bolishi mumkin {i:03}" in joined for i in range(300))
    assert all(f"Tugagan {i:03}" in joined for i in range(60))


def test_next_run(monkeypatch):
    tz = stock_alert.TASHKENT
    monkeypatch.setattr(config, "STOCK_ALERT_AT", "09:00")
    assert stock_alert.next_run(datetime(2026, 12, 13, 8, 0, tzinfo=tz)) == datetime(2026, 12, 13, 9, 0, tzinfo=tz)
    assert stock_alert.next_run(datetime(2026, 12, 13, 9, 0, tzinfo=tz)) == datetime(2026, 12, 14, 9, 0, tzinfo=tz)
    monkeypatch.setattr(config, "STOCK_ALERT_AT", "")
    assert stock_alert.next_run() is None


def test_notify_sends_to_admins_and_remembers(monkeypatch):
    fake(monkeypatch)
    monkeypatch.setattr(config, "ADMIN_IDS", [1, 2])
    monkeypatch.setattr(config, "WEBAPP_URL", "https://example.org")
    monkeypatch.setattr(stock_alert, "_last_seen", set())
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, reply_markup=None):
            if chat_id == 2:
                raise RuntimeError("blocked")              # bitta admin xatosi qolganlarini to'xtatmaydi
            sent.append((chat_id, text, reply_markup))
    asyncio.run(stock_alert.notify(Bot()))
    assert [s[0] for s in sent] == [1] and sent[0][2].inline_keyboard[0][0].web_app.url == "https://example.org"
    assert stock_alert._last_seen == {"b", "c", "f", "d", "e"}
