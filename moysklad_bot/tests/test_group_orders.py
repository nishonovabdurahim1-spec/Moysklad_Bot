"""Telegram guruhidagi buyurtmalar: aniqlash, qoralama, rejimlar (test / confirm / auto), shaxsiy profil o'quvchisi."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import config
import database
import draft_store as ds
import group_orders as go
from handlers import all_routers, guruh, zakaz
from moysklad_api import MoySkladError


def run(coro):
    return asyncio.run(coro)


GROUP_ID = -1001234567890


@pytest.fixture(autouse=True)
def group_env(monkeypatch):
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "test")
    monkeypatch.setattr(config, "GROUP_ORDER_CHATS", {GROUP_ID})
    monkeypatch.setattr(config, "GROUP_NOTIFY_IDS", {1})
    monkeypatch.setattr(config, "GROUP_ORDER_STATE", "")
    monkeypatch.setattr(config, "GROUP_PREFILTER", True)
    monkeypatch.setattr(config, "GROUP_SKIP_STAFF", True)
    guruh._seen.clear()
    import user_reader
    user_reader._seen.clear()
    user_reader._profiles.clear()
    user_reader._groups_cache = None
    guruh._picker.clear()
    monkeypatch.setattr(config, "TG_SESSION_2", "")
    monkeypatch.setattr(config, "TG_SESSION_3", "")
    with database._conn() as c:
        c.execute("DELETE FROM order_groups")
        c.execute("DELETE FROM group_senders")


def make_message(text="Bahor do'koni: Fanta 1.5 - 10 ta", uid=555, chat_id=GROUP_ID, mid=77):
    return guruh.GroupMsg(chat_id=chat_id, chat_title="Mijozlar", message_id=mid,
                          sender_id=uid, sender_name="Ali Valiyev", text=text)


def fake_bot():
    sent = []

    async def send_message(chat_id, text, reply_markup=None, **kw):
        sent.append({"chat_id": chat_id, "text": text, "kb": reply_markup, **kw})
        return SimpleNamespace(chat=SimpleNamespace(id=chat_id), answer=AsyncMock())
    return SimpleNamespace(send_message=send_message, sent=sent)


def patch_resolution(monkeypatch, *, cp_found=True, unresolved=False):
    """MoySklad'ga bormasdan: tashkilot/ombor, kontragent va mahsulot moslashtirish."""
    async def apply_defaults(draft, uid):
        draft.update(organization_id="O1", organization_name="Org", store_id="S1", store_name="Main", user_id=uid)

    async def resolve_counterparty(draft, name):
        draft["counterparty_name"] = name
        if cp_found and name:
            draft["counterparty_id"], draft["counterparty_name"] = "C1", "Магазин Бахор"
            return True
        return False

    async def resolve_items(draft, raw):
        draft["items"] = [{"name": "Фанта 1.5", "quantity": 10, "unit": "dona", "price": 9000,
                           "product_id": "P1", "matched": True}]
        draft["unresolved"] = ([{"query": "pepsi", "quantity": 2, "unit": "dona",
                                 "options": [{"name": "Pepsi 1L", "price": 0, "product_id": "P2"}]}]
                               if unresolved else [])
    monkeypatch.setattr(go, "apply_defaults", apply_defaults)
    monkeypatch.setattr(go, "resolve_counterparty", resolve_counterparty)
    monkeypatch.setattr(go, "resolve_items", resolve_items)


ORDER = {"is_order": True, "counterparty": "Бахор", "items": [{"name": "Fanta 1.5", "quantity": 10}], "comment": ""}


# ---------- oldindan saralash ----------
@pytest.mark.parametrize("text,ok", [
    ("Salom", False), ("rahmat aka", False), ("/start", False), ("ok", False),
    ("Fanta 10", True), ("ikkita cola", True), ("3 quti pepsi", True), ("Кола 2 шт", True),
    ("Фанта коробка", True),
])
def test_worth_checking(text, ok):
    assert go.worth_checking(text) is ok


def test_worth_checking_without_prefilter(monkeypatch):
    monkeypatch.setattr(config, "GROUP_PREFILTER", False)
    assert go.worth_checking("Salom aka, cola bormi") is True
    assert go.worth_checking("ok") is False


