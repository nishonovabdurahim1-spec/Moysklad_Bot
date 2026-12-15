"""Haqiqiy namuna: «Цех → НАВОИЙ, 08,12,2026» yuk xati. Kutilgan natija (MoySklad namunasi bo'yicha):
Организация UNIGEL BIZNES, Склад Green life Склад, Контрагент Кокон Навои, Тип оплаты Оплата наличными, holat Вилоят,
sana 08.12.2026. «Цех» (kimdan) — bu ombor, kontragent EMAS."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import autoship
import database
import moysklad_api as api
import viloyat
import viloyat_doc
import waybill
from handlers import viloyat_chat as vc

ROWS = [("СМЕС ВАН", None, 40), ("СМЕС ШОК", None, 40), ("СМЕС КЛУБ", None, 40), ("СМЕС БАН", None, 40), ("ШАРИК", 24, 72),
        ("СТАКАН КИЧ", None, 1000), ("КОФЕ СТАКАН 350 МЛ", None, 1000), ("КОШИК КИЧ", None, 5), ("КОФЕ СОБОЙ", None, 125),
        ("ТРУБКА КОРА", None, 1), ("ВАФЛИ СОБОЙ", None, 50), ("КОНТЕЙНЕР", None, 105), ("МОНДО ЗЕРНО", None, 2)]
PARSED = {"date": "08,12,2026", "from": "Цех", "to": "НАВОИЙ", "grand_total": None,
          "rows": [{"name": n, "boxes": b, "qty": q, "price": None, "total": None} for n, b, q in ROWS]}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    viloyat.clear_cache()
    vc._SESS.clear()
    vc._AWAIT.clear()
    database.vil_meta_set("seed", "999")
    seed = json.loads((Path(__file__).parent.parent / "viloyat_seed.json").read_text(encoding="utf-8"))
    names = {n for n, _, _ in ROWS}
    products = {}
    for it in seed["items"]:
        if it["alias"].upper() in names:
            database.vil_item_set(it["alias"], it["product"], it["per"], it.get("price"), it.get("note"), it.get("grp") or "")
            products[it["product"]] = None
    database.vil_branch_set("НАВОИЙ", "")                       # lug'atda filial bor, lekin kontragenti yo'q
    ids = {n: f"p{i}" for i, n in enumerate(products)}

    async def sp(q, limit=5):
        return [{"id": ids[n], "name": n, "archived": False, "meta": {"href": f"x/{ids[n]}"},
                 "salePrices": [{"value": 100000, "priceType": {"name": "Вилоят"}}]} for n in ids if q.lower() in n.lower()]

    async def sc(q, limit=5):     # MoySklad qidiruvi kabi: «НАВОИЙ» «Кокон Навои» ichida yo'q, «Кокон Навои» bor
        return [{"id": "c1", "name": "Кокон Навои", "meta": {"href": "x/c1"}, "priceType": {"name": "Вилоят"}}] \
            if q.lower() in "кокон навои" else []

    monkeypatch.setattr(api, "search_products", sp)
    monkeypatch.setattr(api, "search_counterparty", sc)

    import customers

    async def no_names():
        return {}
    monkeypatch.setattr(customers, "counterparty_names", no_names)

    async def read(img, mt="image/jpeg"):
        return waybill.build(PARSED)
    monkeypatch.setattr(waybill, "read", read)
    return ids


def msg(text=None):
    return SimpleNamespace(from_user=SimpleNamespace(id=1, full_name="Admin"), answer=AsyncMock(), text=text)


def cb(data):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=1, full_name="Admin"), answer=AsyncMock(),
                           message=SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock()))


def text_of(m):
    return m.answer.await_args.args[0]


def buttons(m):
    return [b.callback_data for row in m.answer.await_args.kwargs["reply_markup"].inline_keyboard for b in row]


def test_sample_waybill_end_to_end(monkeypatch, setup):
    ids = setup
    # 1) Filial kontragentsiz — faqat kontragent so'raladi, tovarlar haqida bitta ham savol yo'q
    m = msg()
    assert asyncio.run(vc.try_handle(m, "b64", "image/jpeg")) is True
    t = text_of(m)
    assert "Sana: 2026-12-08" in t and "НАВОИЙ" in t and "aniqlanmadi" in t
    assert "lug'atda yo'q" not in t and vc._AWAIT[1]["stage"] == "agent"
    # 2) Kontragent nomi bir marta aytiladi -> hammasi tayyor va filial eslab qolinadi
    a = msg("Кокон Навои")
    asyncio.run(vc.on_answer(a))
    t = text_of(a)
    assert "Kontragent: <b>Кокон Навои</b>" in t and "Eslab qoldim: НАВОИЙ → Кокон Навои" in t and "Tayyor: 13 qator" in t
    sid = next(iter(vc._SESS))
    assert f"vc:{sid}" in buttons(a)
    assert next(b for b in database.vil_branches_all() if b["alias"] == "НАВОИЙ")["agent"] == "Кокон Навои"
    # 3) Yaratish: Green life ombori, UNIGEL, naqd to'lov, Вилоят holati, 08.12.2026 sanasi
    calls, states = [], []

    async def catalog(kind, refresh=False):
        return [{"id": "o1", "name": 'ООО "UNIGEL BIZNES"'}] if kind == "org" else \
            [{"id": "s1", "name": "Green life Склад"}, {"id": "s2", "name": "Новый цех Склад"}, {"id": "s3", "name": "Сергили Склад"}]

    async def pay(doc_type, refresh=False):
        return {"attr_meta": {"href": "attr"}, "required": True,
                "options": [{"id": "1", "name": "Оплата наличными", "meta": {"href": "cash"}}, {"id": "2", "name": "Перечисление", "meta": {"href": "bank"}}]}

    async def state(name=None):
        states.append(name)
        return {"href": f"state/{name}"}

    async def create(**kw):
        calls.append(kw)
        return {"id": f"D{len(calls)}", "name": f"0010{len(calls)}"}
    monkeypatch.setattr(viloyat_doc, "get_catalog", catalog)
    monkeypatch.setattr(viloyat_doc, "get_payment_options", pay)
    monkeypatch.setattr(autoship, "get_demand_state_meta", state)
    monkeypatch.setattr(api, "create_document", create)
    c = cb(f"vc:{sid}")
    asyncio.run(vc.cb_create(c))
    assert "yaratildi" in c.message.edit_text.await_args.args[0] and calls
    for kw in calls:
        assert kw["organization_id"] == "o1" and kw["store_id"] == "s1" and kw["agent_id"] == "c1" and kw["doc_type"] == "demand"
        assert kw["attributes"][0]["value"]["meta"] == {"href": "cash"}
        assert kw["moment"][:7] == "2026-12" and kw["moment"][8:10] in ("07", "08")   # Toshkent/Moskva soat farqi
    assert "Вилоят" in states
    items = {i["product_id"]: i["quantity"] for kw in calls for i in kw["items"]}
    assert len(items) == 13
    shar = next(pid for n, pid in ids.items() if "Шарик" in n)
    assert items[shar] == 72                                    # 24 quti × 3 (KG/SHT ustuni)
    # 4) Keyingi safar xuddi shu filial endi kontragent so'ralmasdan keladi
    vc._SESS.clear()
    m2 = msg()
    assert asyncio.run(vc.try_handle(m2, "b64", "image/jpeg")) is True
    assert "Kontragent: <b>Кокон Навои</b>" in text_of(m2) and "Tayyor: 13 qator" in text_of(m2)
