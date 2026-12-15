"""Excel buyurtma (do'kon zanjiri, masalan «Теген»): fayl → kontragent → zakaz → otgruzka.

Fayl shabloni (har do'kon uchun alohida .xls/.xlsx):
    «Заказ № 000000413188 от 2026.12.11», Поставщик, Дата поставки, Компания, Название магazина, Адрес склада, Менеджер,
    Примечание, so'ng jadval: SKU | Название SKU | Ед.измерения | Количество | Цена закупки | Сумма | Штрихкод.

Qoidalar:
  * Kontragent = do'kon nomi («13 Наманган»). Topilmasa yaratiladi va buyurtma KUTISHDA qoladi: narx turini (MoySklad'da
    kontragent kartasida) siz sozlaysiz, keyin faylni qayta yuborasiz yoki «/excel» → «Otgruzka qilish» bosasiz.
  * Narx — faylniki EMAS (u har faylda har xil), kontragentning narx turi bo'yicha mahsulot narxi. Narx topilmasa — otgruzka YO'Q.
  * Mahsulot shtrix-kod bo'yicha topiladi (keyin artikul/kod, keyin aniq nom). Topilmasa yoki ikkita chiqsa — otgruzka YO'Q.
  * Bitta buyurtma raqami — bitta zakaz va bitta otgruzka: fayl qayta yuborilsa takrorlanmaydi.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
from datetime import datetime, timedelta

import autoship
import config
import database
import moysklad_api as api
from draft_store import get_catalog

logger = logging.getLogger(__name__)


class ExcelError(Exception):
    """Fayl o'qilmadi yoki shablonga mos emas (foydalanuvchiga ko'rsatiladi)."""


# ---------------------------------------------------------------- o'qish
_LABELS = {"поставщик": "supplier", "дата поставки": "delivery", "компания": "company", "название магазина": "store",
           "адрес склада": "address", "менеджер": "manager", "примечание": "note"}
_COLS = {"sku": "sku", "название sku": "name", "ед.измерения": "unit", "количество": "qty", "цена закупки": "price",
         "сумма": "sum", "штрихкод": "barcode"}
_TITLE = re.compile(r"заказ\s*№?\s*(\S+)\s+от\s+([\d./-]+)", re.I)
MAX_BYTES = 5 * 1024 * 1024


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).replace("\xa0", " ").split())


def _num(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(" ", "").replace("\xa0", "").replace(",", "."))
    except ValueError:
        return None


def _sheet_rows(data: bytes) -> list[list]:
    if data[:2] == b"PK":                                              # .xlsx
        import openpyxl
        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as e:
            raise ExcelError("Excel fayl ochilmadi (buzilgan bo'lishi mumkin).") from e
        return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    if data[:4] == b"\xd0\xcf\x11\xe0":                                # .xls
        import xlrd
        try:
            sh = xlrd.open_workbook(file_contents=data).sheet_by_index(0)
        except Exception as e:
            raise ExcelError("Excel fayl ochilmadi (buzilgan bo'lishi mumkin).") from e
        return [sh.row_values(r) for r in range(sh.nrows)]
    raise ExcelError("Bu Excel (.xls/.xlsx) fayl emas.")


def parse(data: bytes) -> dict:
    """-> {number, order_date, supplier, delivery, company, store, address, manager, note, lines: [{sku, name, unit, qty, price, barcode}]}"""
    if len(data) > MAX_BYTES:
        raise ExcelError("Fayl juda katta.")
    rows = _sheet_rows(data)
    out: dict = {"number": "", "order_date": "", "supplier": "", "delivery": "", "company": "", "store": "",
                 "address": "", "manager": "", "note": "", "lines": []}
    head_at = None
    for i, row in enumerate(rows):
        cells = [_text(c) for c in row]
        for j, c in enumerate(cells):
            m = _TITLE.search(c)
            if m and not out["number"]:
                out["number"], out["order_date"] = m.group(1), m.group(2)
            key = _LABELS.get(c.lower().rstrip(":"))
            if key and not out[key]:
                out[key] = next((x for x in cells[j + 1:] if x), "")
        low = [c.lower() for c in cells]
        if "sku" in low and "количество" in low:
            head_at = i
            break
    if not out["number"] or not out["store"] or head_at is None:
        raise ExcelError("Fayl buyurtma shabloniga o'xshamaydi (raqam, do'kon nomi yoki mahsulotlar jadvali topilmadi).")
    cols = {_COLS[c.lower()]: j for j, c in enumerate(_text(x) for x in rows[head_at]) if c.lower() in _COLS}
    if not {"sku", "qty"} <= cols.keys():
        raise ExcelError("Jadvalda SKU va Количество ustunlari topilmadi.")
    for row in rows[head_at + 1:]:
        get = lambda k, row=row: row[cols[k]] if k in cols and cols[k] < len(row) else ""  # noqa: E731
        sku, name = _text(get("sku")), _text(get("name"))
        if not sku and not name:
            continue                                                   # «Jami» qatori
        qty = _num(get("qty"))
        if qty is None or qty <= 0:
            raise ExcelError(f"«{name or sku}»: miqdor noto'g'ri ({_text(get('qty')) or 'bo`sh'}).")
        bc = _text(get("barcode"))
        out["lines"].append({"sku": sku, "name": name, "unit": _text(get("unit")), "qty": int(qty) if qty.is_integer() else qty,
                             "price": _num(get("price")) or 0, "barcode": bc})
    if not out["lines"]:
        raise ExcelError("Buyurtmada mahsulot yo'q.")
    return out


# ---------------------------------------------------------------- MoySklad
def _n(s: str | None) -> str:
    return " ".join((s or "").lower().replace("ё", "е").split())


async def find_counterparty(store: str) -> dict | None:
    """Do'kon nomi bo'yicha kontragent: aniq mos, aks holda nomi do'kon nomini o'z ichiga olgan YAGONA nomzod."""
    cand = await api.search_counterparty(store, limit=30)
    exact = [c for c in cand if _n(c.get("name")) == _n(store)]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise ExcelError(f"MoySklad'da «{store}» nomli {len(exact)} ta kontragent bor — bittasini qoldiring.")
    inside = [c for c in cand if _n(store) in _n(c.get("name"))]
    return inside[0] if len(inside) == 1 else None


async def create_agent(order: dict) -> dict:
    extra = {"description": f"Excel buyurtmadan yaratildi ({order['company'] or '—'})"}
    if order["address"]:
        extra["actualAddress"] = order["address"]
    tag = config.EXCEL_TAG or order["company"]
    if tag:
        extra["tags"] = [tag]
    try:
        return await api.create_counterparty(order["store"], extra)
    except api.MoySkladError:
        logger.warning("Kontragent qo'shimcha maydonlar bilan yaratilmadi — faqat nom bilan urinamiz", exc_info=True)
        return await api.create_counterparty(order["store"])


async def pick_org(supplier: str) -> dict:
    orgs = await get_catalog("org")
    s = _n(supplier)
    hit = [o for o in orgs if _n(o["name"]) and _n(o["name"]) in s]
    if hit:
        best = max(len(_n(o["name"])) for o in hit)
        hit = [o for o in hit if len(_n(o["name"])) == best]
    if len(hit) != 1:
        hit = [o for o in orgs if any(k in _n(o["name"]) for k in config.EXCEL_ORG_KEYWORDS)]
    if len(hit) != 1:
        raise autoship.ShippingError(f"Tashkilot aniqlanmadi («{supplier}»). Mavjud: {', '.join(o['name'] for o in orgs)}. "
                                     f"EXCEL_ORG_KEYWORDS ni sozlang.")
    return hit[0]


async def pick_store() -> dict:
    if not config.EXCEL_STORE_KEYWORD:
        st = await autoship.get_store()
        return {"id": st["id"], "name": st["name"]}
    stores = await get_catalog("store")
    hit = [s for s in stores if config.EXCEL_STORE_KEYWORD in _n(s["name"])]
    if len(hit) != 1:
        raise autoship.ShippingError(f"Ombor aniqlanmadi («{config.EXCEL_STORE_KEYWORD}»). Mavjud: {', '.join(s['name'] for s in stores)}")
    return hit[0]


_EAN_KEYS = ("ean13", "ean8", "code128", "gtin", "upc")


async def find_product(line: dict, cache: dict) -> dict:
    """Shtrix-kod → artikul/kod → aniq nom bo'yicha YAGONA mahsulot. Topilmasa/ikkita chiqsa — xato (taxmin qilinmaydi)."""
    key = (line["barcode"], line["sku"], _n(line["name"]))
    if key in cache:
        return cache[key]
    sku = line["sku"].strip().strip("_")
    bc, sku_n, name_n = line["barcode"], _n(sku), _n(line["name"])
    tries = [(bc, lambda p: any(b.get(k) == bc for b in p.get("barcodes") or [] for k in _EAN_KEYS)),
             (sku, lambda p: sku_n in (_n(p.get("article")), _n(p.get("code")))),
             (line["name"], lambda p: _n(p.get("name")) == name_n)]
    for query, ok in tries:
        if not query:
            continue
        found = [p for p in await api.search_products(query, limit=10) if ok(p)]
        if len(found) == 1:
            cache[key] = found[0]
            return found[0]
        if len(found) > 1:
            raise ExcelError(f"«{line['name']}»: MoySklad'da {len(found)} ta bir xil mahsulot ({', '.join(p['name'] for p in found[:3])}).")
    raise ExcelError(f"«{line['name']}» (shtrix-kod {line['barcode'] or '—'}) MoySklad'da topilmadi.")