# ---------- AI javobi ----------
def test_detect_text_order(monkeypatch):
    seen = {}

    async def ask(system, blocks, max_tokens=4096):
        seen["text"] = blocks[0]["text"]
        return "```json\n" + json.dumps(ORDER) + "\n```"
    monkeypatch.setattr(go.ai, "ask", ask)
    out = run(go.detect_text("Fanta 10 ta", "Ali"))
    assert out["is_order"] is True and out["items"][0]["name"] == "Fanta 1.5"
    assert "Ali" in seen["text"] and "Fanta 10 ta" in seen["text"]


@pytest.mark.parametrize("reply", [
    '{"is_order": false, "items": []}',
    '{"is_order": true, "items": []}',            # mahsulotsiz «buyurtma» — buyurtma emas
    "bu buyurtma emas",                           # JSON emas
    '{"is_order": "true", "items": [{"name": ""}]}',
])
def test_detect_text_not_order(monkeypatch, reply):
    monkeypatch.setattr(go.ai, "ask", AsyncMock(return_value=reply))
    assert run(go.detect_text("narxi qancha 5 ta?"))["is_order"] is False


def test_detect_string_true(monkeypatch):
    monkeypatch.setattr(go.ai, "ask", AsyncMock(return_value='{"is_order": "true", "items": [{"name": "Cola", "quantity": 2}]}'))
    assert run(go.detect_text("cola 2"))["is_order"] is True


# ---------- qoralama ----------
def test_build_draft_uses_name_from_message(monkeypatch):
    patch_resolution(monkeypatch)
    _, d = run(go.build_draft(ORDER, sender_id=555, sender_name="Ali", source="Mijozlar, Ali", original="Fanta 10"))
    assert d["direction"] == "customerorder" and d["counterparty_id"] == "C1"
    assert "Telegram: Mijozlar, Ali" in d["comment"] and "Xabar: Fanta 10" in d["comment"]
    assert go.auto_problems(d) == []


def test_build_draft_falls_back_to_remembered_sender(monkeypatch):
    patch_resolution(monkeypatch, cp_found=False)
    database.group_sender_set(555, "C9", "Ali do'kon")
    _, d = run(go.build_draft({**ORDER, "counterparty": ""}, sender_id=555, sender_name="Ali",
                              source="g", original="x"))
    assert (d["counterparty_id"], d["counterparty_name"]) == ("C9", "Ali do'kon")


def test_build_draft_unknown_customer(monkeypatch):
    patch_resolution(monkeypatch, cp_found=False)
    _, d = run(go.build_draft(ORDER, sender_id=555, sender_name="Ali", source="g", original="x"))
    assert d["counterparty_id"] is None and d["counterparty_name"] == "Бахор"
    assert "kontragent aniqlanmadi" in go.auto_problems(d)


def test_auto_problems_unresolved(monkeypatch):
    patch_resolution(monkeypatch, unresolved=True)
    _, d = run(go.build_draft(ORDER, sender_id=1, sender_name="A", source="g", original="x"))
    assert any("pepsi" in p for p in go.auto_problems(d))


# ---------- zakaz yaratish ----------
def test_create_order_body_and_memory(monkeypatch):
    patch_resolution(monkeypatch)
    calls = []

    async def fake_create(**kw):
        calls.append(kw)
        return {"id": "z1", "name": "00042"}
    monkeypatch.setattr(go, "create_document", fake_create)
    monkeypatch.setattr(config, "GROUP_ORDER_STATE", "Новый")
    import autoship
    monkeypatch.setattr(autoship, "_order_state_href", AsyncMock(return_value="https://x/state/new"))
    _, d = run(go.build_draft({**ORDER}, sender_id=555, sender_name="Ali", source="g", original="x"))
    res = run(go.create_order(d))
    assert res["name"] == "00042"
    kw = calls[0]
    assert kw["doc_type"] == "customerorder" and kw["agent_id"] == "C1"
    assert kw["items"] == [{"product_id": "P1", "quantity": 10, "price": 9000}]
    assert kw["state_meta"]["href"] == "https://x/state/new"
    assert database.group_sender_get(555)["agent_id"] == "C1"


