"""Handlerlar: HTML xavfsizligi, tugmalar, tasdiqlash (ikki marta bosish), admin filtri."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import draft_store as ds
from handlers import all_routers, common, chooser as select, zakaz
from moysklad_api import MoySkladError


def run(coro):
    return asyncio.run(coro)


def make_draft(direction="demand", **over):
    _, d = ds.create_draft(direction)
    d.update(items=[{"name": "Fanta", "quantity": 2, "unit": "dona", "price": 5000, "product_id": "P1"}],
             organization_id="O1", organization_name="Org", store_id="S1", store_name="Main",
             counterparty_id="C1", counterparty_name="Akmal")
    d.update(over)
    return d


def callback(data, user_id=1):
    msg = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(), delete=AsyncMock())
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=user_id), message=msg, answer=AsyncMock())


def buttons(kb):
    return [(b.text, b.callback_data) for row in kb.inline_keyboard for b in row]


# ---------- admin filtri ----------
@pytest.mark.parametrize("uid,ok", [(1, True), (2, True), (99, False)])
def test_is_admin_for_message_and_callback(uid, ok):
    ev = SimpleNamespace(from_user=SimpleNamespace(id=uid))
    assert run(common.IsAdmin()(ev)) is ok
    assert run(common.IsAdmin()(SimpleNamespace(from_user=None))) is False


def test_non_admin_cannot_reach_any_handler():
    """Admin bo'lmagan foydalanuvchining tugma bosishi va xabari hech qaysi handlerga yetmasligi kerak."""
    from aiogram import Bot, Dispatcher
    from aiogram.dispatcher.event.bases import UNHANDLED
    from aiogram.types import CallbackQuery, Chat, Message, Update, User

    dp = Dispatcher()
    for r in all_routers:
        dp.include_router(r)
    bot = Bot("1:test")
    stranger = User(id=99, is_bot=False, first_name="x")

    async def feed(update):
        return await dp.feed_update(bot, update)

    datas = ["confirm:abc", "cancel:abc", "pick:abc:0", "skip:abc", "mkcp:abc", "chorg:-",
             "chstore:-", "chpay:abc", "po:abc:O1", "pp:abc:v1", "bk:-", "new:supply",
             "menu:stock", "menu:search", "menu:setup", "menu:main", "edit:abc",
             "ship_ok:abc", "ship_no:abc",
             "va:abc:0", "vp:abc:0:0", "vs:abc:0", "vt:abc:0", "vq:abc:0", "vn:abc:1", "vc:abc", "vx:abc",
             "qa:abc:0", "qm:abc:1", "ql:abc:0", "qt:abc:0", "qk:abc", "qs:abc", "qb:abc", "qx:abc", "qp:abc:cashin", "menu:qarz", "ve:abc", "qd:abc", "bq:0"]
    for i, data in enumerate(datas):
        upd = Update(update_id=i, callback_query=CallbackQuery(
            id=str(i), from_user=stranger, chat_instance="c", data=data))
        assert run(feed(upd)) is UNHANDLED, f"{data} begona foydalanuvchiga ochiq!"

    for i, text in enumerate(["salom 10 ta fanta", "/setup", "/stock fanta", "/search x",
                              "/webhook", "/webhook_on", "/webhook_off"]):
        msg = Message(message_id=i, date=0, chat=Chat(id=99, type="private"), from_user=stranger, text=text)
        assert run(feed(Update(update_id=100 + i, message=msg))) is UNHANDLED, text


# ---------- HTML xavfsizligi ----------
def test_format_draft_escapes_html():
    d = make_draft(counterparty_name="A&B <script>", comment="<b>x</b>")
    d["items"][0]["name"] = "Fanta <0.5> & Co"
    text = common.format_draft(d)
    assert "<script>" not in text and "A&amp;B &lt;script&gt;" in text
    assert "Fanta &lt;0.5&gt; &amp; Co" in text and "&lt;b&gt;x&lt;/b&gt;" in text


def test_format_draft_total():
    assert "Jami: 10,000 so'm" in common.format_draft(make_draft())


# ---------- tugmalar ----------
def test_confirm_kb_full():
    d = make_draft(payment_attr={"href": "a"}, payment_name="Оплачено")
    texts = [t for t, _ in buttons(common.confirm_kb(d))]
    assert texts == ["✅ Tasdiqlash", "🏢 Org", "🏬 Main", "💳 Оплачено", "✏️ Tahrirlash", "❌ Bekor qilish"]


def test_confirm_kb_hides_optional_buttons():
    texts = [t for t, _ in buttons(common.confirm_kb(make_draft("loss", counterparty_id=None)))]
    assert not any(t.startswith(("💳", "➕")) for t in texts)


