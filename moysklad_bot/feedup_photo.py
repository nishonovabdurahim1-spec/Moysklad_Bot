"""feedup_photo.py — Feed Up «Заказ» xati skrinshotini (Gmail, «Feedup supply») o'qish va otgruzkaga tayyorlash.

Oqim:
  1. AI (vision) rasmdan do'kon nomi, qavs ichidagi KOD, zakaz №, sanalar, uп soni, summa va izohni JSON qilib oladi;
  2. kod arifmetikani tekshiradi (son × narx = summa, jami);
  3. do'kon KOD bo'yicha eslab qolingan kontragentga bog'lanadi (bir xil nomli filiallar, masalan Yunusobod, kod bilan
     ajraladi); kod hali tanish bo'lmasa — nom bo'yicha feedup.match, keyin tanlangani shu kodga yoziladi;
  4. izohdagi ta'mlar («Mango-10 Rezavor-10 ...») 4 xil Feed Up mahsulotiga bo'linadi; «Assorti», «Miks», «har hil»
     yoki bo'sh izoh — teng bo'linadi (1 uп = 4 × FEEDUP_PER_PACK).
Bu modul aiogram'ga bog'liq emas; Telegram qismi handlers/feedup_chat.py da. Hech narsani o'zi MoySklad'ga yozmaydi.
"""
from __future__ import annotations

import logging
import re

import ai
import config
import database
import feedup
from order_parser import _extract_json

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Rasm «Feedup supply» yuborgan «Заказ» xatining skrinshoti bo'lishi mumkin (Gmail, rus tilida).
FAQAT JSON qaytar, boshqa matn yozma:
{"is_feedup": true yoki false,
 "shop": "sarlavhadagi do'kon nomi QAVSSIZ, masalan «01 Алгоритм» yoki «34 Максим горький»",
 "code": "sarlavhadagi qavs ichidagi kod AYNAN, masalan «08», «037», «010»; yo'q bo'lsa null",
 "order_no": "«Заказ #» qiymati bo'sh joysiz, masalan «202600-08-9720»",
 "date": "«Дата», DD/MM/YYYY",
 "delivery": "«Ожидаемая дата доставки», DD/MM/YYYY HH:MM",
 "lines": [{"code": "Номер продукта", "name": "Описание", "qty": son, "pack": "Упаковка", "price": son, "sum": son}],
 "total": "«Итог» soni",
 "comment": "«Комментарии и инструкции» matni aynan; bo'sh bo'lsa \\"\\""}
Qoidalar:
- is_feedup faqat «Заказ» sarlavhasi, «Поставщик» va mahsulot jadvali bo'lgan Feed Up xati uchun true. Boshqa rasm — false.
- Kod va zakaz raqamidagi boshlang'ich nollarni TASHLAMA: «037» va «37» har xil kod.
- Sarlavha ikki qatorga bo'lingan bo'lsa (masalan «12 Абай» / «Кунанбаев(04)»), bitta nom qilib qo'sh.
- Sonlarni bo'sh joysiz, faqat raqam bilan yoz (136000)."""

_FLAVOURS = (            # izohdagi so'z -> mahsulot nomidagi bo'lak (config.FEEDUP_PRODUCTS)
    (("mango", "манго"), "манго"),
    (("marakuy", "маракуй", "marakuj", "maracuj"), "маракуй"),
    (("shokolad", "шоколад", "chocolate", "shok"), "шоколад"),
    (("rezavor", "резавор", "yagod", "ягод", "berry", "клубни", "qulupnay"), "ягод"),
)
_EQUAL_WORDS = ("assorti", "ассорти", "miks", "микс", "mix", "har hil", "har xil", "хар хил", "aralash")


class FeedupPhotoError(Exception):
    """Rasmni o'qib bo'lmadi (foydalanuvchiga ko'rsatiladi)."""


def _num(x) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = re.sub(r"[^\d,.]", "", str(x)).replace(",", ".")
    try:
        return float(s) if s else None
    except ValueError:
        return None


def _code(x) -> str | None:
    s = re.sub(r"\D", "", str(x or ""))
    return s or None