# ---------- rejimlar ----------
def test_mode_test_only_notifies(monkeypatch):
    patch_resolution(monkeypatch)
    create = AsyncMock()
    monkeypatch.setattr(go, "create_document", create)
    bot = fake_bot()
    run(guruh.handle_parsed(bot, make_message(), ORDER, "Fanta 10"))
    create.assert_not_called()
    assert len(bot.sent) == 1 and bot.sent[0]["chat_id"] == 1
    text = bot.sent[0]["text"]
    assert "sinov rejimi" in text and "Фанта 1.5" in text and "t.me/c/1234567890/77" in text
    assert ds._drafts == {}


def test_not_order_is_silent(monkeypatch):
    bot = fake_bot()
    run(guruh.handle_parsed(bot, make_message(), {"is_order": False, "items": []}, "salom"))
    assert bot.sent == []


def test_mode_auto_creates(monkeypatch):
    patch_resolution(monkeypatch)
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "auto")
    monkeypatch.setattr(go, "create_document", AsyncMock(return_value={"id": "z1", "name": "00042"}))
    bot = fake_bot()
    run(guruh.handle_parsed(bot, make_message(), ORDER, "Fanta 10"))
    assert "Zakaz yaratildi: №00042" in bot.sent[0]["text"]
    assert all(m["chat_id"] in config.GROUP_NOTIFY_IDS for m in bot.sent)   # guruhga hech narsa yozilmaydi


def test_mode_auto_with_problem_asks_owner(monkeypatch):
    patch_resolution(monkeypatch, cp_found=False)
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "auto")
    create = AsyncMock()
    monkeypatch.setattr(go, "create_document", create)
    bot = fake_bot()
    run(guruh.handle_parsed(bot, make_message(), ORDER, "x"))
    create.assert_not_called()
    msg = bot.sent[0]
    assert "Avtomatik yaratilmadi" in msg["text"] and "kontragent aniqlanmadi" in msg["text"]
    cbs = [b.callback_data for row in msg["kb"].inline_keyboard for b in row]
    assert any(c.startswith("confirm:") for c in cbs) and any(c.startswith("mkcp:") for c in cbs)


def test_mode_auto_moysklad_error_falls_back(monkeypatch):
    patch_resolution(monkeypatch)
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "auto")
    monkeypatch.setattr(go, "create_document", AsyncMock(side_effect=MoySkladError("limit")))
    bot = fake_bot()
    run(guruh.handle_parsed(bot, make_message(), ORDER, "x"))
    assert "MoySklad zakazni qabul qilmadi: limit" in bot.sent[0]["text"]


def test_mode_confirm_unresolved_asks_choice(monkeypatch):
    patch_resolution(monkeypatch, unresolved=True)
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "confirm")
    asked = AsyncMock()
    monkeypatch.setattr(zakaz, "_ask_next_unresolved", asked)
    bot = fake_bot()
    run(guruh.handle_parsed(bot, make_message(), ORDER, "x"))
    assert "Avval aniq topilmagan" in bot.sent[0]["text"]
    asked.assert_awaited_once()


def test_confirm_button_creates_group_order(monkeypatch):
    patch_resolution(monkeypatch)
    monkeypatch.setattr(config, "GROUP_ORDER_MODE", "confirm")
    create = AsyncMock(return_value={"id": "z1", "name": "00042"})
    monkeypatch.setattr(go, "create_document", create)
    plain = AsyncMock()
    monkeypatch.setattr(zakaz, "create_document", plain)
    bot = fake_bot()
    run(guruh.handle_parsed(bot, make_message(), ORDER, "x"))
    did = next(iter(ds._drafts))
    msg = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(), delete=AsyncMock())
    cb = SimpleNamespace(data=f"confirm:{did}", from_user=SimpleNamespace(id=1, full_name="Admin"),
                         message=msg, answer=AsyncMock(), bot=bot)
    run(zakaz.cb_confirm(cb))
    plain.assert_not_called()
    assert create.await_args.kwargs["doc_type"] == "customerorder"
    assert database.group_sender_get(555)["agent_id"] == "C1"
    assert all(m["chat_id"] != GROUP_ID for m in bot.sent)             # guruhga yozilmaydi
    assert "00042" in msg.edit_text.await_args.args[0]


def test_duplicate_message_checked_once(monkeypatch):
    detect = AsyncMock(return_value={"is_order": False, "items": []})
    monkeypatch.setattr(go, "detect_text", detect)
    m = make_message()
    run(guruh.process_text(fake_bot(), m))
    run(guruh.process_text(fake_bot(), m))
    assert detect.await_count == 1


