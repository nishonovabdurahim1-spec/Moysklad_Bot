import asyncio
import time

import pytest

import abarot
import autoship
import config
import database
from webapp import ship_api


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(config, "AUTO_SHIP", True)
    monkeypatch.setattr(config, "AUTO_SHIP_DELAY_MIN", 10)
    monkeypatch.setattr(config, "AUTO_SHIP_AT", "")          # soatga bog'liq emas — alohida testlarda
    now = time.time()
    orders = [
        {"id": "old-own", "created": now - 15 * 60, "agent_id": "own1"},      # kutish o'tgan, «свои»  → ship
        {"id": "fresh-own", "created": now - 2 * 60, "agent_id": "own1"},     # hali erta
        {"id": "other", "created": now - 20 * 60, "agent_id": "stranger"},    # «свои» emas
        {"id": "ancient", "created": now - 72 * 3600, "agent_id": "own1"},    # oynadan eski
    ]

    async def recent(limit=15): return orders

    async def group(): return {"own1", "own2"}
    monkeypatch.setattr(autoship, "recent_created_orders", recent)
    monkeypatch.setattr(abarot, "group_agent_ids", group)
    return orders


def test_due_only_own_group_after_delay(env):
    due = asyncio.run(autoship.auto_ship_due())
    assert [o["id"] for o in due] == ["old-own"]


def test_disabled_or_marked_orders_skipped(env, monkeypatch):
    database.ship_claim("old-own")                      # admin allaqachon rad etgan/to'xtatgan
    assert asyncio.run(autoship.auto_ship_due()) == []
    database.ship_forget("old-own")
    monkeypatch.setattr(config, "AUTO_SHIP", False)
    assert asyncio.run(autoship.auto_ship_due()) == []


def test_auto_ship_one_creates_once(monkeypatch):
    calls = []

    async def create(oid, **kw):
        calls.append((oid, kw))
        return {"name": "777"}
    monkeypatch.setattr(autoship, "create_shipment", create)
    assert asyncio.run(autoship.auto_ship_one("o1"))["name"] == "777"
    assert calls[0][1]["promote"] is True               # «Новый» zakaz avval «Собран» ga o'tadi
    assert database.ship_get("o1")["status"] == "done"
    assert asyncio.run(autoship.auto_ship_one("o1")) is None      # ikkinchi marta yaratilmaydi
    assert len(calls) == 1


def test_auto_ship_error_not_retried(monkeypatch):
    async def create(oid, **kw): raise autoship.ShippingError("pozitsiya yo'q")
    monkeypatch.setattr(autoship, "create_shipment", create)
    with pytest.raises(autoship.ShippingError):
        asyncio.run(autoship.auto_ship_one("o2"))
    assert database.ship_get("o2")["status"] == "error"
    assert asyncio.run(autoship.auto_ship_one("o2")) is None      # har 20 soniyada qayta urinmaydi


def test_run_auto_ship_marks_messages(env, monkeypatch):
    shipped = []

    async def create(oid, **kw): return {"name": "888"}

    async def fake_mark(bot, oid, name, state=None, auto=False, adjust=None, notes=None): shipped.append((oid, name, auto))
    monkeypatch.setattr(autoship, "create_shipment", create)
    import handlers.ship_cb as cb
    monkeypatch.setattr(cb, "mark_shipped", fake_mark)
    assert asyncio.run(ship_api.run_auto_ship(object())) == 1
    assert shipped == [("old-own", "888", True)]


def _cash_fake(monkeypatch, names):
    async def fetch(oid): return {"positions": {"meta": {"href": "x/pos"}}}

    async def req(method, path, params=None, json_body=None, **kw):
        if method == "GET":
            return {"rows": [{"quantity": 1, "assortment": {"name": n}} for n in names]}
        req.put = (path, json_body)
        return {}

    async def href(name=None): return "https://x/state/cash"
    monkeypatch.setattr(autoship, "fetch_order", fetch)
    monkeypatch.setattr(autoship.api, "_request", req)
    monkeypatch.setattr(autoship, "_order_state_href", href)
    return req


