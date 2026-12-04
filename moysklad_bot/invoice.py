"""Nakladnoy (накладная) PDF: zakaz / otgruzka ma'lumotidan A4 hujjat yasaydi.

Hujjat MoySklad'dagi pozitsiyalardan olinadi, shuning uchun zakazda o'zgartirilgan son/narx ham aks etadi.
Kirill harflari uchun loyihaga qo'shilgan DejaVu shrifti ishlatiladi (serverga shrift o'rnatish shart emas).
"""
from __future__ import annotations

import hashlib
import logging
import hmac
import io
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from config import INVOICE_FALLBACK, INVOICE_TEMPLATE, INVOICE_TEMPLATE_ORDER, INVOICE_TEMPLATE_SUPPLY
import appdata
import moysklad_api as api

logger = logging.getLogger(__name__)

FONT_DIR = Path(__file__).parent / "assets" / "fonts"
LINK_TTL = 10 * 60          # chop etish havolasi amal qilish muddati, soniya
_fonts_ready = False


def _register_fonts() -> None:
    global _fonts_ready
    if _fonts_ready:
        return
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    pdfmetrics.registerFont(TTFont("DV", str(FONT_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DV-B", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFontFamily("DV", normal="DV", bold="DV-B")
    _fonts_ready = True


def fmt_num(v: float) -> str:
    """4500 -> '4 500', 2.5 -> '2,5' (minglar bo'sh joy bilan)."""
    v = round(float(v), 3)
    whole, frac = divmod(abs(v), 1)
    s = f"{int(whole):,}".replace(",", " ")
    if frac:
        s += "," + f"{frac:.3f}".split(".")[1].rstrip("0")
    return ("-" if v < 0 else "") + s


def tashkent_time(moment: str | None) -> str:
    """MoySklad vaqti (Moskva, UTC+3) -> Toshkent (UTC+5): '2026-11-24 09:48' -> '24.11.2026 11:48'."""
    try:
        dt = datetime.strptime((moment or "")[:16], "%Y-%m-%d %H:%M") + timedelta(hours=2)
    except ValueError:
        return ""
    return dt.strftime("%d.%m.%Y %H:%M")


def render_pdf(data: dict) -> bytes:
    """data: number, date, order_name, org, agent, store, items[{name, quantity, price, discount, sum}], total."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    _register_fonts()

    base = ParagraphStyle("b", fontName="DV", fontSize=9.5, leading=13)
    bold = ParagraphStyle("bb", parent=base, fontName="DV-B")
    title = ParagraphStyle("t", parent=base, fontName="DV-B", fontSize=15, leading=19, spaceAfter=2)
    small = ParagraphStyle("s", parent=base, fontSize=8.5, textColor=colors.HexColor("#555555"))
    right = ParagraphStyle("r", parent=base, alignment=2)

    def esc(t) -> str:
        return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=f"Накладная № {data['number']}", author=data.get("org") or "")
    story = [Paragraph(f"Накладная № {esc(data['number'])} от {esc(data['date'])}", title)]
    if data.get("order_name") and data["order_name"] != data["number"]:
        story.append(Paragraph(f"к заказу № {esc(data['order_name'])}", small))
    story.append(Spacer(1, 6 * mm))

    head = Table([
        [Paragraph("Поставщик:", small), Paragraph(esc(data.get("org") or "—"), bold)],
        [Paragraph("Покупатель:", small), Paragraph(esc(data.get("agent") or "—"), bold)],
        [Paragraph("Склад:", small), Paragraph(esc(data.get("store") or "—"), base)],
    ], colWidths=[28 * mm, None])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    story += [head, Spacer(1, 6 * mm)]

    has_disc = any(i.get("discount") for i in data["items"])
    header = ["№", "Наименование", "Кол-во", "Цена"] + (["Скидка"] if has_disc else []) + ["Сумма"]
    rows = [[Paragraph(f"<b>{h}</b>", base if h == "Наименование" else right) for h in header]]
    for n, it in enumerate(data["items"], 1):
        row = [Paragraph(str(n), right), Paragraph(esc(it["name"]), base),
               Paragraph(fmt_num(it["quantity"]), right), Paragraph(fmt_num(it["price"]), right)]
        if has_disc:
            row.append(Paragraph(f"{fmt_num(it.get('discount') or 0)}%", right))
        row.append(Paragraph(fmt_num(it["sum"]), right))
        rows.append(row)
    widths = [10 * mm, None, 20 * mm, 26 * mm] + ([21 * mm] if has_disc else []) + [30 * mm]
    items = Table(rows, colWidths=widths, repeatRows=1)
    items.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F0EEF9")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story += [items, Spacer(1, 4 * mm)]

    story.append(Paragraph(f"<b>Итого: {fmt_num(data['total'])} сум</b>", right))
    story.append(Paragraph(f"Всего наименований: {len(data['items'])}", right))
    story.append(Spacer(1, 18 * mm))
    sign = Table([[Paragraph("Отпустил: ______________________", base), Paragraph("Получил: ______________________", base)]],
                 colWidths=[None, None])
    story.append(sign)
    doc.build(story)
    return buf.getvalue()


_tpl_cache: dict = {}
last_error = ""           # oxirgi rasmiy nakladnoy xatosi (foydalanuvchiga ko'rsatiladi)


async def _find_template(entity: str = "demand", name: str | None = None) -> dict | None:
    """MoySklad chop etish shabloni (nomi bo'yicha); topilgani eslab qolinadi."""
    want = (INVOICE_TEMPLATE if name is None else name or "").lower()
    key = (entity, want)
    if key in _tpl_cache:
        return _tpl_cache[key]
    items = await api.list_print_templates(entity)
    names = [t["name"] for t in items]
    # o'zingiz yaratgan (custom) shablonlar tayyor (embedded) shablonlardan oldin qidiriladi
    items = sorted(items, key=lambda t: not t.get("custom"))
    found = next((t for t in items if t["name"].lower() == want), None) \
        or next((t for t in items if want and want in t["name"].lower()), None)
    if not found:
        logger.error("Chop etish shabloni %r (%s) topilmadi. Mavjudlari: %s", want, entity, names)
        raise api.MoySkladError(f"«{name if name is not None else INVOICE_TEMPLATE}» shabloni topilmadi. "
                                f"MoySklad'dagilar: {', '.join(names) or 'yo‘q'}")
    _tpl_cache[key] = found
    return found


async def _official_pdf(doc_id: str, entity: str = "demand", name: str | None = None) -> bytes | None:
    """MoySklad'ning o'z nakladnoyi; muvaffaqiyatsiz bo'lsa None (keyin oddiy PDF ishlatiladi)."""
    global last_error
    try:
        tpl = await _find_template(entity, name)
        return await api.export_print_pdf(entity, doc_id, tpl["meta"])
    except Exception as e:
        logger.exception("MoySklad nakladnoyi olinmadi (%s %s)", entity, doc_id)
        last_error = str(e) or e.__class__.__name__
        return None


DOC_TEMPLATES = {"supply": lambda: INVOICE_TEMPLATE_SUPPLY, "demand": lambda: INVOICE_TEMPLATE}


async def build_doc_invoice(doc_type: str, doc_id: str) -> tuple[bytes, str]:
    """Kirim/chiqim hujjati uchun MoySklad'ning o'z nakladnoyi (masalan «Приходная накладная»)."""
    if doc_type not in DOC_TEMPLATES:
        raise api.MoySkladError("Bu hujjat turi uchun nakladnoy yo'q.")
    pdf = await _official_pdf(doc_id, doc_type, DOC_TEMPLATES[doc_type]())
    if not pdf:
        raise api.MoySkladError(f"MoySklad nakladnoyi olinmadi: {last_error or 'noma’lum xato'}")
    try:
        name = (await api._request("GET", f"/entity/{doc_type}/{doc_id}")).get("name") or doc_id[:8]
    except api.MoySkladError:
        name = doc_id[:8]
    safe = re.sub(r"[^0-9A-Za-z._-]+", "_", str(name)) or "doc"
    return pdf, f"Nakladnaya_{doc_type}_{safe}.pdf"


async def build_invoice(order_id: str) -> tuple[bytes, str]:
    """Zakaz bo'yicha nakladnoy PDF (bayt) va fayl nomi. Otgruzka bo'lsa, uning raqami va sanasi olinadi."""
    global last_error
    last_error = ""
    # tez yo'l: otgruzka bo'lsa, MoySklad'ning o'z PDF'i (og'ir zakaz tafsilotlarisiz)
    o: dict = {}
    try:
        o = await api._request("GET", f"/entity/customerorder/{order_id}")
        dem_ref = (o.get("demands") or [{}])[0].get("meta", {}).get("href", "")
    except api.MoySkladError:
        dem_ref = ""
    if dem_ref:
        official = await _official_pdf(dem_ref.rstrip("/").split("/")[-1].split("?")[0])
        if official:
            safe = re.sub(r"[^0-9A-Za-z._-]+", "_", str(o.get("name") or "")) or "doc"
            return official, f"Nakladnaya_{safe}.pdf"
    else:
        # otgruzka hali yo'q: zakazning o'zini MoySklad shabloni («Заказ покупателя») bo'yicha chiqaramiz
        official = await _official_pdf(order_id, "customerorder", INVOICE_TEMPLATE_ORDER)
        if official:
            safe = re.sub(r"[^0-9A-Za-z._-]+", "_", str(o.get("name") or "")) or "doc"
            return official, f"Zakaz_{safe}.pdf"
    if not INVOICE_FALLBACK:
        raise api.MoySkladError(f"MoySklad nakladnoyi olinmadi: {last_error or 'otgruzka/zakaz topilmadi'}")
    d = await appdata.order_detail(order_id)
    number, moment = d["name"], d["moment"]
    if d.get("demand_id"):
        try:
            dem = await api._request("GET", f"/entity/demand/{d['demand_id']}")
            number = dem.get("name") or number
            moment = (dem.get("moment") or moment or "")[:16]
        except api.MoySkladError:
            pass                                   # otgruzka o'qilmasa — zakaz raqami bilan davom etamiz
    pdf = render_pdf({
        "number": number, "date": tashkent_time(moment), "order_name": d["name"], "org": d["org"],
        "agent": d["agent"], "store": d["store"], "items": d["items"], "total": d["total"],
    })
    safe = re.sub(r"[^0-9A-Za-z._-]+", "_", str(number)) or "doc"
    return pdf, f"Nakladnaya_{safe}.pdf"


# ---- imzolangan havola: brauzerda (tashqarida) ochish va chop etish uchun; Authorization sarlavhasi kerak emas ----
def _sig(secret: str, order_id: str, exp: int) -> str:
    key = hashlib.sha256(("invoice-link:" + secret).encode()).digest()
    return hmac.new(key, f"{order_id}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def sign_link(secret: str, order_id: str, now: float | None = None) -> tuple[int, str]:
    exp = int((now if now is not None else time.time()) + LINK_TTL)
    return exp, _sig(secret, order_id, exp)


def check_link(secret: str, order_id: str, exp: str, sig: str, now: float | None = None) -> bool:
    try:
        e = int(exp)
    except (TypeError, ValueError):
        return False
    if e < (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(_sig(secret, order_id, e), sig or "")
