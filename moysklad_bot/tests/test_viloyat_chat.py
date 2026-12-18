"""Chatdagi viloyat yuk xati oqimi: lug'atdagi tovarlar so'ralmaydi, faqat tushunilmaganlar — qadamma-qadam o'rgatiladi."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import database
import moysklad_api as api
import viloyat
import viloyat_doc
import waybill
from handlers import viloyat_chat as vc

PRODUCTS = {"Ложка маленькая (1-кг)": 5000, "Мондо зерно 1кг": 40000, "Трубка кора 100шт": 12000}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    viloyat.clear_cache()
    vc._SESS.clear()
    vc._AWAIT.clear()
    database.vil_meta_set("seed", "999")
    database.vil_item_set("КОШИК КИЧ", "Ложка маленькая (1-кг)", 1, None, None)
    database.vil_branch_set("ЗОМИН", "Зомин филиал")

    async def sp(q, limit=5):
        return [{"id": f"p{i}", "name": n, "archived": False, "meta": {"href": f"x/p{i}"},
                 "salePrices": [{"value": v * 100, "priceType": {"name": "Вилоят"}}]}
                for i, (n, v) in enumerate(PRODUCTS.items()) if q.lower() in n.lower()]

    async def sc(q, limit=5):
        return [{"id": "c1", "name": "Зомин филиал", "meta": {"href": "x/c1"}, "priceType": {"name": "Вилоят"}}] if q.lower() in "зомин филиал" else []

    monkeypatch.setattr(api, "search_products", sp)
    monkeypatch.setattr(api, "search_counterparty", sc)

    import customers

    async def no_names():
        return {}
    monkeypatch.setattr(customers, "counterparty_names", no_names)


def wb(text, branch="ЗОМИН", warnings=()):
    return {"branch": branch, "date": "2026-12-10", "text": text, "rows": [], "grand_total": None, "warnings": list(warnings)}


def msg(text=None, uid=1):
    return SimpleNamespace(from_user=SimpleNamespace(id=uid, full_name="Admin"), answer=AsyncMock(), text=text,
                           edit_text=AsyncMock())


def cb(data, uid=1):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid, full_name="Admin"), answer=AsyncMock(),
                           message=SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock()))


def last(m):
    a = m.answer.await_args
    return a.args[0], [(b.text, b.callback_data) for row in a.kwargs["reply_markup"].inline_keyboard for b in row]


def shown(c):
    a = c.message.edit_text.await_args
    return a.args[0], [(b.text, b.callback_data) for row in a.kwargs["reply_markup"].inline_keyboard for b in row]


def start(monkeypatch, text, **kw):
    async def fake_read(img, mt="image/jpeg"):
        return wb(text, **kw)
    monkeypatch.setattr(waybill, "read", fake_read)
    m = msg()
    return m, asyncio.run(vc.try_handle(m, "b64", "image/jpeg"))


def test_not_a_waybill_falls_back_to_normal_flow(monkeypatch):
    async def boom(img, mt="image/jpeg"):
        raise waybill.WaybillError("jadval yo'q")
    monkeypatch.setattr(waybill, "read", boom)
    m = msg()
    assert asyncio.run(vc.try_handle(m, "b64", "image/jpeg")) is False
    m.answer.assert_not_awaited()


def test_unrelated_order_photo_is_not_taken(monkeypatch):
    m, handled = start(monkeypatch, "Fanta 10\nSprite 5", branch="")
    assert handled is False


def test_known_products_are_not_asked_only_unknown_one(monkeypatch):
    m, handled = start(monkeypatch, "КОШИК КИЧ 5\nМОНДО ЗЕРНО 3")
    assert handled is True
    text, btns = last(m)
    assert "Tayyor: 1 qator" in text and "Ложка маленькая" in text and "25000" in text.replace(" ", "").replace(",", "")
    assert "«МОНДО ЗЕРНО»" in text and "lug'atda yo'q" in text
    assert "«КОШИК КИЧ»" not in text                       # lug'atdagi tovar haqida so'ralmaydi
    assert not any(d.startswith("vc:") for _, d in btns)    # tushunilmagani bor — hali yaratib bo'lmaydi
    assert vc._AWAIT[1]["stage"] == "product"


def test_teach_flow_saves_alias_then_ready_to_create(monkeypatch):
    m, _ = start(monkeypatch, "КОШИК КИЧ 5\nМОНДО ЗЕРНО 3")
    sid = next(iter(vc._SESS))

    async def go():
        q = msg("мондо")
        await vc.on_answer(q)                                  # tovar nomini yozdi
        _, btns = last(q)
        k = next(d for t, d in btns if "Мондо" in t)
        c1 = cb(k)
        await vc.cb_product(c1)                                # tovarni tanladi
        c2 = cb(f"vn:{sid}:1")
        await vc.cb_per(c2)                                    # «1 = nechta?»
        return c2

    c2 = asyncio.run(go())
    saved = next(a for a in database.vil_items_all() if a["alias"] == "МОНДО ЗЕРНО")
    assert saved["product"] == "Мондо зерно 1кг" and saved["per"] == 1
    text, btns = last(c2.message)
    assert "Tayyor: 2 qator" in text
    assert any(d == f"vc:{sid}" for _, d in btns)


def test_skip_during_teaching_skips_current_line_only(monkeypatch):
    m, _ = start(monkeypatch, "КОШИК КИЧ 5\nМОНДО ЗЕРНО 3\nТРУБКА КОРА 2")
    sid = next(iter(vc._SESS))
    c = cb(f"vs:{sid}:-1")
    asyncio.run(vc.cb_skip(c))
    text, _ = shown(c)
    assert "«ТРУБКА КОРА»" in text and "Tashlab ketilgan: 1" in text    # keyingisi so'raladi, birinchisi tashlandi
    assert "Tayyor: 1 qator" in text


def test_create_is_idempotent_and_skips_unresolved(monkeypatch):
    m, _ = start(monkeypatch, "КОШИК КИЧ 5\nМОНДО ЗЕРНО 3")
    sid = next(iter(vc._SESS))
    asyncio.run(vc.cb_skip(cb(f"vs:{sid}:-1")))             # МОНДО ЗЕРНО tashlandi
    calls = []

    async def fake_create(group, lines, agent, date, uid, name=""):
        calls.append((group, [ln["alias"] for ln in lines], agent["name"], date))
        return {"id": "D1", "name": "00123", "sum": 25000, "n": len(lines), "group": group}
    monkeypatch.setattr(viloyat_doc, "create_group", fake_create)
    c = cb(f"vc:{sid}")
    asyncio.run(vc.cb_create(c))
    assert calls == [("vil", ["КОШИК КИЧ"], "Зомин филиал", "2026-12-10")]
    final = c.message.edit_text.await_args.args[0]
    assert "yaratildi" in final and "00123" in final
    c2 = cb(f"vc:{sid}")
    asyncio.run(vc.cb_create(c2))                           # seans yopilgan — ikkinchi hujjat yaratilmaydi
    assert len(calls) == 1


def test_cannot_create_with_unresolved_lines(monkeypatch):
    m, _ = start(monkeypatch, "КОШИК КИЧ 5\nМОНДО ЗЕРНО 3")
    sid = next(iter(vc._SESS))
    c = cb(f"vc:{sid}")
    asyncio.run(vc.cb_create(c))
    c.answer.assert_awaited_with("Hali hal qilinmagan qatorlar bor.", show_alert=True)


def test_other_users_cannot_touch_session(monkeypatch):
    m, _ = start(monkeypatch, "КОШИК КИЧ 5")
    sid = next(iter(vc._SESS))
    c = cb(f"vc:{sid}", uid=2)
    asyncio.run(vc.cb_create(c))
    assert c.answer.await_args.kwargs.get("show_alert") is True


def test_unknown_agent_asks_for_name(monkeypatch):
    m, _ = start(monkeypatch, "КОШИК КИЧ 5", branch="НОМАЛУМ")
    text, btns = last(m)
    assert "kontragent" in text.lower() and vc._AWAIT[1]["stage"] == "agent"
    answer = msg("Зомин филиал")
    asyncio.run(vc.on_answer(answer))
    assert vc._SESS[next(iter(vc._SESS))]["branch"] == "Зомин филиал"
    assert "Kontragent: <b>Зомин филиал</b>" in last(answer)[0]          # endi aniqlandi


def test_doc_card_shows_full_details_and_date_warning():
    d = {"id": "D1", "name": "19311", "sum": 2500000, "n": 1, "group": "kond", "date": "30.11.2026 10:01", "state": "Не оплачено",
         "org": "UNIGEL BIZNES", "store": "Green life Склад", "payment": "Оплата наличными",
         "items": [{"name": "Чизкейк", "qty": 10, "price": 250000, "sum": 2500000}]}
    t = vc._doc_card("kond", d)
    for part in ("№ 19311", "konditor", "30.11.2026 10:01", "bugun emas", "UNIGEL BIZNES", "Green life", "Не оплачено",
                 "Оплата наличными", "Чизкейк — 10 × 250000 = 2500000", "Jami: <b>2500000</b>"):
        assert part in t, part
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone(timedelta(hours=5))).strftime("%d.%m.%Y 10:00")
    assert "bugun emas" not in vc._doc_card("vil", {**d, "date": now})


def test_create_group_reports_real_number_from_moysklad(monkeypatch):
    """MoySklad raqamni o'zgartirgan bo'lsa (POST javobi 19808, haqiqiy hujjat 19311) — haqiqiy raqam ko'rsatiladi."""
    async def create(**kw):
        return {"id": "D1", "name": "19808", "moment": "2026-11-30 08:01:00"}

    async def req(method, path, **kw):
        assert method == "GET" and path == "/entity/demand/D1"
        return {"id": "D1", "name": "19311", "moment": "2026-11-30 08:01:00.000", "state": {"name": "Не оплачено"}}

    async def cat(kind):
        return [{"id": "o1", "name": "UNIGEL BIZNES"}] if kind == "org" else [{"id": "s1", "name": "Green life Склад"}]

    async def pay(kind):
        return None

    async def state(name):
        return {"href": "x", "type": "state"}
    monkeypatch.setattr(api, "create_document", create)
    monkeypatch.setattr(api, "_request", req)
    monkeypatch.setattr(viloyat_doc, "get_catalog", cat)
    monkeypatch.setattr(viloyat_doc, "get_payment_options", pay)
    monkeypatch.setattr(viloyat_doc.autoship, "get_demand_state_meta", state)
    lines = [{"alias": "ЧИЗКЕЙК", "grp": "kond", "products": [{"id": "p1", "name": "Чизкейк", "qty": 10, "price": 250000, "sum": 2500000}]}]
    out = asyncio.run(viloyat_doc.create_group("kond", lines, {"id": "c1", "name": "Жиззах"}, "2026-11-30", 1))
    assert out["name"] == "19311" and out["date"] == "30.11.2026 10:01" and out["state"] == "Не оплачено"
    assert out["org"] == "UNIGEL BIZNES" and out["items"][0]["name"] == "Чизкейк"