def test_cash_only_detection(monkeypatch):
    _cash_fake(monkeypatch, ["Только Касса."])
    assert asyncio.run(autoship.is_cash_only("o")) is True
    _cash_fake(monkeypatch, ["Мешок для инкассации"])
    assert asyncio.run(autoship.is_cash_only("o")) is True
    _cash_fake(monkeypatch, ["Только Касса.", "Мешок для инкассации"])
    assert asyncio.run(autoship.is_cash_only("o")) is True
    _cash_fake(monkeypatch, ["Только Касса.", "Эскимо Манго New"])     # boshqa mahsulot aralash — oddiy zakaz
    assert asyncio.run(autoship.is_cash_only("o")) is False
    _cash_fake(monkeypatch, [])
    assert asyncio.run(autoship.is_cash_only("o")) is False


def test_cash_order_gets_state_and_no_ship(monkeypatch):
    req = _cash_fake(monkeypatch, ["Только Касса."])
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, **kw): sent.append(text)

    async def fmt(oid): return "🆕 Yangi zakaz"
    monkeypatch.setattr(autoship, "format_new_order", fmt)
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    ship_api._announced.discard("cashorder")
    asyncio.run(ship_api.handle_new_order(Bot(), "cashorder"))
    assert req.put[0].endswith("/customerorder/cashorder")
    assert req.put[1]["state"]["meta"]["href"] == "https://x/state/cash"
    assert database.ship_get("cashorder")["status"] == "cash"
    assert len(sent) == 1 and "Только касса" in sent[0]


def test_mark_order_done_sets_state(monkeypatch):
    calls = []

    async def href(name=None): calls.append(("state", name)); return "https://x/state/done"

    async def req(method, path, json_body=None, **kw): calls.append((method, path, json_body)); return {}
    monkeypatch.setattr(autoship, "_order_state_href", href)
    monkeypatch.setattr(autoship.api, "_request", req)
    assert asyncio.run(autoship.mark_order_done("o9")) is True
    assert ("state", "Доставлен") in calls
    put = [c for c in calls if c[0] == "PUT"][0]
    assert put[1] == "/entity/customerorder/o9" and put[2]["state"]["meta"]["href"] == "https://x/state/done"


def test_mark_order_done_failure_does_not_raise(monkeypatch):
    async def href(name=None): raise autoship.ShippingError("holat yo'q")
    monkeypatch.setattr(autoship, "_order_state_href", href)
    assert asyncio.run(autoship.mark_order_done("o9")) is False
    monkeypatch.setattr(config, "ORDER_DONE_STATE", "")
    assert asyncio.run(autoship.mark_order_done("o9")) is False


def test_shipment_summary_and_telegram_update(monkeypatch):
    from types import SimpleNamespace

    import handlers.ship_cb as cb

    async def fetch(oid): return {"demands": [{"meta": {"href": "https://x/demand/d1"}}]}

    async def req(method, path, params=None, **kw):
        if path.endswith("/positions"):
            return {"rows": [{"quantity": 10, "price": 680000, "assortment": {"name": "Эскимо Манго New"}},
                             {"quantity": 0, "price": 1, "assortment": {"name": "Nol"}}]}
        return {"name": "19175"}
    monkeypatch.setattr(autoship, "fetch_order", fetch)
    monkeypatch.setattr(autoship.api, "_request", req)
    name, text = asyncio.run(autoship.shipment_summary("o1"))
    assert name == "19175" and "Эскимо Манго New" in text and "Nol" not in text and "68 000" in text.replace("\xa0", " ")

    database.announce_msg_add("o1", 5, 77, "🆕 Yangi zakaz")
    edits = []

    class Bot:
        async def edit_message_text(self, text, **kw): edits.append((text, kw))
    monkeypatch.setattr(config, "WEBAPP_URL", "https://app.example")
    asyncio.run(cb.mark_shipped(Bot(), "o1", "?", auto=True, adjust=["Смесь: 7 → 5"]))
    text, kw = edits[0]
    assert "Otgruzka №19175 yaratildi" in text and "Эскимо Манго New" in text and "Смесь: 7 → 5" in text
    btns = [b for row in kw["reply_markup"].inline_keyboard for b in row]
    assert btns[0].callback_data == "inv:o1" and "order=o1" in btns[1].web_app.url      # nakladnoy + o'zgartirish
    edits.clear()
    asyncio.run(cb.mark_shipped(Bot(), "o1", "?", edited=True))
    assert "o'zgartirildi" in edits[0][0] and "Эскимо Манго New" in edits[0][0]