def build(parsed: dict) -> dict | None:
    """AI javobi -> tartibli zakaz (+ ogohlantirishlar). Feed Up xati bo'lmasa None."""
    if not parsed.get("is_feedup"):
        return None
    shop = " ".join(str(parsed.get("shop") or "").split())
    code = _code(parsed.get("code"))
    m = re.search(r"\(\s*(\d+)\s*\)\s*$", shop)       # AI kodni nomda qoldirgan bo'lsa
    if m:
        code = code or m.group(1)
        shop = shop[:m.start()].strip()
    warnings, packs, total_sum = [], 0.0, 0.0
    lines = []
    for ln in parsed.get("lines") or []:
        qty, price, s = _num(ln.get("qty")), _num(ln.get("price")), _num(ln.get("sum"))
        if not qty:
            continue
        pcode = _code(ln.get("code")) or ""
        if config.FEEDUP_PRODUCT_CODES and pcode not in config.FEEDUP_PRODUCT_CODES:
            warnings.append(f"Noma'lum mahsulot kodi «{ln.get('code')}» ({ln.get('name') or '?'}) — tekshiring")
        if price and s and abs(qty * price - s) > 1:
            warnings.append(f"{qty:g} × {price:,.0f} ≠ {s:,.0f} — rasmni tekshiring")
        packs += qty
        total_sum += s or (qty * (price or 0))
        lines.append({"code": pcode, "name": ln.get("name") or "", "qty": qty, "pack": ln.get("pack") or "",
                      "price": price, "sum": s})
    total = _num(parsed.get("total"))
    if total and total_sum and abs(total - total_sum) > 1:
        warnings.append(f"«Итог» {total:,.0f}, qatorlar yig'indisi {total_sum:,.0f} — rasmni tekshiring")
    if not shop:
        warnings.append("Do'kon nomi o'qilmadi")
    if not packs:
        warnings.append("Miqdor (Кол-во) o'qilmadi")
    return {"shop": shop, "code": code, "order_no": " ".join(str(parsed.get("order_no") or "").split()),
            "date": parsed.get("date") or "", "delivery": parsed.get("delivery") or "",
            "packs": packs, "lines": lines, "total": total or total_sum,
            "comment": " ".join(str(parsed.get("comment") or "").split()), "warnings": warnings}


async def read(image_b64: str, media_type: str = "image/jpeg") -> dict | None:
    """Rasmni AI bilan o'qiydi. Feed Up xati bo'lmasa None qaytaradi."""
    text = await ai.ask(SYSTEM_PROMPT, [
        {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_b64}},
        {"type": "text", "text": "Rasmdagi xatni o'qi."}], max_tokens=1500)
    try:
        return build(_extract_json(text))
    except (ValueError, TypeError) as e:
        logger.warning("Feed Up rasm javobini o'qib bo'lmadi: %s | %s", e, text[:300])
        raise FeedupPhotoError("Rasm javobini o'qib bo'lmadi, qayta yuboring.") from e


def flavour_split(comment: str, packs: float, product_names: list[str]) -> tuple[list[float], str]:
    """Har bir Feed Up mahsuloti uchun dona soni (product_names tartibida) va izoh qanday tushunilgani.
    Izohda ta'mlar soni bilan yozilgan va jami zakazga teng bo'lsa — shunday; aks holda teng bo'linadi."""
    per = config.FEEDUP_PER_PACK
    n = len(product_names)
    equal = [packs * per] * n
    want_total = packs * per * n
    text = (comment or "").lower().replace("ё", "е")
    if not text.strip():
        return equal, "teng"
    found: dict[int, float] = {}
    for m in re.finditer(r"([a-zа-яʻ'‘`\- ]+?)\s*[-:=–—x×*]?\s*(\d+(?:[.,]\d+)?)", text):
        word = m.group(1).strip(" -")
        for keys, part in _FLAVOURS:
            if any(k in word for k in keys):
                idx = next((i for i, p in enumerate(product_names) if part in p.lower().replace("ё", "е")), None)
                if idx is not None:
                    found[idx] = found.get(idx, 0) + float(m.group(2).replace(",", "."))
                break
    if not found:
        if any(w in text for w in _EQUAL_WORDS):
            return equal, "teng («" + comment.strip() + "»)"
        return equal, "teng — izoh tushunilmadi: «" + comment.strip() + "»"
    qty = [found.get(i, 0.0) for i in range(n)]
    if abs(sum(qty) - want_total) > 0.001:
        return equal, f"teng — izohdagi ta'mlar jami {sum(qty):g} dona, zakaz {want_total:g} dona: «{comment.strip()}»"
    return qty, "izoh bo'yicha"


def code_key(code: str | None) -> str | None:
    return f"feedup:{code}" if code else None


def name_key(shop: str | None) -> str | None:
    """Kodsiz yozilgan filial uchun kalit: boshidagi tartib raqami («37 Альфраганус» → «альфраганус») olib tashlanadi."""
    toks = feedup.key(shop or "").split()
    while toks and toks[0].isdigit():
        toks = toks[1:]
    return "feedup:n:" + " ".join(toks) if toks else None


