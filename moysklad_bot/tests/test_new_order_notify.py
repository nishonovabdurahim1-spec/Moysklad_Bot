import asyncio

import autoship
from webapp import ship_api


def _payload():
    return {"events": [
        {"action": "CREATE", "meta": {"type": "customerorder", "href": "https://x/entity/customerorder/aaaaaaaa-1111"}},
        {"action": "UPDATE", "meta": {"type": "customerorder", "href": "https://x/entity/customerorder/bbbbbbbb-2222"}},
        {"action": "CREATE", "meta": {"type": "demand", "href": "https://x/entity/demand/cccccccc-3333"}},
    ]}


def test_only_created_orders_extracted():
    assert autoship.extract_created_order_ids(_payload()) == ["aaaaaaaa-1111"]


def test_new_order_message_sent_once(monkeypatch):
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, reply_markup=None):
            sent.append((chat_id, text))

    async def fake_fmt(order_id):
        return "🆕 Yangi zakaz"

    monkeypatch.setattr(autoship.config, "ADMIN_IDS", {1, 2})
    monkeypatch.setattr(autoship, "format_new_order", fake_fmt)
    ship_api._announced.clear()

    async def run():
        await ship_api.handle_new_order(Bot(), "aaaaaaaa-1111")
        await ship_api.handle_new_order(Bot(), "aaaaaaaa-1111")

    asyncio.run(run())
    assert sorted(c for c, _ in sent) == [1, 2]


def test_poller_announces_only_fresh_orders(monkeypatch):
    """Webhook kelmasa ham: yangi (15 daqiqadan yosh) zakaz haqida xabar ketadi, eskilari jim o'tkaziladi."""
    import time
    import database
    database.init_db()
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, reply_markup=None):
            sent.append(text)

    async def recent(limit=15):
        now = time.time()
        return [{"id": "fresh0001-aaaa", "created": now - 60},
                {"id": "old000001-bbbb", "created": now - 3 * 3600},
                {"id": "nodate0001-cc", "created": None}]

    async def fake_fmt(order_id):
        return f"🆕 {order_id}"

    monkeypatch.setattr(autoship.config, "ADMIN_IDS", {1})
    monkeypatch.setattr(autoship, "recent_created_orders", recent)
    monkeypatch.setattr(autoship, "format_new_order", fake_fmt)
    ship_api._announced.clear()
    with database._conn() as c:
        c.execute("DELETE FROM announced_orders")

    async def run():
        await ship_api.check_new_orders(Bot())
        await ship_api.check_new_orders(Bot())      # ikkinchi tekshiruv — takror xabar yo'q

    asyncio.run(run())
    assert sent == ["🆕 fresh0001-aaaa"]


def test_not_resent_after_restart(monkeypatch):
    """Bot qayta ishga tushsa (xotira tozalansa) ham, bazada belgilangan zakaz qayta e'lon qilinmaydi."""
    import database
    database.init_db()
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, reply_markup=None):
            sent.append(text)

    async def fake_fmt(order_id): return "x"
    monkeypatch.setattr(autoship.config, "ADMIN_IDS", {1})
    monkeypatch.setattr(autoship, "format_new_order", fake_fmt)
    with database._conn() as c:
        c.execute("DELETE FROM announced_orders")
    for _ in range(2):
        ship_api._announced.clear()                  # "restart"
        asyncio.run(ship_api.handle_new_order(Bot(), "restart01-zzzz"))
    assert len(sent) == 1


def test_new_order_message_has_one_tap_ship_button(monkeypatch):
    """Yangi zakaz xabarida «Otgruzka qilish» (ship_new:) tugmasi bor — ilovani ochmasdan otgruzka."""
    from handlers import ship_cb
    monkeypatch.setattr(ship_cb.config, "WEBAPP_URL", "https://x.example")
    kb = ship_cb.new_order_kb("aaaaaaaa-1111")
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert "ship_new:aaaaaaaa-1111" in datas
    assert all(len(d.encode()) <= 64 for d in datas if d)          # Telegram callback_data chegarasi