def test_deliver_due_only_after_hour_and_only_shipped(monkeypatch):
    import datetime as dt
    puts = []

    async def href(name=None): return f"https://x/state/{name}"

    async def req(method, path, params=None, json_body=None, **kw):
        if method == "GET":
            return {"rows": [{"id": "shipped", "demands": [{"meta": {}}], "moment": "2026-12-02 12:00:00.000"},
                             {"id": "notshipped", "demands": [], "moment": "2026-12-02 12:00:00.000"},
                             {"id": "evening", "demands": [{"meta": {}}], "moment": "2026-12-02 18:00:00.000"},    # 20:00 Toshkent — ertangi kun
                             {"id": "yesterday-night", "demands": [{"meta": {}}], "moment": "2026-12-01 17:30:00.000"}]}   # kecha 19:30 — bugungi kun
        puts.append(path); return {}
    monkeypatch.setattr(autoship, "_order_state_href", href)
    monkeypatch.setattr(autoship.api, "_request", req)

    def tash(h): return dt.datetime(2026, 12, 2, h - 5, 30, tzinfo=dt.timezone.utc).timestamp()    # Toshkent soat h:30
    assert asyncio.run(autoship.deliver_due(now=tash(17), force=True)) == 0 and puts == []           # 18:00 dan oldin — tegmaydi
    assert asyncio.run(autoship.deliver_due(now=tash(18), force=True)) == 2
    assert puts == ["/entity/customerorder/shipped", "/entity/customerorder/yesterday-night"]          # otgruzkasiz va 19:00 dan keyingi zakazga tegmaydi
    autoship._last_deliver = tash(18)
    assert asyncio.run(autoship.deliver_due(now=tash(18) + 60)) == 0                                   # 5 daqiqa ichida qayta so'rov yo'q


def _tash_ts(day, h, m):
    import datetime as dt
    return dt.datetime(2026, 12, day, h, m, tzinfo=dt.timezone(dt.timedelta(hours=5))).timestamp()


def test_night_orders_wait_until_0630(monkeypatch):
    monkeypatch.setattr(config, "AUTO_SHIP_AT", "06:30")
    monkeypatch.setattr(config, "AUTO_SHIP_DELAY_MIN", 2)
    assert autoship.scheduled_ship_time(_tash_ts(3, 3, 10)) == _tash_ts(3, 6, 30)        # 03:10 → 06:30
    assert autoship.scheduled_ship_time(_tash_ts(3, 6, 29)) == _tash_ts(3, 6, 30)
    assert autoship.scheduled_ship_time(_tash_ts(3, 6, 45)) == _tash_ts(3, 6, 47)        # 06:45 → 2 daqiqadan keyin
    assert autoship.scheduled_ship_time(_tash_ts(3, 14, 0)) == _tash_ts(3, 14, 2)
    assert autoship.scheduled_ship_time(_tash_ts(3, 23, 30)) == _tash_ts(3, 23, 32)      # 06:30 dan keyin tushgan — 2 daqiqa
    assert autoship.auto_ship_eta_text(_tash_ts(3, 3, 10)) == "06:30 da"
    assert autoship.auto_ship_eta_text(_tash_ts(3, 14, 0)) == "2 daqiqadan keyin"
    monkeypatch.setattr(config, "AUTO_SHIP_AT", "")
    assert autoship.scheduled_ship_time(_tash_ts(3, 3, 10)) == _tash_ts(3, 3, 12)        # o'chirilsa — hammasi 2 daqiqa


def test_due_respects_0630(monkeypatch):
    monkeypatch.setattr(config, "AUTO_SHIP", True)
    monkeypatch.setattr(config, "AUTO_SHIP_AT", "06:30")
    monkeypatch.setattr(config, "AUTO_SHIP_DELAY_MIN", 2)
    orders = [{"id": "night", "created": _tash_ts(3, 3, 10), "agent_id": "own1"},
              {"id": "morning", "created": _tash_ts(3, 7, 0), "agent_id": "own1"}]

    async def recent(limit=15): return orders

    async def group(): return {"own1"}
    monkeypatch.setattr(autoship, "recent_created_orders", recent)
    monkeypatch.setattr(abarot, "group_agent_ids", group)
    ids = lambda t: [o["id"] for o in asyncio.run(autoship.auto_ship_due(now=t))]
    assert ids(_tash_ts(3, 5, 0)) == []                                  # kechasi — hech biri
    assert ids(_tash_ts(3, 6, 30)) == ["night"]                          # 06:30 da tun zakazi
    assert ids(_tash_ts(3, 7, 1)) == ["night"]                           # 07:00 zakazi — 07:02 gacha
    assert ids(_tash_ts(3, 7, 2)) == ["night", "morning"]