# --- Kontragent topilmaganda: o'xshash nomlar tugma bo'lib chiqadi ---
def _names(monkeypatch, names):
    import customers

    async def cn():
        return names
    monkeypatch.setattr(customers, "counterparty_names", cn)


def test_agent_fuzzy_picker_when_search_misses(monkeypatch):
    _names(monkeypatch, {"k1": "Кухон Чархи (Наманган)", "k2": "Зомин филиал", "k3": "Кокон Навои"})
    calls = []

    async def full(method, path, **kw):
        calls.append(path)
        return {"priceType": {"name": "Вилоят"}}
    monkeypatch.setattr(api, "_request", full)
    m = msg()
    sid = "s1"
    vc._SESS[sid] = {"user": 1, "created": __import__("time").time(), "branch": "КУХОН ЧАРХИЙ", "date": "2026-12-15",
                     "text": "КОШИК КИЧ 1 5000", "branch0": "КУХОН ЧАРХИЙ", "learn": False, "note": "", "picks": {},
                     "skipped": set(), "agent_id": None, "done": {}, "busy": False, "warnings": []}
    asyncio.run(vc._send(m, sid))
    text, btns = last(m)
    assert "Qaysi kontragent" in text
    assert btns[0] == ("🏪 Кухон Чархи (Наманган)", f"va:{sid}:0")
    assert all("Зомин" not in b[0] for b in btns)
    # tugmani bosish — tanlanadi va eslab qolinadi, narx turi olinadi
    c = cb(f"va:{sid}:0")
    asyncio.run(vc.cb_agent(c))
    t, _ = shown(c)
    assert "Кухон Чархи (Наманган)" in t
    assert calls == ["/entity/counterparty/k1"]
    assert any(b["alias"] == "КУХОН ЧАРХИЙ" and b["agent"] == "Кухон Чархи (Наманган)" for b in database.vil_branches_all())