def test_ai_error_warns_once(monkeypatch):
    from ai import AIError
    monkeypatch.setattr(go, "detect_text", AsyncMock(side_effect=AIError("kalit yo'q")))
    guruh._last_ai_warning["t"] = 0
    bot = fake_bot()
    run(guruh.process_text(bot, make_message(mid=1)))
    run(guruh.process_text(bot, make_message(mid=2)))
    assert len(bot.sent) == 1 and "AI xatosi" in bot.sent[0]["text"]


# ---------- shaxsiy profil o'quvchisi (user_reader.py) ----------
import user_reader  # noqa: E402


def make_event(text="Fanta 10 ta", chat_id=GROUP_ID, uid=555, is_bot=False, photo=None, mid=77, ts=1_765_700_000):
    from datetime import UTC, datetime
    sender = SimpleNamespace(id=uid, first_name="Ali", last_name="Valiyev", username=None, bot=is_bot)
    chat = SimpleNamespace(id=chat_id, title="Mijozlar", username=None)
    return SimpleNamespace(
        chat_id=chat_id, raw_text=text, photo=photo,
        message=SimpleNamespace(id=mid, date=datetime.fromtimestamp(ts, UTC)),
        get_sender=AsyncMock(return_value=sender), get_chat=AsyncMock(return_value=chat),
        download_media=AsyncMock(return_value=b"\xff\xd8jpeg"),
    )


def test_reader_passes_watched_group_text(monkeypatch):
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)
    run(user_reader._on_message(make_event(), "BOT"))
    gm = seen.await_args.args[1]
    assert seen.await_args.args[0] == "BOT"
    assert (gm.chat_id, gm.message_id, gm.sender_id, gm.sender_name, gm.text) == \
        (GROUP_ID, 77, 555, "Ali Valiyev", "Fanta 10 ta")


@pytest.mark.parametrize("kw", [
    {"chat_id": -100999},          # tanlanmagan guruh
    {"is_bot": True},              # bot yozgan
    {"uid": 1},                    # admin (GROUP_SKIP_STAFF)
])
def test_reader_ignores(monkeypatch, kw):
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)
    run(user_reader._on_message(make_event(**kw), "BOT"))
    seen.assert_not_called()


def test_reader_photo(monkeypatch):
    img = AsyncMock()
    monkeypatch.setattr(guruh, "process_image", img)
    run(user_reader._on_message(make_event(text="", photo=object()), "BOT"))
    assert img.await_args.args[3] == "image/jpeg"


def test_reader_never_writes_to_telegram():
    """O'quvchi profilingiz nomidan hech narsa yubormaydi, o'qildi qilmaydi, hech kimni qo'shmaydi."""
    import inspect
    src = inspect.getsource(user_reader)
    for bad in ("send_message", "send_file", "forward", "send_read_acknowledge", "edit_message",
                "delete_messages", "reply(", "respond(", "Invite", "JoinChannel", "mark_read"):
        assert bad not in src, bad


def test_reader_bad_session_does_not_crash(monkeypatch):
    monkeypatch.setattr(config, "TG_API_ID", 1)
    monkeypatch.setattr(config, "TG_API_HASH", "x")
    monkeypatch.setattr(config, "TG_SESSION", "bu-noto'g'ri-satr")
    run(user_reader.run("BOT"))
    assert user_reader.status()["state"] == "unauthorized"


def test_reader_off_without_settings(monkeypatch):
    monkeypatch.setattr(config, "TG_SESSION", "")
    run(user_reader.run("BOT"))
    assert user_reader.status()["state"] == "off"


# ---------- guruhni tanlash (bot bilan shaxsiy chatda) ----------
def test_choose_and_toggle_group(monkeypatch):
    monkeypatch.setattr(config, "GROUP_ORDER_CHATS", set())
    monkeypatch.setattr(user_reader, "list_groups",
                        AsyncMock(return_value=[{"id": -100777, "title": "Mijozlar"}, {"id": -100888, "title": "Oila"}]))
    m = SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=1))
    run(guruh.cmd_choose(m))
    kb = m.answer.await_args.kwargs["reply_markup"]
    cbs = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert cbs == ["gsel:-100777", "gsel:-100888"]

    cb = SimpleNamespace(data="gsel:-100777", from_user=SimpleNamespace(id=1), answer=AsyncMock(),
                         message=SimpleNamespace(edit_text=AsyncMock()))
    run(guruh.cb_toggle(cb))
    assert -100777 in go.watched_chats()
    assert database.order_groups_all()[0]["title"] == "Mijozlar"
    run(guruh.cb_toggle(cb))
    assert -100777 not in go.watched_chats()


