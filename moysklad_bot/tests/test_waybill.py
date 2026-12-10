"""waybill.py testlari: yuk xat (rasm) javobini qatorlarga aylantirish va arifmetik tekshiruv."""
import asyncio

import pytest

import waybill

NAMANGAN = {"date": "02.12.2026", "from": "Цех", "to": "НАМАНГАН № 1", "grand_total": 12_100_000, "rows": [
    {"name": "СМЕС ВАН", "boxes": None, "qty": 170, "price": 30000, "total": 5_100_000},
    {"name": "ШАРИК", "boxes": 33, "qty": 99, "price": 75000, "total": 7_425_000},
    {"name": "СИРОП МЯТА", "boxes": None, "qty": 2, "price": 55000, "total": 110_000}]}


def test_boxes_are_used_when_present_else_qty():
    r = waybill.build(NAMANGAN)
    assert r["text"].splitlines() == ["СМЕС ВАН 170", "ШАРИК 33", "СИРОП МЯТА 2"]      # ШАРИК: quti soni (33), 99 emas
    assert r["branch"] == "НАМАНГАН № 1" and r["date"] == "2026-12-02"


def test_non_numeric_boxes_text_is_ignored():
    r = waybill.build({"to": "ЖИЗЗАХ", "rows": [{"name": "ПТИЧИЙ", "boxes": "ТОРТ", "qty": 20, "price": 65000, "total": 1_300_000}]})
    assert r["text"] == "ПТИЧИЙ 20" and not r["warnings"]


def test_arithmetic_mismatch_warns():
    bad = {"to": "ТЕРМИЗ", "grand_total": 999, "rows": [{"name": "НОН СР", "boxes": None, "qty": 2, "price": 68000, "total": 130000}]}
    w = waybill.build(bad)["warnings"]
    assert any("НОН СР" in x for x in w) and any("jami" in x for x in w)


def test_empty_rows_error_and_date_forms():
    with pytest.raises(waybill.WaybillError):
        waybill.build({"rows": [{"name": "", "qty": None}]})
    assert waybill._iso_date("02,12,26") == "2026-12-02" and waybill._iso_date("xato") is None


def test_read_uses_model_answer(monkeypatch):
    async def fake(image_b64, media_type):
        return NAMANGAN
    monkeypatch.setattr(waybill, "_ask", fake)
    assert asyncio.run(waybill.read("AAAA"))["rows"][1]["use"] == 33