def test_agent_fuzzy_is_never_auto_picked(monkeypatch):
    _names(monkeypatch, {"k1": "Кухон Чархи"})
    res = asyncio.run(viloyat.preview("КУХОН ЧАРХИЙ", "КОШИК КИЧ 1 5000"))
    assert res["agent"] is None
    assert [a["name"] for a in res["agents"]] == ["Кухон Чархи"]


def test_agent_fuzzy_latin_and_word_order(monkeypatch):
    _names(monkeypatch, {"k1": "Kuxon Charxiy", "k2": "Чархий Кухон", "k3": "Самарканд Сиёб"})
    got = [a["name"] for a in asyncio.run(viloyat.find_agents("КУХОН ЧАРХИЙ"))]
    assert set(got) == {"Kuxon Charxiy", "Чархий Кухон"}


def test_agent_typed_part_gives_buttons(monkeypatch):
    _names(monkeypatch, {"k1": "Кухон Чархи (Наманган)", "k2": "Чархи Бозор"})
    got = [a["name"] for a in asyncio.run(viloyat.find_agents("чархи"))]
    assert "Кухон Чархи (Наманган)" in got and "Чархи Бозор" in got


def test_agent_names_error_keeps_old_message(monkeypatch):
    import customers

    async def boom():
        raise RuntimeError("net")
    monkeypatch.setattr(customers, "counterparty_names", boom)
    assert asyncio.run(viloyat.find_agents("ЯНГИ ФИЛИАЛ")) == []


def test_picking_similar_name_is_remembered(monkeypatch):
    """Rasmdan «КОНЧИК КИЧ» deb o'qildi (aslida КОШИК КИЧ): o'xshashi tanlansa — lug'atga yoziladi, keyin so'ralmaydi."""
    m, ok = start(monkeypatch, "КОНЧИК КИЧ 2")
    assert ok
    text, kb = last(m)
    data = next(d for t, d in kb if t.startswith("КОШИК КИЧ"))
    asyncio.run(vc.cb_pick(cb(data)))
    learned = {viloyat.key(a["alias"]): a["product"] for a in database.vil_items_all()}
    assert learned[viloyat.key("КОНЧИК КИЧ")] == "Ложка маленькая (1-кг)"
    m2, _ = start(monkeypatch, "КОНЧИК КИЧ 2")
    assert "Hammasi aniq" in last(m2)[0]