def test_ship_new_callback_promotes_order(monkeypatch):
    from types import SimpleNamespace
    from handlers import ship_cb
    import database
    database.init_db()
    seen = {}

    async def fake_create(order_id, **kw):
        seen.update(kw); return {"name": "777"}

    class Msg:
        html_text = "x"
        async def edit_text(self, t, reply_markup=None): seen["edited"] = t; seen["markup"] = reply_markup
        async def answer(self, t, reply_markup=None): seen["answer"] = t

    class CB:
        data = "ship_new:promo0001-aaaa"
        message = Msg()
        from_user = SimpleNamespace(id=1)
        async def answer(self, *a, **k): pass

    monkeypatch.setattr(autoship, "create_shipment", fake_create)
    asyncio.run(ship_cb.cb_ship_ok(CB()))
    assert seen.get("promote") is True and "777" in seen["edited"]
    assert seen["markup"].inline_keyboard[0][0].callback_data == "inv:promo0001-aaaa"      # otgruzkadan keyin nakladnoy tugmasi


def test_ship_passes_moment(monkeypatch):
    import asyncio
    import autoship
    seen = {}

    async def fake_prepare(order_id, promote=False):
        return {"order": {"name": "1"}, "store": {"name": "s", "meta": {}}}

    async def fake_state(name=None): return {}
    async def fake_attr(): return None

    def fake_body(ctx, sm, pa): return {"name": "x"}

    async def fake_req(method, path, **kw):
        if method == "POST":
            seen["body"] = kw.get("json_body")
        return {"name": "9"}

    monkeypatch.setattr(autoship, "prepare", fake_prepare)
    monkeypatch.setattr(autoship, "get_demand_state_meta", fake_state)
    monkeypatch.setattr(autoship, "get_payment_attribute", fake_attr)
    monkeypatch.setattr(autoship, "build_demand_body", fake_body)
    monkeypatch.setattr(autoship.api, "_request", fake_req)
    asyncio.run(autoship.create_shipment("o1", moment="2026-11-25 20:00:00"))
    assert seen["body"]["moment"] == "2026-11-25 20:00:00"
    assert "done" not in seen                        # zakaz «Доставлен» ga darrov emas, 18:00 dan keyin o'tadi


def test_app_shipment_updates_telegram_message(tmp_path, monkeypatch):
    import asyncio
    import database
    from handlers import ship_cb
    database.announce_msg_add("oid-1", 5, 77, "🆕 Yangi zakaz №1")
    edits = []

    class Bot:
        async def edit_message_text(self, text, chat_id, message_id, reply_markup=None):
            edits.append((text, chat_id, message_id, reply_markup))

    asyncio.run(ship_cb.mark_shipped(Bot(), "oid-1", "18980", "Точка"))
    assert len(edits) == 1 and edits[0][1:3] == (5, 77)
    assert "Yangi zakaz" in edits[0][0] and "18980" in edits[0][0] and "Точка" in edits[0][0]
    assert edits[0][3] is not None                      # 🧾 Nakladnoy tugmasi


def test_business_moment_cutoff():
    from datetime import datetime
    import autoship
    now = datetime(2026, 11, 26, 14, 30, 15)             # hozir Toshkent 26.11 14:30:15 (soat o'zgarmaydi)
    # Moskva 25.11 10:00 = Toshkent 12:00 -> sana 25.11, soat hozirgi
    assert autoship.business_moment("2026-11-25 10:00:00", now) == "2026-11-25 12:30:15"
    # Moskva 25.11 16:59 = Toshkent 18:59 -> 25.11
    assert autoship.business_moment("2026-11-25 16:59:00", now) == "2026-11-25 12:30:15"
    # Moskva 25.11 17:30 = Toshkent 19:30 -> ertangi sana 26.11, soat hozirgi
    assert autoship.business_moment("2026-11-25 17:30:00", now) == "2026-11-26 12:30:15"
    assert autoship.business_moment("", now) is None
