"""Snabjeniya: guruhdagi nakladnoy rasmi -> Оприходование (faqat tasdiq bilan), o'rgatish va izohlar."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import ai
import database
import draft_store
import kirim
import moysklad_api as api
from handlers import kirim as kh
from handlers.guruh import GroupMsg

PRODUCTS = ["Лёд 3 кг", "Лёд глыба 2 кг", "Стакан 300 мл"]

AI_JSON = """{"is_invoice": true, "supplier": "Ice Lab Tash", "number": "N12", "date": "18.12.2026",
 "rows": [{"name": "Лёд пищевой Ice Lab 3кг", "unit": "шт", "qty": 20, "price": 14000, "total": 280000, "search": "Лёд 3 кг"},
          {"name": "Лёд пищевой Ice Lab ГЛЫБЫ 2кг", "unit": "шт", "qty": 5, "price": 9000, "total": 45000, "search": "Лёд глыба"}],
 "grand_total": 325000, "remarks": []}"""


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    kh._SESS.clear()
    kh._AWAIT.clear()
    kh._seen.clear()
    for a in database.kirim_aliases_all():
        database.kirim_alias_delete(a["akey"])
    for n in database.kirim_notes_all():
        database.kirim_note_delete(n["id"])

    async def sp(q, limit=5):
        ql = q.lower()
        return [{"id": f"p{i}", "name": n, "meta": {"href": f"https://x/entity/product/p{i}"}}
                for i, n in enumerate(PRODUCTS) if any(w in n.lower() for w in ql.split() if len(w) >= 3)]
    monkeypatch.setattr(api, "search_products", sp)

    async def place(uid):
        return {"id": "o1", "name": "Org"}, {"id": "s1", "name": "Sklad"}
    monkeypatch.setattr(kirim, "place", place)

    calls = {"prompts": []}

    async def ask(system, blocks, max_tokens=4096):
        calls["prompts"].append(system)
        return AI_JSON
    monkeypatch.setattr(ai, "ask", ask)
    return calls


def bot():
    b = SimpleNamespace(send_photo=AsyncMock(), edit_message_text=AsyncMock())
    b.send_message = AsyncMock(return_value=SimpleNamespace(message_id=77))
    return b


def gm(mid=5):
    return GroupMsg(chat_id=-1001, chat_title="Snabjeniya Seh", message_id=mid, sender_id=9, sender_name="Искандар")


def cb(data, uid=1):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=uid, full_name="Admin"), answer=AsyncMock(),
                           bot=bot(), message=SimpleNamespace(answer=AsyncMock(), delete=AsyncMock()))


def test_build_checks_arithmetic():
    inv = kirim.build({"rows": [{"name": "A", "qty": "20", "price": "14 000", "total": "290000"}], "grand_total": 1})
    assert inv["rows"][0]["price"] == 14000
    assert any("≠" in w for w in inv["warnings"]) and any("jami" in w for w in inv["warnings"])


def test_not_invoice_is_silent(monkeypatch):
    async def ask(system, blocks, max_tokens=4096):
        return '{"is_invoice": false, "rows": []}'
    monkeypatch.setattr(ai, "ask", ask)
    b = bot()
    assert run(kh.process_image(b, gm(), "aGk=", "image/jpeg")) is None
    b.send_message.assert_not_called()


def test_flow_learn_and_confirm(monkeypatch):
    b = bot()
    sid = run(kh.process_image(b, gm(), "aGk=", "image/jpeg"))
    s = kh._SESS[sid]
    assert s["matched"][0]["status"] == "ok"            # «search» nomi aynan mos — so'ralmaydi
    assert s["matched"][1]["status"] == "maybe"
    text = b.send_message.call_args.args[1]
    assert "Лёд 3 кг" in text and "❓" in text
    assert database.kirim_log_get(sid)["status"] == "kutilmoqda"

    # tasdiq — muammoli qator bor ekan, yaratilmaydi
    created = AsyncMock(return_value={"id": "e1", "name": "00042"})
    monkeypatch.setattr(api, "create_document", created)
    run(kh.cb_confirm(cb(f"ky:{sid}")))
    created.assert_not_called()

    # o'xshashini tanlash -> nisbat 1 -> eslab qolinadi
    k = next(k for k, c in enumerate(s["matched"][1]["candidates"]) if c["name"] == "Лёд глыба 2 кг")
    run(kh.cb_pick(cb(f"kp:{sid}:1:{k}")))
    run(kh.cb_per(cb(f"kn:{sid}:1")))
    assert database.kirim_alias_get(kirim.akey("Лёд пищевой Ice Lab ГЛЫБЫ 2кг"))["product_name"] == "Лёд глыба 2 кг"

    run(kh.cb_confirm(cb(f"ky:{sid}")))
    args, kwargs = created.call_args
    assert args[0] == "enter" and args[1] == "o1" and args[2] == "s1"
    assert [(i["product_id"], i["quantity"], i["price"]) for i in args[3]] == [("p0", 20, 14000), ("p1", 5, 9000)]
    assert "Ice Lab" in kwargs["description"]
    assert database.kirim_log_get(sid)["status"] == "tasdiqlandi"

    run(kh.cb_confirm(cb(f"ky:{sid}")))                 # ikkinchi bosish — ikkinchi hujjat yo'q
    assert created.call_count == 1

    # keyingi nakladnoyda o'rgatilgan nom so'ralmaydi
    sid2 = run(kh.process_image(bot(), gm(6), "aGk=", "image/jpeg"))
    assert all(m["status"] == "ok" for m in kh._SESS[sid2]["matched"])


def test_per_multiplies_qty_and_divides_price():
    rows = [{"name": "X", "qty": 2, "price": 120, "total": 240}]
    m = [{"status": "ok", "product": {"id": "p", "name": "X"}, "per": 12}]
    assert kirim.positions(rows, m, set()) == [{"product_id": "p", "name": "X", "quantity": 24, "price": 10}]


def test_comment_rereads_and_can_become_rule(setup):
    sid = run(kh.process_image(bot(), gm(7), "aGk=", "image/jpeg"))
    run(kh.cb_comment(cb(f"kc:{sid}")))
    msg = SimpleNamespace(from_user=SimpleNamespace(id=1, full_name="Admin"), text="2-qator soni 6", bot=bot(),
                          answer=AsyncMock(return_value=SimpleNamespace(edit_text=AsyncMock())))
    run(kh.on_answer(msg))
    assert "2-qator soni 6" in setup["prompts"][-1]
    assert kh._SESS[sid]["note_offer"]
    run(kh.cb_keep_note(cb(f"kk:{sid}")))
    assert [n["text"] for n in database.kirim_notes_all()] == ["2-qator soni 6"]
    assert "2-qator soni 6" in kirim.notes_prompt()


def test_cancel_writes_nothing(monkeypatch):
    created = AsyncMock()
    monkeypatch.setattr(api, "create_document", created)
    sid = run(kh.process_image(bot(), gm(8), "aGk=", "image/jpeg"))
    run(kh.cb_cancel(cb(f"kx:{sid}")))
    run(kh.cb_confirm(cb(f"ky:{sid}")))
    created.assert_not_called()
    assert database.kirim_log_get(sid)["status"] == "bekor"


def test_watched_chats(monkeypatch):
    database.kirim_group_add(-555, "Snab", 1)
    assert -555 in kirim.watched_chats()
    database.kirim_group_remove(-555)
    assert -555 not in kirim.watched_chats()
    assert draft_store  # import ishlatildi
