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


def test_word_in_boxes_column_becomes_part_of_name():
    """«СОНИ» ustunidagi so'z — ta'm/tur: БОН БОН КОКОС va БОН БОН БАНАН bitta «БОН БОН» ga tushib qolmasin."""
    r = waybill.build({"to": "ФАРГОНА", "rows": [
        {"name": "ПТИЧИЙ", "boxes": "ТОРТ", "qty": 20, "price": 65000, "total": 1_300_000},
        {"name": "БОН БОН", "boxes": "КОКОС", "qty": 5, "price": 49500, "total": 247_500},
        {"name": "КФС", "boxes": "ЗХИЛ", "qty": 15, "price": 37800, "total": 567_000},
        {"name": "ШАРИК", "boxes": 12, "qty": 36, "price": 80000, "total": 2_880_000}]})
    assert r["text"].splitlines() == ["ПТИЧИЙ ТОРТ 20", "БОН БОН КОКОС 5", "КФС ЗХИЛ 15", "ШАРИК 12"]
    assert not r["warnings"]


def test_prompt_lists_dictionary_names():
    import database
    database.vil_item_set("КОШИК КИЧ", "Ложка маленькая (1-кг)", 1, None, None)
    assert "КОШИК КИЧ" in waybill._prompt()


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