def test_confirm_kb_offers_counterparty_creation():
    d = make_draft(counterparty_id=None, counterparty_name="Yangi Mijoz")
    assert any(cb == f"mkcp:{d['id']}" for _, cb in buttons(common.confirm_kb(d)))


def test_callback_data_within_telegram_limit():
    d = make_draft(payment_attr={"href": "a"})
    long_uuid = "x" * 36
    for cb in (f"po:{d['id']}:{long_uuid}", f"ps:{d['id']}:{long_uuid}", f"pp:{d['id']}:{long_uuid}"):
        assert len(cb.encode()) <= 64


def test_draft_message_warnings():
    t = common.draft_message(make_draft(counterparty_id=None, organization_id=None))
    assert "Kontragent" in t and "tashkilot va omborni tanlang" in t
    t = common.draft_message(make_draft(payment_attr={"h": 1}, payment_required=True))
    assert "Тип оплаты" in t and "tanlang" in t
    assert "⚠️" not in common.draft_message(make_draft())


# ---------- tasdiqlash ----------
@pytest.fixture
def created(monkeypatch):
    calls = []

    async def fake_create(**kw):
        calls.append(kw)
        await asyncio.sleep(0.01)          # parallel bosishlar o'rtasida "tarmoq kechikishi"
        return {"id": "D1", "name": "00042"}

    monkeypatch.setattr(zakaz, "create_document", fake_create)
    return calls


def test_confirm_creates_document_once_even_if_double_clicked(created):
    d = make_draft()

    async def scenario():
        c1, c2 = callback(f"confirm:{d['id']}"), callback(f"confirm:{d['id']}")
        await asyncio.gather(zakaz.cb_confirm(c1), zakaz.cb_confirm(c2))
        return c1, c2

    c1, c2 = run(scenario())
    assert len(created) == 1, "hujjat ikki marta yaratilmasligi kerak"
    assert ds.get_draft(d["id"]) is None
    assert "00042" in c1.message.edit_text.await_args.args[0]


def test_confirm_sends_payment_attribute(created):
    d = make_draft(payment_attr={"href": "attr"}, payment_meta={"href": "val"}, payment_name="Оплачено")
    run(zakaz.cb_confirm(callback(f"confirm:{d['id']}")))
    assert created[0]["attributes"] == [{"meta": {"href": "attr"}, "value": {"meta": {"href": "val"}}}]
    assert created[0]["organization_id"] == "O1" and created[0]["store_id"] == "S1"


@pytest.mark.parametrize("over,fragment", [
    ({"organization_id": None}, "tashkilot"),
    ({"store_id": None}, "tashkilot"),
    ({"counterparty_id": None}, "kontragent"),
    ({"payment_attr": {"h": 1}, "payment_required": True}, "Тип оплаты"),
])
def test_confirm_blocked_when_incomplete(created, over, fragment):
    d = make_draft(**over)
    cb = callback(f"confirm:{d['id']}")
    run(zakaz.cb_confirm(cb))
    assert created == []
    assert fragment.lower() in cb.answer.await_args.args[0].lower()
    assert ds.get_draft(d["id"]) is not None and d["busy"] is False


def test_loss_confirm_needs_no_counterparty(created):
    d = make_draft("loss", counterparty_id=None, counterparty_name=None)
    run(zakaz.cb_confirm(callback(f"confirm:{d['id']}")))
    assert len(created) == 1


def test_failed_create_unlocks_draft_for_retry(monkeypatch):
    attempts = []

    async def flaky(**kw):
        attempts.append(1)
        if len(attempts) == 1:
            raise MoySkladError("412 <bad>")
        return {"id": "D", "name": "1"}

    monkeypatch.setattr(zakaz, "create_document", flaky)
    d = make_draft()
    c1 = callback(f"confirm:{d['id']}")
    run(zakaz.cb_confirm(c1))
    assert "&lt;bad&gt;" in c1.message.answer.await_args.args[0]      # xato matni escape qilingan
    assert d["busy"] is False and ds.get_draft(d["id"]) is not None
    run(zakaz.cb_confirm(callback(f"confirm:{d['id']}")))
    assert len(attempts) == 2 and ds.get_draft(d["id"]) is None


def test_confirm_missing_draft():
    cb = callback("confirm:nope")
    run(zakaz.cb_confirm(cb))
    assert cb.answer.await_args.kwargs.get("show_alert") is True