async def price_items(order: dict, price_type: str, cache: dict) -> list[dict]:
    """Zakaz uchun [{product_id, quantity, price, name}]. Biror qator hal bo'lmasa — hammasi xabar bilan ExcelError."""
    items, problems = [], []
    for ln in order["lines"]:
        try:
            p = await find_product(ln, cache)
            price = api.price_for_type(p, price_type)
            if not price or price <= 0:
                problems.append(f"«{p['name']}»: «{price_type}» narxi yo'q")
                continue
            items.append({"product_id": p["id"], "quantity": ln["qty"], "price": price, "name": p["name"]})
        except ExcelError as e:
            problems.append(str(e))
    if problems:
        raise ExcelError("; ".join(problems))
    return items


# ---------------------------------------------------------------- jarayon
_LOCKS: dict[str, asyncio.Lock] = {}


def _lock(number: str) -> asyncio.Lock:
    return _LOCKS.setdefault(number, asyncio.Lock())


def _moment() -> str | None:
    return autoship.business_moment((datetime.utcnow() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"))


def _delivery_moment(delivery: str) -> str | None:
    m = re.match(r"^(\d{4})[./-](\d{2})[./-](\d{2})$", delivery or "")
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)} 12:00:00" if m else None


def money(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


async def process(order: dict, cache: dict | None = None) -> dict:
    """Bitta buyurtmani oxirigacha olib boradi. -> {"status": done|created|waiting|skipped|error, "store", "text", ...}
    done — otgruzka bor; created — yangi kontragent yaratildi (narx kerak); waiting — narx/mahsulot muammosi;
    skipped — avval otgruzka qilingan; error — MoySklad xatosi (qayta urinish mumkin)."""
    cache = {} if cache is None else cache
    number, store = order["number"], order["store"]
    base = {"number": number, "store": store}
    async with _lock(number):
        row = database.excel_get(number)
        if row and row["status"] == "done":
            return {**base, "status": "skipped", "text": f"allaqachon otgruzka qilingan: {row['demand_name'] or row['order_name']}"}
        database.excel_save(number, store=store, payload=order)         # yangi fayl — oxirgi variant saqlanadi (qayta urinish uchun)
        try:
            agent = await find_counterparty(store)
            if agent is None:
                await create_agent(order)
                database.excel_save(number, status="waiting", note="yangi kontragent: narx turini sozlang")
                return {**base, "status": "created", "text": "yangi kontragent yaratildi — MoySklad'da narx turini belgilang"}
            full = await api._request("GET", f"/entity/counterparty/{api.entity_id(agent)}")
            price_type = ((full.get("priceType") or {}).get("name") or "").strip()
            if not price_type:
                database.excel_save(number, status="waiting", note="kontragentda narx turi yo'q")
                return {**base, "status": "waiting", "text": "kontragentda narx turi belgilanmagan"}
            try:
                items = await price_items(order, price_type, cache)
            except ExcelError as e:
                database.excel_save(number, status="waiting", note=str(e)[:500])
                return {**base, "status": "waiting", "text": str(e)}
            org, st = await pick_org(order["supplier"]), await pick_store()
            order_id, order_name = (row or {}).get("order_id") or "", (row or {}).get("order_name") or ""
            total = sum(i["price"] * i["quantity"] for i in items)
            if not order_id:
                state = await autoship._collect_state_meta()
                desc = f"Excel № {number} · {order['company'] or '—'} · {store} · yetkazish {order['delivery'] or '—'}"
                body_items = [{k: i[k] for k in ("product_id", "quantity", "price")} for i in items]
                co = await api.create_document("customerorder", org["id"], st["id"], body_items, agent_id=api.entity_id(agent),
                                               description=desc, moment=_moment(), state_meta=state)
                order_id, order_name = co["id"], co.get("name", "?")
                database.excel_save(number, status="order", order_id=order_id, order_name=order_name, total=total, note="")
            try:
                demand = await autoship.create_shipment(order_id, state_name=config.EXCEL_DEMAND_STATE or None, exact=True, org=org)
            except autoship.ShippingSkip:
                demand = {"name": "(avval yaratilgan)"}
            database.excel_save(number, status="done", demand_name=demand.get("name", "?"), note="")
            return {**base, "status": "done", "text": f"{demand.get('name', '?')} · {money(total)} so'm", "total": total,
                    "demand": demand.get("name")}
        except (api.MoySkladError, autoship.ShippingError, ExcelError) as e:
            database.excel_save(number, note=str(e)[:500])
            logger.warning("Excel buyurtma %s (%s): %s", number, store, e)
            return {**base, "status": "error", "text": str(e)}
