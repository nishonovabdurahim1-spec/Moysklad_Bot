"""
waybill.py — «ЙУК ХАТИ» (viloyatga yuk xati) rasmini o'qish: filial, sana va «nom + son» qatorlari.

Claude (vision) jadvalni o'qiydi, keyin kod arifmetikani tekshiradi (son × narx = jami, qatorlar yig'indisi = umumiy jami).
Natija Mini App'dagi Viloyat ekranini to'ldiradi; hech narsa MoySklad'ga o'zi yozilmaydi.

Son qoidasi: «СОНИ» (quti) ustuni to'lgan va raqam bo'lsa — shuni olamiz (ШАРИК 33 → bot 3 ga ko'paytiradi),
aks holda «КГ/ШТ» ustunidagi sonni.
"""
import logging
import re

import ai
from order_parser import _extract_json

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Sen o'zbek tilidagi (kirill) «ЙУК ХАТИ» jadvalini rasmdan o'qiysan.
Jadval ustunlari: №, МАХСУЛОТ НОМИ, СОНИ, КГ/ШТ, НАРХИ, УМУМИЙ НАРХИ. Tepada: САНА (sana), КИМДАН (kimdan), КИМГА (kimga = filial).
FAQAT JSON qaytar, boshqa matn yozma:
{"date": "DD.MM.YYYY" yoki null, "from": "...", "to": "...",
 "rows": [{"name": "...", "boxes": son yoki null, "qty": son yoki null, "price": son yoki null, "total": son yoki null}],
 "grand_total": son yoki null}
Qoidalar:
- Faqat to'ldirilgan qatorlarni yoz (bo'sh qatorlar, jami «-» bo'lganlar kerak emas).
- name: rasmda qanday yozilgan bo'lsa, shunday (qisqartmalarni ochma, tarjima qilma).
- boxes: «СОНИ» ustuni. Bo'sh bo'lsa — null. Unda raqam emas, SO'Z yozilgan bo'lsa (masalan «ЗХИЛ», «ФИС», «КОКОС»,
  «БАНАН», «АССОРТИ», «ТОРТ») — bu tovar turi/ta'mi: boxes ga shu so'zni MATN qilib yoz (tashlab yuborma).
- qty: «КГ/ШТ» ustuni. price: «НАРХИ». total: «УМУМИЙ НАРХИ». Sonlarni bo'sh joysiz, kasr nuqta bilan yoz (65000, 7.965).
- grand_total: pastdagi «УМУМИЙ НАРХИ» jami summasi.
- Qo'l bilan yozilgan yoki xira raqamda ham eng ehtimolini yoz."""


def _prompt() -> str:
    """Lug'atdagi nomlar ham beriladi: AI xira/qo'lyozma nomni shu yozilishlarga yaqinlashtirib o'qiydi
    (masalan «КОШИК КИЧ» ni «КОНЧИК КИЧ» deb o'qimaydi)."""
    try:
        import database
        names = sorted({" ".join((a["alias"] or "").split()) for a in database.vil_items_all() if a.get("alias")})
    except Exception:
        names = []
    if not names:
        return SYSTEM_PROMPT
    return (SYSTEM_PROMPT + "\n- МАХСУЛОТ НОМИ odatda quyidagi ro'yxatdagi nomlardan biri. Rasmdagi yozuv ulardan biriga o'xshasa "
            "(bir-ikki harf farq), ro'yxatdagi yozilishini ishlat. Ro'yxatda o'xshashi bo'lmasa — rasmdagidek yoz. "
            "«СОНИ» ustunidagi so'zni (ta'm/tur) name ga qo'shma, boxes ga yoz.\nNomlar ro'yxati: " + "; ".join(names))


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
        kind = " ".join(str(r.get("boxes") or "").split())
        if boxes is None and kind and not re.search(r"\d", kind):
            # «СОНИ» ustunida so'z (ta'm/tur): «БОН БОН» + «КОКОС» = «БОН БОН КОКОС». Aks holda hamma Бон-бон bitta tovarga tushib qolardi
            if kind.upper() not in name.upper():
                name = f"{name} {kind}"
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
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_b64}},
              {"type": "text", "text": "Ushbu yuk xatini o'qi va JSON qaytar."}]
    try:
        text = await ai.ask(_prompt(), blocks, max_tokens=3000)
    except ai.AIError as e:
        raise WaybillError(str(e)) from e
    try:
        return _extract_json(text)
    except ValueError as e:
        logger.error("Yuk xat javobini o'qib bo'lmadi: %s | %s", e, text[:300])
        raise WaybillError("Rasmdagi jadvalni tushunib bo'lmadi. Aniqroq suratga olib qayta urinib ko'ring.") from e


async def read(image_b64: str, media_type: str = "image/jpeg") -> dict:
    return build(await _ask(image_b64, media_type))
