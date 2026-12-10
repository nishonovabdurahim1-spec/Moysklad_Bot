"""
waybill.py — «ЙУК ХАТИ» (viloyatga yuk xati) rasmini o'qish: filial, sana va «nom + son» qatorlari.

Claude (vision) jadvalni o'qiydi, keyin kod arifmetikani tekshiradi (son × narx = jami, qatorlar yig'indisi = umumiy jami).
Natija Mini App'dagi Viloyat ekranini to'ldiradi; hech narsa MoySklad'ga o'zi yozilmaydi.

Son qoidasi: «СОНИ» (quti) ustuni to'lgan va raqam bo'lsa — shuni olamiz (ШАРИК 33 → bot 3 ga ko'paytiradi),
aks holda «КГ/ШТ» ustunidagi sonni.
"""
import asyncio
import json
import logging
import re

import aiohttp

import config
from order_parser import _extract_json

logger = logging.getLogger(__name__)
_TIMEOUT = aiohttp.ClientTimeout(total=90)

SYSTEM_PROMPT = """Sen o'zbek tilidagi (kirill) «ЙУК ХАТИ» jadvalini rasmdan o'qiysan.
Jadval ustunlari: №, МАХСУЛОТ НОМИ, СОНИ, КГ/ШТ, НАРХИ, УМУМИЙ НАРХИ. Tepada: САНА (sana), КИМДАН (kimdan), КИМГА (kimga = filial).
FAQAT JSON qaytar, boshqa matn yozma:
{"date": "DD.MM.YYYY" yoki null, "from": "...", "to": "...",
 "rows": [{"name": "...", "boxes": son yoki null, "qty": son yoki null, "price": son yoki null, "total": son yoki null}],
 "grand_total": son yoki null}
Qoidalar:
- Faqat to'ldirilgan qatorlarni yoz (bo'sh qatorlar, jami «-» bo'lganlar kerak emas).
- name: rasmda qanday yozilgan bo'lsa, shunday (qisqartmalarni ochma, tarjima qilma).
- boxes: «СОНИ» ustuni. Bo'sh bo'lsa yoki raqam bo'lmasa (masalan «ТОРТ») — null.
- qty: «КГ/ШТ» ustuni. price: «НАРХИ». total: «УМУМИЙ НАРХИ». Sonlarni bo'sh joysiz, kasr nuqta bilan yoz (65000, 7.965).
- grand_total: pastdagi «УМУМИЙ НАРХИ» jami summasi.
- Qo'l bilan yozilgan yoki xira raqamda ham eng ehtimolini yoz."""


class WaybillError(Exception):
    """Rasmni o'qib bo'lmadi (foydalanuvchiga ko'rsatiladi)."""


def _num(x) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = re.sub(r"[^\d,.\-]", "", str(x)).replace(",", ".")
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:.3f}".rstrip("0").rstrip(".")


def _iso_date(s) -> str | None:
    m = re.search(r"(\d{1,2})\D+(\d{1,2})\D+(\d{2,4})", str(s or ""))
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    y += 2000 if y < 100 else 0
    return f"{y:04d}-{mo:02d}-{d:02d}" if 1 <= d <= 31 and 1 <= mo <= 12 and 2000 <= y <= 2100 else None


def build(parsed: dict) -> dict:
    """Claude javobi -> Mini App uchun natija + arifmetik tekshiruv ogohlantirishlari."""
    rows, lines, warnings, sum_total = [], [], [], 0.0
    for r in parsed.get("rows") or []:
        name = " ".join(str(r.get("name") or "").split())
        if not name:
            continue
        boxes, qty, price, total = (_num(r.get(k)) for k in ("boxes", "qty", "price", "total"))
        use = boxes if boxes and boxes > 0 else qty
        if not use or use <= 0:
            warnings.append(f"«{name}»: son o'qilmadi, qatorni qo'lda yozing.")
            continue
        if qty and price and total and abs(qty * price - total) > max(1.0, 0.001 * total):
            warnings.append(f"«{name}»: {_fmt(qty)} × {_fmt(price)} ≠ {_fmt(total)} — rasmdan noto'g'ri o'qilgan bo'lishi mumkin.")
        sum_total += total or 0
        rows.append({"name": name, "boxes": boxes, "qty": qty, "price": price, "total": total, "use": use})
        lines.append(f"{name} {_fmt(use)}")
    if not rows:
        raise WaybillError("Rasmdan mahsulot qatorlari topilmadi. Yuk xati aniq va to'liq suratga olinganini tekshiring.")
    grand = _num(parsed.get("grand_total"))
    if grand and sum_total and abs(grand - sum_total) > 1:
        warnings.append(f"Qatorlar yig'indisi ({_fmt(sum_total)}) yuk xatdagi jami ({_fmt(grand)}) bilan mos emas — qator yoki raqam o'qilmagan bo'lishi mumkin.")
    return {"branch": " ".join(str(parsed.get("to") or "").split()), "date": _iso_date(parsed.get("date")),
            "text": "\n".join(lines), "rows": rows, "grand_total": grand, "warnings": warnings}


async def _ask(image_b64: str, media_type: str) -> dict:
    if not config.ANTHROPIC_API_KEY:
        raise WaybillError("ANTHROPIC_API_KEY sozlanmagan, rasmni o'qib bo'lmaydi.")
    body = {"model": config.ANTHROPIC_MODEL, "max_tokens": 3000, "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_b64}},
                {"type": "text", "text": "Ushbu yuk xatini o'qi va JSON qaytar."}]}]}
    headers = {"x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    try:
        async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
            async with session.post(config.ANTHROPIC_API_URL, headers=headers, json=body) as resp:
                status, raw = resp.status, await resp.text()
    except (asyncio.TimeoutError, aiohttp.ClientError) as e:  # noqa: UP041 (Python < 3.11 uchun)
        logger.error("Yuk xat: Claude API aloqa xatosi: %s", e)
        raise WaybillError("Rasmni o'qish xizmati bilan aloqa o'rnatib bo'lmadi.") from e
    if status >= 400:
        logger.error("Yuk xat: Claude API xato %s: %s", status, raw[:300])
        raise WaybillError("Rasmni o'qishda xatolik yuz berdi (API).")
    try:
        data = json.loads(raw)
        return _extract_json("".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"))
    except (ValueError, AttributeError) as e:
        raise WaybillError("Rasmdagi jadvalni tushunib bo'lmadi. Aniqroq suratga olib qayta urinib ko'ring.") from e


async def read(image_b64: str, media_type: str = "image/jpeg") -> dict:
    return build(await _ask(image_b64, media_type))
