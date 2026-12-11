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
unit: "dona" (dona/ta/шт/штук), "quti" (quti/коробка/кор/блок), "kg" (kg/кг), aniq bo'lmasa null.
Faqat JSON qaytar, boshqa hech narsa yozma:
{"items":[{"name":"mahsulot nomi izohdagidek","quantity":son,"unit":"dona|quti|kg|null"}]}
Mahsulot yo'q bo'lsa: {"items":[]}"""

_BOX = ("quti", "box", "коробка", "кор")
_BOXY = ("короб", "кор", "упак", "блок", "пачк", "quti", "box")


def _is_box_uom(name: str | None) -> bool:
    n = _norm(name)
    return any(n.startswith(b) for b in _BOXY)


async def box_ratio(p: dict, uom_name: str | None) -> float | None:
    """1 quti = nechta asosiy birlik. Tartib: tovar o'zi quti hisobida -> MoySklad «упаковки» -> /quti bilan o'rgatilgani. None = noma'lum."""
    if _is_box_uom(uom_name):
        return 1.0
    cand = []
    packs = p.get("packs") or []
    if packs:
        import abarot
        uoms = await abarot._uoms()
        for pk in packs:
            href = ((pk.get("uom") or {}).get("meta") or {}).get("href", "")
            if pk.get("quantity"):
                cand.append((uoms.get(href.rsplit("/", 1)[-1], ""), float(pk["quantity"])))
    boxy = [q for nm, q in cand if _is_box_uom(nm)]
    if len(boxy) == 1:
        return boxy[0]
    if len(cand) == 1:
        return cand[0][1]
    return database.box_size_get(p.get("id") or (p.get("meta") or {}).get("href", "").rsplit("/", 1)[-1])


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


async def extract(comment: str) -> list[dict]:
    """Izohdan mahsulot qatorlarini ajratadi. Raqam yo'q izoh (manzil, salom) uchun AI chaqirilmaydi."""
    text = (comment or "").strip()
    if len(text) < 3 or not re.search(r"\d", text):
        return []
    try:
        raw = await ai.ask(SYSTEM_PROMPT, [{"type": "text", "text": text[:2000]}], max_tokens=800)
    except ai.AIError as e:
        logger.warning("Izoh tahlili AI xatosi: %s", e)
        return []
    return parse_items(raw)


async def resolve(items: list[dict], rows: list[dict], price_type: str | None) -> dict:
    """-> {"positions": [otgruzka pozitsiyalari], "added": ["Fanta × 5"], "skipped": ["... sababi"]}
    Tovar loyihadagi comment_items.match_line (Cyrillic/Latin, noaniq yozuvga chidamli) bilan moslanadi;
    faqat status «ok» (aniq) bo'lganlar qo'shiladi."""
    import comment_items
    existing = {((r.get("assortment") or {}).get("meta") or {}).get("href") for r in rows}
    seen: set[str] = set()
    positions, added, skipped = [], [], []
    for it in items:
        name, qty, unit = it["name"], it["quantity"], it.get("unit") or ""
        q = f"{qty:g}"
        boxes = unit in _BOX
        m = await comment_items.match_line({"raw": name, "name": name, "qty": qty, "unit": unit})
        top = m.get("matches") or []
        if m.get("status") != "ok":
            hint = f" (o'xshash: {', '.join(c['name'] for c in top[:2])})" if top else ""
            skipped.append(f"«{name}» × {q} — {'aniq emas' if top else 'bazadan topilmadi'}{hint}, o'zingiz qo'shing")
            continue
        c = top[0]
        try:
            p = await api._request("GET", f"/entity/product/{c['id']}")
        except api.MoySkladError:
            skipped.append(f"«{c['name']}» × {q} — MoySklad'dan o'qib bo'lmadi, o'zingiz qo'shing")
            continue
        href = (p.get("meta") or {}).get("href")
        if href in existing or href in seen:
            skipped.append(f"«{c['name']}» — buyurtmada allaqachon bor, takror qo'shilmadi")
            continue
        if boxes:
            ratio = await box_ratio(p, c.get("uom"))
            if not ratio:
                skipped.append(f"«{c['name']}» × {q} quti — 1 quti nechta ekani noma'lum. O'rgating: /quti {c['name']} = 12")
                continue
            label = f"{c['name']} × {q} quti" + (f" = {qty * ratio:g}" if ratio != 1 else "")
            qty = qty * ratio
        elif unit == "kg" and not _norm(c.get("uom")).startswith(("кг", "kg", "килограмм")):
            skipped.append(f"«{c['name']}» × {q} kg — tovar kg da emas, o'zingiz tekshiring")
            continue
        price = api.price_for_type(p, price_type)
        if price is None:
            price = api.get_product_price(p)
        positions.append({"assortment": {"meta": p["meta"]}, "quantity": qty, "price": int(round(price * 100))})
        seen.add(href)
        added.append(label if boxes else f"{c['name']} × {q}")
    return {"positions": positions, "added": added, "skipped": skipped}