# ---------- kontragent yaratish ----------
def test_make_counterparty(monkeypatch):
    monkeypatch.setattr(zakaz, "create_counterparty",
                        AsyncMock(return_value={"meta": {"href": "https://x/entity/counterparty/C77"}, "name": "Yangi"}))
    d = make_draft(counterparty_id=None, counterparty_name="Yangi")
    cb = callback(f"mkcp:{d['id']}")
    run(zakaz.cb_make_counterparty(cb))
    assert d["counterparty_id"] == "C77"
    assert not any(t.startswith("➕") for t, _ in buttons(cb.message.edit_text.await_args.kwargs["reply_markup"]))


def test_make_counterparty_failure(monkeypatch):
    monkeypatch.setattr(zakaz, "create_counterparty", AsyncMock(side_effect=MoySkladError("x")))
    d = make_draft(counterparty_id=None, counterparty_name="Yangi")
    cb = callback(f"mkcp:{d['id']}")
    run(zakaz.cb_make_counterparty(cb))
    assert d["counterparty_id"] is None and cb.answer.await_args.kwargs.get("show_alert") is True


# ---------- aniqlanmagan mahsulotlar ----------
def test_pick_and_skip_flow():
    _, d = ds.create_draft("demand")
    d["unresolved"] = [
        {"query": "a", "quantity": 1, "unit": "dona", "options": [{"name": "A1", "price": 0, "product_id": "P1"}]},
        {"query": "b", "quantity": 2, "unit": "dona", "options": []},
    ]
    cb = callback(f"pick:{d['id']}:0")
    run(zakaz.cb_pick(cb))
    assert [i["name"] for i in d["items"]] == ["A1"] and len(d["unresolved"]) == 1
    run(zakaz.cb_skip(callback(f"skip:{d['id']}")))
    assert d["unresolved"] == []


def test_pick_with_bad_index_is_safe():
    _, d = ds.create_draft("demand")
    d["unresolved"] = [{"query": "a", "quantity": 1, "unit": "dona", "options": []}]
    cb = callback(f"pick:{d['id']}:5")
    run(zakaz.cb_pick(cb))
    assert len(d["unresolved"]) == 1 and d["items"] == []


# ---------- tashkilot/ombor/to'lov tanlash handlerlari ----------
def test_choose_and_pick_org_updates_draft(fake_ms):
    d = make_draft(organization_id=None, organization_name=None)
    cb = callback(f"chorg:{d['id']}")
    run(select.cb_choose(cb))
    kb = cb.message.edit_text.await_args.kwargs["reply_markup"]
    assert [t for t, _ in buttons(kb)] == ["Org One", "Org Two", "⬅️ Orqaga"]
    data = buttons(kb)[1][1]
    assert data == f"po:{d['id']}:O2"

    cb2 = callback(data)
    run(select.cb_pick_option(cb2))
    assert d["organization_name"] == "Org Two"
    assert "Org Two" in cb2.message.edit_text.await_args.args[0]


def test_setup_view_pick_saves_default(fake_ms):
    cb = callback("ps:-:S2")
    run(select.cb_pick_option(cb))
    text, _ = run(select.build_setup_view(1))
    assert "Second" in text


def test_payment_pick_via_handlers(fake_ms):
    _, d = ds.create_draft("demand")
    run(ds.apply_defaults(d, 1))
    cb = callback(f"chpay:{d['id']}")
    run(select.cb_choose_payment(cb))
    assert len(buttons(cb.message.edit_text.await_args.kwargs["reply_markup"])) == 6   # 5 tur + orqaga
    run(select.cb_pick_payment(callback(f"pp:{d['id']}:v1")))
    assert d["payment_name"] == "Оплата на карту"


def test_pick_on_expired_draft_alerts(fake_ms):
    cb = callback("po:gone:O1")
    run(select.cb_pick_option(cb))
    assert cb.answer.await_args.kwargs.get("show_alert") is True


def test_confirmed_chat_document_is_recorded_in_history(created):
    import sqlite3

    import database
    with sqlite3.connect(database.DB_PATH) as c:
        c.execute("DELETE FROM documents")
    d = make_draft()
    c1 = callback(f"confirm:{d['id']}")
    c1.from_user.full_name = "Ali Valiyev"
    run(zakaz.cb_confirm(c1))
    (r,) = database.list_documents()
    assert (r["user_name"], r["source"], r["counterparty"], r["total"]) == ("Ali Valiyev", "chat", "Akmal", 10000.0)
    assert (r["org_name"], r["store_name"], r["name"]) == ("Org", "Main", "00042")


def test_history_failure_does_not_hide_created_document(created, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("baza yopilgan")

    monkeypatch.setattr(zakaz, "save_document", boom)
    d = make_draft()
    c1 = callback(f"confirm:{d['id']}")
    run(zakaz.cb_confirm(c1))
    assert "00042" in c1.message.edit_text.await_args.args[0], "foydalanuvchi baribir natijani ko'rishi kerak"
    assert ds.get_draft(d["id"]) is None
