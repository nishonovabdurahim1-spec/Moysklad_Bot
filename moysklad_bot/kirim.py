"""
kirim.py — Snabjeniya: guruhga tashlangan postavshik nakladnoyi rasmi -> MoySklad «Оприходование» qoralamasi.

Oqim (handlers/kirim.py boshqaradi):
  1. user_reader.py tanlangan guruhdagi rasmni beradi;
  2. read() rasmni AI bilan o'qiydi: postavshik, raqam, sana, qatorlar (nom, birlik, son, narx, jami) — arifmetika kodda tekshiriladi;
     «Izohlar» (kirim_notes) — siz yozgan tushuntirishlar — har safar AI'ga qo'shib beriladi;
  3. match() har qatorni MoySklad tovariga moslaydi: avval o'rgatilgan nomlar (kirim_aliases), keyin MoySklad qidiruvi;
  4. tasdiqlansa create_enter() Оприходование yaratadi. Tasdiqsiz MoySklad'ga hech narsa yozilmaydi.
"""
from __future__ import annotations

import logging
import re

import ai
import config
import database
import moysklad_api as api
import viloyat
from order_parser import _extract_json

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Sen ombor xodimisan: postavshikdan kelgan tovar nakladnoyi (накладная, заказ, счёт) rasmini o'qiysan.
Rasm qo'lda yozilgan, qiyshiq yoki xira bo'lishi mumkin. FAQAT JSON qaytar, boshqa matn yozma:
{"is_invoice": true/false,
 "supplier": "postavshik nomi (pechat, shtamp, «Организация», «Агент» yoki sarlavhadan)" yoki null,
 "number": "nakladnoy/zakaz raqami" yoki null,
 "date": "DD.MM.YYYY" yoki null,
 "rows": [{"name": "...", "unit": "шт/кг/...", "qty": son, "price": son yoki null, "total": son yoki null,
           "search": "MoySklad'da qidirish uchun qisqa nom"}],
 "grand_total": son yoki null,
 "remarks": ["rasmni o'qishda shubhali joylar, qisqa"]}