def remembered_agent(code: str | None, shop: str | None = None) -> dict | None:
    """Shu kod (yoki kod yo'q bo'lsa — nom) uchun saqlangan kontragent {agent_id, agent_name} yoki None."""
    for k in (code_key(code), name_key(shop)):
        row = database.chain_store_get(k) if k else None
        if row and row.get("agent_id"):
            return row
    return None


def remember_agent(code: str | None, agent_id: str, agent_name: str, shop: str | None = None) -> None:
    k = code_key(code) or name_key(shop)
    if k:
        database.chain_store_set(k, agent_id, agent_name)


def saved_names() -> list[dict]:
    """/filiallar ro'yxati: [{"key": "44" yoki "альфраганус", "by": "kod"|"nom", "agent_name": ...}]."""
    out = []
    for r in database.chain_store_prefixed("feedup:"):
        k = r["store_key"][len("feedup:"):]
        if not r.get("agent_id"):
            continue
        out.append({"key": k[2:] if k.startswith("n:") else k, "by": "nom" if k.startswith("n:") else "kod",
                    "agent_name": r.get("agent_name") or "", "store_key": r["store_key"]})
    return out


_SET_LINE = re.compile(r"^\s*(?P<left>.+?)\s*(?:=|→|->|—|:)\s*(?P<right>.+?)\s*$")


def parse_set_lines(text: str) -> list[dict]:
    """«44 = Feed Up - Алфраганус» yoki «Альфраганус(44) = Алфраганус» qatorlari.
    Chap tomon: kod (faqat raqam) yoki filial nomi (qavsdagi kod bo'lsa — kod olinadi). O'ng tomon: to'liq nom."""
    out = []
    for raw in (text or "").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        m = _SET_LINE.match(raw)
        if not m:
            out.append({"raw": raw, "error": "«kod = to'liq nom» ko'rinishida yozing"})
            continue
        left, right = m.group("left").strip(), m.group("right").strip()
        mc = re.search(r"\(\s*(\d+)\s*\)\s*$", left)
        if re.fullmatch(r"\d+", left):
            code, shop = left, None
        elif mc:
            code, shop = mc.group(1), left[:mc.start()].strip()
        else:
            code, shop = None, left
        if not (code or name_key(shop)):
            out.append({"raw": raw, "error": "chap tomonda kod yoki nom yo'q"})
            continue
        out.append({"raw": raw, "code": code, "shop": shop, "full": right, "error": None})
    return out


async def find_full_name(full: str) -> tuple[dict | None, list[dict]]:
    """To'liq nom bo'yicha Feed Up kontragenti: aniq mos (katta-kichik harf, bo'sh joysiz) yoki yagona aniq nomzod."""
    agents = await feedup.feed_agents()
    norm = lambda x: re.sub(r"[\s\-–—.]+", "", (x or "").lower().replace("ё", "е"))  # noqa: E731
    exact = [a for a in agents if norm(a["name"]) == norm(full)]
    if len(exact) == 1:
        return exact[0], []
    cands = feedup.match(full, agents)
    if cands and cands[0]["score"] >= 0.9 and (len(cands) == 1 or cands[0]["score"] - cands[1]["score"] >= 0.1):
        return cands[0], cands
    return None, cands


async def resolve(order: dict) -> dict:
    """Zakazga kontragent topadi: avval kod bo'yicha eslab qolingani, keyin nom bo'yicha.
    Natija: {"pick": {"id","name","price_type"} | None, "candidates": [...], "by": "kod"|"nom"|None}."""
    agents = await feedup.feed_agents()
    saved = remembered_agent(order.get("code"), order.get("shop"))
    if saved:
        hit = next((a for a in agents if a["id"] == saved["agent_id"]), None)
        if hit:
            return {"pick": hit, "candidates": [hit], "by": "kod"}
    cands = feedup.match(order.get("shop") or "", agents)
    pick = None
    if cands and cands[0]["score"] >= 0.6 and (cands[0]["score"] >= 0.999 or len(cands) == 1
                                                or cands[0]["score"] - cands[1]["score"] >= 0.1):
        pick = cands[0]
    if pick and config.FEEDUP_ASK_SAME_NAME:
        # bir xil asosiy nomli filiallar (masalan «Юнус-Обод Зенит» / «Юнусобод круг») — kod tanish bo'lmaguncha so'raladi
        base = feedup.key(order.get("shop") or "").split()
        base = [t for t in base if not t.isdigit()]
        twins = [c for c in cands if c["id"] != pick["id"] and base and feedup._tok_score(base[0], feedup.key(c["name"]).split()) >= 0.8]
        if twins:
            pick = None
    return {"pick": pick, "candidates": cands, "by": "nom" if pick else None}
