import unittest
"""Nakladnoy PDF: yasalishi, imzolangan havola, API va Telegram tugmasi."""
import asyncio
import re

import invoice
from tests.helpers import make_init_data  # noqa: F401  (auth() quyida test_webapp_api dagidek)

DATA = {
    "number": "18813", "date": "24.11.2026 11:48", "order_name": "11856", "org": 'ООО "UNIGEL BIZNES"',
    "agent": "Абдурахим <оператор> & Ko", "store": "Green life Склад", "total": 28125,
    "items": [{"name": "Пробиотик Йогурт (Клубника)", "quantity": 4, "price": 4500, "discount": 0, "sum": 18000},
              {"name": "Йогурт " * 20, "quantity": 2.5, "price": 4500, "discount": 10, "sum": 10125}],
}


def test_render_pdf_is_valid_and_handles_cyrillic_and_markup():
    pdf = invoice.render_pdf(DATA)
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF") and len(pdf) > 5000
    assert b"DejaVuSans" in pdf                                    # kirill uchun shrift PDF ichiga joylangan


def test_render_pdf_many_items_makes_more_pages():
    many = dict(DATA, items=[DATA["items"][0]] * 120)
    assert len(re.findall(rb"/Type\s*/Page\b", invoice.render_pdf(many))) >= 2


def test_formatting_helpers():
    assert invoice.fmt_num(4500) == "4 500" and invoice.fmt_num(2.5) == "2,5" and invoice.fmt_num(1234567) == "1 234 567"
    assert invoice.tashkent_time("2026-11-24 09:48") == "24.11.2026 11:48"      # MSK -> Toshkent (+2 soat)
    assert invoice.tashkent_time("") == ""


def test_signed_link_valid_expired_tampered():
    exp, sig = invoice.sign_link("secret", "ord-1", now=1000)
    assert invoice.check_link("secret", "ord-1", str(exp), sig, now=1001)
    assert not invoice.check_link("secret", "ord-2", str(exp), sig, now=1001)        # boshqa zakaz
    assert not invoice.check_link("other", "ord-1", str(exp), sig, now=1001)         # boshqa kalit
    assert not invoice.check_link("secret", "ord-1", str(exp), sig, now=exp + 1)     # muddati o'tgan
    assert not invoice.check_link("secret", "ord-1", "abc", sig)
    assert not invoice.check_link("secret", "ord-1", str(exp), "")


def test_build_invoice_uses_demand_number(monkeypatch):
    async def fake_detail(oid):
        return {"name": "11856", "moment": "2026-11-24 09:48", "org": "Org", "agent": "Ag", "store": "St",
                "items": DATA["items"], "total": 28125, "demand_id": "dem-1"}

    async def fake_request(method, path, **kw):
        if path.startswith("/entity/customerorder/"):
            return {"name": "11856"}
        assert path == "/entity/demand/dem-1"
        return {"name": "18813", "moment": "2026-11-24 10:30:00.000"}

    async def no_official(did, *a):
        return None

    monkeypatch.setattr(invoice, "_official_pdf", no_official)
    monkeypatch.setattr(invoice, "INVOICE_FALLBACK", True)
    monkeypatch.setattr(invoice.appdata, "order_detail", fake_detail)
    monkeypatch.setattr(invoice.api, "_request", fake_request)
    pdf, name = asyncio.run(invoice.build_invoice("ord-1"))
    assert name == "Nakladnaya_18813.pdf" and pdf.startswith(b"%PDF-")


class OfficialFormTests(unittest.TestCase):
    def test_official_pdf_used_then_fallback(self):
        import asyncio
        from unittest import mock
        import invoice
        invoice._tpl_cache.clear()
        tpl = [{"name": "Товарно-транспортная накладная", "meta": {"href": "x"}}]
        with mock.patch.object(invoice.api, "list_print_templates", mock.AsyncMock(return_value=tpl)), \
             mock.patch.object(invoice.api, "export_print_pdf", mock.AsyncMock(return_value=b"%PDF-official")):
            self.assertEqual(asyncio.run(invoice._official_pdf("d1")), b"%PDF-official")
        invoice._tpl_cache.clear()
        with mock.patch.object(invoice.api, "list_print_templates", mock.AsyncMock(return_value=[])):
            self.assertIsNone(asyncio.run(invoice._official_pdf("d1")))


def test_build_invoice_official_returns_tuple(monkeypatch):
    async def fake_request(method, path, **kw):
        return {"name": "11856", "demands": [{"meta": {"href": "https://x/entity/demand/dem-9"}}]}

    async def official(did):
        assert did == "dem-9"
        return b"%PDF-off"

    monkeypatch.setattr(invoice.api, "_request", fake_request)
    monkeypatch.setattr(invoice, "_official_pdf", official)
    assert asyncio.run(invoice.build_invoice("ord-1")) == (b"%PDF-off", "Nakladnaya_11856.pdf")


def test_build_doc_invoice_supply(monkeypatch):
    seen = {}

    async def official(did, entity="demand", name=None):
        seen.update(did=did, entity=entity, name=name); return b"%PDF-s"

    async def fake_request(method, path, **kw): return {"name": "00482"}
    monkeypatch.setattr(invoice, "_official_pdf", official)
    monkeypatch.setattr(invoice.api, "_request", fake_request)
    pdf, name = asyncio.run(invoice.build_doc_invoice("supply", "abc12345"))
    assert pdf == b"%PDF-s" and name == "Nakladnaya_supply_00482.pdf"
    assert seen["entity"] == "supply" and "Приход" in seen["name"]


def test_build_invoice_official_error_is_shown(monkeypatch):
    async def fake_request(method, path, **kw):
        return {"name": "11856", "demands": [{"meta": {"href": "https://x/entity/demand/dem-9"}}]}

    async def boom(*a, **k):
        raise invoice.api.MoySkladError("«Накладная» shabloni topilmadi. MoySklad'dagilar: A, B")

    monkeypatch.setattr(invoice.api, "_request", fake_request)
    monkeypatch.setattr(invoice, "_find_template", boom)
    invoice._tpl_cache.clear()
    import pytest
    with pytest.raises(invoice.api.MoySkladError) as e:
        asyncio.run(invoice.build_invoice("ord-1"))
    assert "topilmadi" in str(e.value) and "A, B" in str(e.value)
