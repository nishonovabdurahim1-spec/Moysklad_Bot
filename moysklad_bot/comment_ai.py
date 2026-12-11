"""comment_ai.py — zakaz izohidagi qo'shimcha mahsulotlarni AI bilan ajratib, otgruzkaga qo'shish.
(comment_items.py — Mini App ko'rinishi uchun oddiy parser; bu modul uning moslashtirgichi match_line dan foydalanadi.)

Misol izoh: «Manzil: Chilonzor. +5 ta fanta 1.5, 2 ta sprite. Telefon 90 123 45 67» -> fanta ×5 va sprite ×2 qo'shiladi,
manzil va telefon e'tiborga olinmaydi. Xavfsizlik qoidalari (xato tovar yuborib yubormaslik uchun):
  • faqat bazadan ANIQ topilgan (bitta variant yoki nomi aynan mos) tovar qo'shiladi;
  • buyurtmada allaqachon bor tovar takror qo'shilmaydi;
  • quti/noaniq birlik, topilmagan yoki bir nechta variantli tovar qo'shilmaydi — adminga «tekshiring» deb aytiladi.
"""
import json
import logging
import re

import ai
import database
import moysklad_api as api

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Sen ombor-savdo yordamchisisan. Buyurtma izohidan FAQAT qo'shimcha MAHSULOT qatorlarini ajrat (nom + miqdor).
Izoh o'zbekcha, ruscha yoki aralash bo'lishi mumkin (lotin yoki kirill harflarda).
Manzil, telefon raqami, ism, vaqt, to'lov, yetkazib berish, salomlashish va boshqa gaplarni E'TIBORGA OLMA.
Faqat aniq aytilgan mahsulotlarni qaytar. Taxmin qilma. Miqdori aniq bo'lmagan qatorni qo'shma.
Mahsulot nomini izohda yozilganidek qoldir (tarjima qilma, to'g'rilama).
ADMIN TUZATISHI: tochka yozuvidan keyin «=», «->», «→», «=>» yoki «aslida» bilan boshqa yozuv bo'lsa, bu admin yozgan tuzatish:
shu qator uchun FAQAT tuzatilgan variantni qaytar, tochka yozganini qaytarma. Masalan:
«gorila 1 blok = Горилла 12 шт» -> {"name":"Горилла","quantity":12,"unit":"dona"}.
unit: "dona" (dona/ta/шт/штук), "quti" (quti/коробка/кор/блок), "kg" (kg/кг), aniq bo'lmasa null.
Faqat JSON qaytar, boshqa hech narsa yozma:
{"items":[{"name":"mahsulot nomi izohdagidek","quantity":son,"unit":"dona|quti|kg|null"}]}
Mahsulot yo'q bo'lsa: {"items":[]}"""

_BOX = ("quti", "box", "коробка", "кор")


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").lower().replace("ё", "е")).strip()


def parse_items(raw: str) -> list[dict]:
    """AI javobidan [{name, quantity, unit}] — buzuq/noto'g'ri qatorlar tashlab ketiladi."""
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    items = data.get("items") if isinstance(data, dict) else None
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        try:
            name = " ".join(str(it.get("name") or "").split())[:120]
            qty = float(str(it.get("quantity")).replace(",", "."))
        except (TypeError, ValueError, AttributeError):
            continue
        if not name or not 0 < qty <= 100000:
            continue
        unit = _norm(it.get("unit")) if it.get("unit") else ""
        out.append({"name": name, "quantity": qty, "unit": unit})
    return out


def _dictionary_only(text: str) -> list[dict]:
    """AI ishlamaganda: izohni oddiy qatorlarga bo'lib, faqat O'RGATILGAN (lug'atdagi) so'zlarni oladi."""
    import comment_alias
    import comment_items
    rows = database.comment_aliases_all()
    out = []
    for it in comment_items.parse_comment(text):
        if it["qty"] and 0 < it["qty"] <= 100000 and comment_alias.lookup(it["name"], rows):
            out.append({"name": it["name"], "quantity": it["qty"], "unit": it["unit"]})
    return out


async def extract(comment: str) -> list[dict]:
    """Izohdan mahsulot qatorlarini ajratadi. Raqam yo'q izoh (manzil, salom) uchun AI chaqirilmaydi.
    AI ishlamasa — faqat lug'atda bor so'zlar olinadi (lug'at AI'siz ham ishlaydi)."""
    text = (comment or "").strip()
    if len(text) < 3 or not re.search(r"\d", text):
        return []
    try:
        raw = await ai.ask(SYSTEM_PROMPT, [{"type": "text", "text": text[:2000]}], max_tokens=800)
    except ai.AIError as e:
        logger.warning("Izoh tahlili AI xatosi: %s — faqat lug'at ishlatiladi", e)
        return _dictionary_only(text)
    return parse_items(raw)


async def resolve(items: list[dict], rows: list[dict], price_type: str | None) -> dict:
    """-> {"positions": [otgruzka pozitsiyalari], "added": ["Fanta × 5"], "skipped": ["... sababi"]}
    Avval admin o'rgatgan lug'at (comment_alias) tekshiriladi; topilmasa tovar comment_items.match_line (Cyrillic/Latin,
    noaniq yozuvga chidamli) bilan moslanadi — faqat status «ok» (aniq) bo'lganlar qo'shiladi."""
    import comment_alias
    import comment_items
    existing = {((r.get("assortment") or {}).get("meta") or {}).get("href") for r in rows}
    seen: set[str] = set()
    positions, added, skipped = [], [], []
    dictionary = database.comment_aliases_all()

    async def add(pid: str, name: str, qty: float, check_kg_uom: str | None = None) -> None:
        """Bitta mahsulotni (MoySklad'dan o'qib) pozitsiyaga qo'shadi; takror/noto'g'ri bo'lsa skipped'ga yozadi."""
        q = f"{qty:g}"
        try:
            p = await api._request("GET", f"/entity/product/{pid}")
        except api.MoySkladError:
            skipped.append(f"«{name}» × {q} — MoySklad'dan o'qib bo'lmadi, o'zingiz qo'shing")
            return
        href = (p.get("meta") or {}).get("href")
        if href in existing or href in seen:
            skipped.append(f"«{name}» — buyurtmada allaqachon bor, takror qo'shilmadi")
            return
        if check_kg_uom is not None and not _norm(check_kg_uom).startswith(("кг", "kg", "килограмм")):
            skipped.append(f"«{name}» × {q} kg — tovar kg da emas, o'zingiz tekshiring")
            return
        price = api.price_for_type(p, price_type)
        if price is None:
            price = api.get_product_price(p)
        positions.append({"assortment": {"meta": p["meta"]}, "quantity": qty, "price": int(round(price * 100))})
        seen.add(href)
        added.append(f"{name} × {q}")

    for it in items:
        name, qty, unit = it["name"], it["quantity"], it.get("unit") or ""
        q = f"{qty:g}"
        entry = comment_alias.lookup(name, dictionary)
        if entry:                                            # admin o'rgatgan so'z: aniq shu mahsulot(lar)
            found, missing = await comment_alias.products_of(entry)
            for m in missing:
                skipped.append(f"«{name}» → lug'atdagi «{m}» MoySklad'da topilmadi (nomi o'zgargan yoki arxivda), o'zingiz qo'shing")
            fq = comment_alias.final_qty(entry, qty, unit)
            for prod in found:
                await add(prod["id"], prod["name"], fq)
            continue
        if unit in _BOX:
            skipped.append(f"«{name}» × {q} quti — quti/dona noaniq, o'zingiz tekshiring")
            continue
        m = await comment_items.match_line({"raw": name, "name": name, "qty": qty, "unit": unit})
        top = m.get("matches") or []
        if m.get("status") != "ok":
            hint = f" (o'xshash: {', '.join(c['name'] for c in top[:2])})" if top else ""
            skipped.append(f"«{name}» × {q} — {'aniq emas' if top else 'bazadan topilmadi'}{hint}, o'zingiz qo'shing")
            continue
        c = top[0]
        await add(c["id"], c["name"], qty, check_kg_uom=(c.get("uom") or "") if unit == "kg" else None)
    return {"positions": positions, "added": added, "skipped": skipped}