Qoidalar:
- Rasm tovar kirimi hujjati bo'lmasa (oddiy surat, chek emas, yozishma skrinshoti) — is_invoice: false, rows: [].
- Faqat to'ldirilgan tovar qatorlarini yoz. Jami, НДС, yetkazish xizmati qatorlarini tovar deb yozma.
- name: rasmda qanday yozilgan bo'lsa shunday. search: o'sha tovarning qisqa, umumiy nomi (brend, hajm/og'irlik bilan).
- Sonlarni bo'sh joysiz, kasr nuqta bilan yoz (14000, 2.5). Narx bitta birlik uchun.
- Qo'lda yozilgan yoki xira raqamda eng ehtimolini yoz va remarks'ga qo'sh."""


class InvoiceError(Exception):
    """Rasmni nakladnoy sifatida o'qib bo'lmadi (foydalanuvchiga ko'rsatiladi)."""


def _num(x) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = re.sub(r"[^\d,.\-]", "", str(x).replace(" ", ""))
    if s.count(",") == 1 and s.count(".") == 0:
        s = s.replace(",", ".")
    s = s.replace(",", "")
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


def fmt(x) -> str:
    x = float(x or 0)
    if x.is_integer():
        return f"{int(x):,}".replace(",", " ")
    return f"{x:,.3f}".rstrip("0").rstrip(".").replace(",", " ")


def _iso_date(s) -> str | None:
    m = re.search(r"(\d{1,2})\D+(\d{1,2})\D+(\d{2,4})", str(s or ""))
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    y += 2000 if y < 100 else 0
    return f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= d <= 31 and 1 <= mo <= 12 and 2000 <= y <= 2100 else None


def notes_prompt(extra: str = "") -> str:
    """Saqlangan izohlar (+ shu nakladnoy uchun yozilgan izoh) — AI'ga qo'shimcha ko'rsatma sifatida."""
    lines = [f"- {n['text']}" for n in database.kirim_notes_all()]
    if extra.strip():
        lines.append(f"- (shu nakladnoy uchun) {extra.strip()}")
    if not lines:
        return SYSTEM_PROMPT
    return SYSTEM_PROMPT + "\n\nEgasining tushuntirishlari (ularga albatta amal qil, qoidalardan ustun):\n" + "\n".join(lines)


def build(parsed: dict) -> dict:
    """AI javobi -> tozalangan nakladnoy + arifmetik tekshiruv ogohlantirishlari."""
    rows, warnings, sum_total = [], [], 0.0
    for r in parsed.get("rows") or []:
        name = " ".join(str(r.get("name") or "").split())
        if not name:
            continue
        qty, price, total = (_num(r.get(k)) for k in ("qty", "price", "total"))
        if price is None and qty and total:
            price = round(total / qty, 2)
        if total is None and qty and price is not None:
            total = qty * price
        if qty and price and total and abs(qty * price - total) > max(1.0, 0.001 * total):
            warnings.append(f"«{name}»: {fmt(qty)} × {fmt(price)} ≠ {fmt(total)} — rasmdan noto'g'ri o'qilgan bo'lishi mumkin.")
        if not qty or qty <= 0:
            warnings.append(f"«{name}»: soni o'qilmadi.")
        sum_total += total or 0
        rows.append({"name": name, "unit": " ".join(str(r.get("unit") or "").split()), "qty": qty or 0,
                     "price": price or 0, "total": total or 0,
                     "search": " ".join(str(r.get("search") or "").split()) or name})
    grand = _num(parsed.get("grand_total"))
    if grand and sum_total and abs(grand - sum_total) > 1:
        warnings.append(f"Qatorlar yig'indisi ({fmt(sum_total)}) nakladnoydagi jami ({fmt(grand)}) bilan mos emas.")
    warnings += [str(x) for x in (parsed.get("remarks") or []) if str(x).strip()][:3]
    return {"is_invoice": bool(parsed.get("is_invoice", True)) and bool(rows),
            "supplier": " ".join(str(parsed.get("supplier") or "").split()),
            "number": " ".join(str(parsed.get("number") or "").split()),
            "date": _iso_date(parsed.get("date")), "rows": rows, "grand_total": grand,
            "sum": sum_total, "warnings": warnings}


async def read(image_b64: str, media_type: str = "image/jpeg", caption: str = "", comment: str = "") -> dict:
    """Rasmni o'qiydi. comment — shu nakladnoy uchun siz yozgan tushuntirish (qayta o'qishda)."""
    text = "Ushbu rasmni o'qi va JSON qaytar."
    if caption.strip():
        text += f"\nRasm tagidagi yozuv: {caption.strip()}"
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_b64}},
              {"type": "text", "text": text}]
    system = notes_prompt(comment)
    raw = ""
    for attempt in range(2):                               # javob JSON bo'lmasa bir marta qayta so'raladi
        try:
            raw = await ai.ask(system, blocks, max_tokens=4000)
        except ai.AIError as e:
            raise InvoiceError(str(e)) from e
        try:
            return build(_extract_json(raw))
        except (ValueError, AttributeError, TypeError) as e:
            logger.error("Nakladnoy javobini o'qib bo'lmadi (%d): %s | %s", attempt + 1, e, raw[:300])
            blocks = blocks[:1] + [{"type": "text", "text": text + "\nJavobing JSON emas edi yoki chala qoldi. "
                                    "FAQAT bitta to'liq JSON obyekt qaytar, boshqa hech narsa yozma."}]
    raise InvoiceError("AI javobini tushunib bo'lmadi (JSON emas). Rasmni qayta tashlang yoki /ai_test bilan AI'ni tekshiring.")


# ----------------------------------------------------------------------
# Tovarlarni moslashtirish
# ----------------------------------------------------------------------
def akey(name: str) -> str:
    return viloyat.key(name)


def _prod(row: dict) -> dict:
    return {"id": api.entity_id(row), "name": row.get("name", "?"), "uom": (row.get("uom") or {}).get("name", "")}


async def _search(q: str) -> list[dict]:
    try:
        return [r for r in await api.search_products(q, limit=20) if not r.get("archived")]
    except api.MoySkladError as e:
        logger.warning("Tovar qidiruvida xato: %s", e)
        return []