def test_choose_without_profile(monkeypatch):
    monkeypatch.setattr(user_reader, "list_groups", AsyncMock(side_effect=RuntimeError("Shaxsiy profil ulanmagan.")))
    m = SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=1))
    run(guruh.cmd_choose(m))
    assert "Shaxsiy profil ulanmagan" in m.answer.await_args.args[0] and "/oqish" in m.answer.await_args.args[0]


def test_guruhlar_shows_status(monkeypatch):
    m = SimpleNamespace(answer=AsyncMock())
    run(guruh.cmd_list(m))
    text = m.answer.await_args.args[0]
    assert "sinov" in text and "Shaxsiy profil" in text and str(GROUP_ID) in text


# ---------- marshrutlash (haqiqiy dispatcher) ----------
def _dispatch(text, chat_id, user_id, chat_type="supergroup"):
    from aiogram import Bot, Dispatcher
    from aiogram.types import Chat, Message, Update, User

    dp = Dispatcher()
    for r in all_routers:
        r._parent_router = None          # boshqa testdagi dispatcher'dan ajratish
        dp.include_router(r)
    try:
        msg = Message(message_id=5, date=0, chat=Chat(id=chat_id, type=chat_type, title="G"),
                      from_user=User(id=user_id, is_bot=False, first_name="A"), text=text)
        return run(dp.feed_update(Bot("1:test"), Update(update_id=1, message=msg)))
    finally:
        for r in all_routers:
            r._parent_router = None


def test_group_updates_to_bot_do_nothing(monkeypatch):
    """Bot guruhda bo'lmaydi; bo'lsa ham guruh xabari zakaz oqimini ishga tushirmaydi."""
    detect = AsyncMock()
    monkeypatch.setattr(go, "detect_text", detect)
    order_text = AsyncMock()
    monkeypatch.setattr(zakaz, "parse_text_order", order_text)
    _dispatch("fanta 10 ta", GROUP_ID, 1)
    detect.assert_not_called()
    order_text.assert_not_called()


# ---------- ikki profil ----------
def test_same_message_from_two_profiles_checked_once(monkeypatch):
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)
    run(user_reader._on_message(make_event(mid=77), "BOT"))     # 1-profil
    run(user_reader._on_message(make_event(mid=912), "BOT"))    # 2-profil (oddiy guruhda ID boshqacha)
    assert seen.await_count == 1
    run(user_reader._on_message(make_event(mid=78, ts=1_765_700_060), "BOT"))   # keyingi xabar
    assert seen.await_count == 2


def test_own_profiles_messages_skipped(monkeypatch):
    monkeypatch.setattr(config, "GROUP_SKIP_STAFF", False)
    user_reader._profiles[2] = {"state": "ok", "me_id": 777}
    seen = AsyncMock()
    monkeypatch.setattr(guruh, "process_text", seen)
    run(user_reader._on_message(make_event(uid=777), "BOT"))
    seen.assert_not_called()


class _FakeClient:
    def __init__(self, dialogs):
        self._d = dialogs

    async def iter_dialogs(self, limit=None):
        for d in self._d:
            yield d


def test_list_groups_merges_profiles():
    g = lambda i, t, grp=True: SimpleNamespace(id=i, name=t, is_group=grp)  # noqa: E731
    user_reader._profiles[1] = {"state": "ok", "client": _FakeClient([g(-1001, "A"), g(5, "Ali", False)])}
    user_reader._profiles[2] = {"state": "ok", "client": _FakeClient([g(-1001, "A"), g(-1002, "B")])}
    user_reader._profiles[3] = {"state": "unauthorized", "client": None}
    assert run(user_reader.list_groups()) == [{"id": -1001, "title": "A", "kind": "group"},
                                              {"id": -1002, "title": "B", "kind": "group"}]


def test_status_with_two_profiles(monkeypatch):
    monkeypatch.setattr(config, "TG_API_ID", 1)
    monkeypatch.setattr(config, "TG_API_HASH", "x")
    monkeypatch.setattr(config, "TG_SESSION", "s1")
    monkeypatch.setattr(config, "TG_SESSION_2", "s2")
    user_reader._profiles[1] = {"state": "unauthorized", "error": "TG_SESSION eskirgan"}
    user_reader._profiles[2] = {"state": "ok", "error": "", "name": "Do'kon"}
    assert user_reader.status()["state"] == "ok"
    m = SimpleNamespace(answer=AsyncMock())
    run(guruh.cmd_list(m))
    text = m.answer.await_args.args[0]
    assert "1-profil: ❌" in text and "2-profil (Do'kon): ✅ ulangan" in text


def test_choose_search_by_name(monkeypatch):
    monkeypatch.setattr(config, "GROUP_ORDER_CHATS", set())
    groups = [{"id": -100 - i, "title": f"Guruh {i}"} for i in range(60)] + [{"id": -100999, "title": "Cono Mijozlar"}]
    monkeypatch.setattr(user_reader, "list_groups", AsyncMock(return_value=groups))
    m = SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=1))
    run(guruh.cmd_choose(m))
    assert "Topildi: 61 ta" in m.answer.await_args.args[0] and "/guruh_tanlash nomi" in m.answer.await_args.args[0]
    kb = m.answer.await_args.kwargs["reply_markup"]
    nav = [b.callback_data for b in kb.inline_keyboard[-1]]
    assert nav == ["gpg:order:-1", "gpg:order:0", "gpg:order:1"]          # 4 sahifa, 20 tadan
    # 4-sahifa: oxirgisi (Cono Mijozlar) ham ko'rinadi
    for p in (1, 2, 3):
        run(guruh.cb_page(SimpleNamespace(data=f"gpg:order:{p}", from_user=SimpleNamespace(id=1), answer=AsyncMock(),
                                          message=SimpleNamespace(edit_text=AsyncMock()))))
    text, kb3 = guruh.picker_view(1, "order")
    assert "gsel:-100999" in [b.callback_data for row in kb3.inline_keyboard for b in row] and "4/4" in str(kb3)
    m2 = SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=1))
    run(guruh.cmd_choose(m2, SimpleNamespace(args="mijoz")))
    kb = m2.answer.await_args.kwargs["reply_markup"]
    assert [b.callback_data for row in kb.inline_keyboard for b in row] == ["gsel:-100999"]


def test_kirim_guruh_search_and_toggle(monkeypatch):
    import kirim
    from handlers import kirim as kh
    monkeypatch.setattr(user_reader, "list_groups", AsyncMock(return_value=[
        {"id": -1007, "title": "Snabjeniya Seh", "kind": "group"}, {"id": -1008, "title": "Oila", "kind": "group"}]))
    m = SimpleNamespace(answer=AsyncMock(), from_user=SimpleNamespace(id=1))
    run(kh.cmd_groups(m, SimpleNamespace(args="snab")))
    kb = m.answer.await_args.kwargs["reply_markup"]
    assert [b.callback_data for row in kb.inline_keyboard for b in row] == ["kg:-1007"]
    edit = AsyncMock()
    run(kh.cb_group(SimpleNamespace(data="kg:-1007", from_user=SimpleNamespace(id=1), answer=AsyncMock(),
                                    message=SimpleNamespace(edit_text=edit))))
    assert -1007 in kirim.watched_chats() and "✅ Snabjeniya Seh" in str(edit.await_args.kwargs["reply_markup"])
    run(kh.cb_group(SimpleNamespace(data="kg:-1007", from_user=SimpleNamespace(id=1), answer=AsyncMock(),
                                    message=SimpleNamespace(edit_text=AsyncMock()))))
    assert -1007 not in kirim.watched_chats()


def test_list_groups_includes_channels_no_limit():
    calls = []

    class C(_FakeClient):
        async def iter_dialogs(self, limit=None):
            calls.append(limit)
            for d in self._d:
                yield d
    g = lambda i, t, grp=True, ch=False: SimpleNamespace(id=i, name=t, is_group=grp, is_channel=ch)  # noqa: E731
    user_reader._profiles[1] = {"state": "ok", "client": C([g(-1003, "Kanal", False, True), g(-1001, "A")])}
    out = run(user_reader.list_groups())
    assert calls == [None] and [x["kind"] for x in out] == ["group", "channel"]