async def candidates(name: str, search: str = "") -> list[dict]:
    """O'xshash MoySklad tovarlari [{id, name, uom, score}] — eng yaqini birinchi."""
    found: dict[str, dict] = {}
    queries = [q for q in dict.fromkeys([search, name]) if q]
    words = [w for w in akey(search or name).split() if len(w) >= 3 and not w.replace(".", "").isdigit()]
    queries += words[:2]
    for q in queries:
        for r in await _search(q):
            p = _prod(r)
            found.setdefault(p["id"], p)
        if len(found) >= 15:
            break
    k1, k2 = akey(name), akey(search)
    for p in found.values():
        pk = akey(p["name"])
        p["score"] = max(viloyat._ratio(k1, pk), viloyat._ratio(k2, pk) if k2 else 0)
    return sorted(found.values(), key=lambda p: -p["score"])[:6]


async def match(rows: list[dict], picks: dict | None = None) -> list[dict]:
    """Har qator uchun: {status: ok|maybe|none, product, per, candidates}. picks = {qator raqami: product} (shu seansda tanlangan)."""
    picks = picks or {}
    out = []
    for i, r in enumerate(rows):
        res = {"status": "none", "product": None, "per": 1.0, "candidates": [], "learned": False}
        if i in picks:
            res.update(status="ok", product=picks[i]["product"], per=picks[i].get("per", 1.0))
        else:
            learned = database.kirim_alias_get(akey(r["name"]))
            if learned:
                res.update(status="ok", learned=True, per=learned["per"],
                           product={"id": learned["product_id"], "name": learned["product_name"]})
            else:
                cands = await candidates(r["name"], r.get("search", ""))
                exact = next((c for c in cands if akey(c["name"]) in (akey(r["name"]), akey(r.get("search", "")))), None)
                if exact:
                    res.update(status="ok", product=exact)
                else:
                    res.update(status="maybe" if cands else "none", candidates=cands)
        out.append(res)
    return out


def learn(name: str, product: dict, per: float = 1) -> None:
    """«Nakladnoyda shunday yozilsa — bu MoySklad'dagi shu tovar». Keyingi safar so'ralmaydi."""
    database.kirim_alias_set(akey(name), name, product["id"], product["name"], per)


# ----------------------------------------------------------------------
# Guruhlar va Оприходование
# ----------------------------------------------------------------------
def watched_chats() -> set[int]:
    return set(config.KIRIM_CHATS) | {g["chat_id"] for g in database.kirim_groups_all()}


async def place(user_id: int) -> tuple[dict | None, dict | None]:
    """(tashkilot, ombor) {id, name}: KIRIM_*_KEYWORDS bo'yicha, bo'lmasa admin /setup da tanlagani."""
    import draft_store
    org, store = await draft_store.default_selection(user_id)
    if config.KIRIM_ORG_KEYWORDS:
        hit, _ = viloyat.pick_by_keywords(await draft_store.get_catalog("org"), config.KIRIM_ORG_KEYWORDS, "Tashkilot")
        org = hit or org
    if config.KIRIM_STORE_KEYWORDS:
        hit, _ = viloyat.pick_by_keywords(await draft_store.get_catalog("store"), config.KIRIM_STORE_KEYWORDS, "Ombor")
        store = hit or store
    return org, store


def positions(rows: list[dict], matched: list[dict], skipped: set[int]) -> list[dict]:
    """Оприходование qatorlari: son × per, narx ÷ per (MoySklad birligida)."""
    items = []
    for i, (r, m) in enumerate(zip(rows, matched, strict=False)):
        if i in skipped or m["status"] != "ok" or not r["qty"]:
            continue
        per = float(m["per"] or 1)
        items.append({"product_id": m["product"]["id"], "name": m["product"]["name"],
                      "quantity": round(r["qty"] * per, 3), "price": round((r["price"] or 0) / per, 2)})
    return items


def description(inv: dict, link: str | None, sender: str, comment: str = "") -> str:
    parts = ["Snabjeniya (bot)"]
    if inv.get("supplier"):
        parts.append(f"Postavshik: {inv['supplier']}")
    if inv.get("number"):
        parts.append(f"№ {inv['number']}")
    if inv.get("date"):
        parts.append(f"sana {inv['date']}")
    if sender:
        parts.append(f"yuborgan: {sender}")
    if comment.strip():
        parts.append(f"izoh: {comment.strip()}")
    if link:
        parts.append(link)
    return "; ".join(parts)[:4000]


async def create_enter(org_id: str, store_id: str, items: list[dict], desc: str) -> dict:
    if not items:
        raise api.MoySkladError("Yaratiladigan qator yo'q.")
    return await api.create_document("enter", org_id, store_id, items, description=desc)
