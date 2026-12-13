"""stock_sync.py — qoldiq (ostatka) ro'yxatini MoySklad bilan tenglashtirish. aiogram'siz (testlanadi).

Oqim:
  1. parse_stock_list(matn)  — «Клубника-34 дона» kabi qatorlar + sarlavhalar (СИРОБЛАР ...) o'qiladi;
  2. match_items(...)        — har qator MoySklad mahsulotiga moslanadi (lug'at -> qidiruv; aniq / aniq emas / topilmadi);
  3. build_plan(...)         — ombordagi hozirgi qoldiq bilan solishtiriladi: ortig'i -> оприходование (enter), kami -> списание (loss);
  4. apply_plan(...)         — tasdiqlangach hujjatlar yaratiladi.
Hech narsa avtomatik o'zgarmaydi: handlers/ostatka.py avval rejani ko'rsatadi va faqat tugma bosilgach apply_plan chaqiradi.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field

import comment_alias
import comment_items
import database
import moysklad_api as api

logger = logging.getLogger(__name__)

UNIT = r"дона|дон|дана|dona|ta|шт|штук|почка|пачка|кг|kg|гр|л|литр|уп|упаковка|коробка|блок"
_QTY = re.compile(rf"(?P<qty>\d+(?:[.,]\d+)?)\s*(?P<unit>{UNIT})?\.?\s*$", re.I)
KEYWORD = re.compile(r"остат|ostat|qoldiq|колдик|qoldik", re.I)


@dataclass
class Row:
    raw: str
    name: str = ""
    section: str = ""
    qty: float | None = None
    unit: str = ""
    problem: str = ""                       # "" | "noqty" | "unparsed"
    status: str = ""                        # ok | maybe | none | bad
    product_id: str = ""
    product_name: str = ""
    uom: str = ""
    score: float = 0.0
    candidates: list[dict] = field(default_factory=list)
    current: float | None = None            # ombordagi hozirgi qoldiq
    via_alias: bool = False

    @property
    def diff(self) -> float | None:
        return None if self.qty is None or self.current is None else round(self.qty - self.current, 6)


_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2,4}))?(?!\d)")
_YESTERDAY = re.compile(r"кеча|kecha|вчера", re.I)


def parse_day(text: str, today=None):
    """Ro'yxat sarlavhasidan (dastlabki 2 qator) sana: «12.12», «12.12.2026» yoki «кеча/kecha». Topilmasa None.
    Kelajak sana yoki noto'g'ri sana — None (xato sana bilan hujjat yaratib qo'ymaslik uchun)."""
    from datetime import date, timedelta
    today = today or date.today()
    head = " ".join([l.strip() for l in (text or "").splitlines() if l.strip()][:2])
    if _YESTERDAY.search(head):
        return today - timedelta(days=1)
    m = _DATE_RE.search(head)
    if not m:
        return None
    d, mo = int(m.group(1)), int(m.group(2))
    y = m.group(3)
    y = today.year if not y else (int(y) + 2000 if len(y) == 2 else int(y))
    try:
        day = date(y, mo, d)
    except ValueError:
        return None
    if day > today:                         # «31.12» yanvarda yozilgan bo'lsa — o'tgan yil
        try:
            day = date(y - 1, mo, d) if not m.group(3) else None
        except ValueError:
            day = None
    return day


def day_moment(day) -> str | None:
    """Hujjat sanasi (kun oxiri 23:59 Toshkent) -> MoySklad vaqti. day None yoki bugun bo'lsa — None (hozirgi vaqt)."""
    from datetime import datetime, timedelta, timezone
    if day is None:
        return None
    if day >= datetime.now(timezone(timedelta(hours=5))).date():
        return None
    return api.tashkent_to_moysklad(f"{day.isoformat()}T23:59")


def _is_header(line: str) -> bool:
    letters = [c for c in line if c.isalpha()]
    return bool(letters) and not re.search(r"\d", line) and line.upper() == line


def section_prefix(header: str) -> str:
    """Sarlavhadan qidiruv old so'zi: «СИРОБЛАР» -> «Сироп», «ВИЛЛИ ВОНКА СИРОБЛАР» -> «Вилли Вонка Сироп»."""
    h = (header or "").lower().replace("ё", "е")
    parts = []
    if "вилли" in h or "вонка" in h:
        parts.append("Вилли Вонка")
    if "сироб" in h or "сироп" in h:
        parts.append("Сироп")
    return " ".join(parts)


def parse_stock_list(text: str) -> list[Row]:
    """Matnni qatorlarga ajratadi. Sarlavha (BARCHA HARF KATTA, raqamsiz) keyingi qatorlar uchun bo'lim bo'ladi."""
    rows: list[Row] = []
    section = ""
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if _is_header(line):
            if not KEYWORD.search(line):
                section = line.strip(" .:")
            continue
        body = line.rstrip(". ")
        m = _QTY.search(body)
        if not m:
            row = Row(raw=line, name=line.strip(" -–—:."), section=section, problem="noqty" if not re.search(r"\d", line) else "unparsed")
            rows.append(row)
            continue
        name = body[:m.start()].strip(" -–—:.")
        if not name or not re.search(r"[^\W\d_]", name):
            rows.append(Row(raw=line, name=line, section=section, problem="unparsed"))
            continue
        qty = float(m.group("qty").replace(",", "."))
        rows.append(Row(raw=line, name=name, section=section, qty=qty, unit=(m.group("unit") or "").lower()))
    return rows


def looks_like_stock_list(text: str) -> bool:
    """Avto-aniqlash: sarlavhada «ОСТАТОК/ostatka/qoldiq» bor va kamida 3 ta «nom - son» qatori."""
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    if len(lines) < 4 or not KEYWORD.search(" ".join(lines[:2])):
        return False
    return sum(1 for r in parse_stock_list(text) if r.qty is not None) >= 3


# ----------------------------------------------------------------------
# Moslashtirish
# ----------------------------------------------------------------------
async def _match_one(row: Row, dictionary: list[dict]) -> None:
    entry = comment_alias.lookup(row.name, dictionary)
    if entry:                                                     # admin o'rgatgan lug'at — eng ishonchli
        try:
            found, missing = await comment_alias.products_of(entry)
        except Exception:
            found, missing = [], ["?"]
        if found and not missing and len(found) == 1:
            f = found[0]
            row.status, row.product_id, row.product_name, row.uom, row.score, row.via_alias = "ok", f["id"], f["name"], f.get("uom", ""), 1.0, True
            return
    prefix = section_prefix(row.section)
    query = row.name if not prefix or prefix.lower() in row.name.lower() else f"{prefix} {row.name}"
    res = await comment_items.match_line({"name": query, "qty": row.qty, "unit": row.unit})
    top = res.get("matches") or []
    row.status = res.get("status") or "none"
    row.candidates = top
    if top:
        row.product_id, row.product_name, row.uom, row.score = top[0]["id"], top[0]["name"], top[0].get("uom", ""), top[0]["score"]


async def match_items(rows: list[Row], concurrency: int = 3) -> None:
    dictionary = database.comment_aliases_all()
    sem = asyncio.Semaphore(concurrency)

    async def one(r: Row):
        async with sem:
            try:
                await _match_one(r, dictionary)
            except api.MoySkladError as e:
                r.status, r.problem = "none", f"api: {e}"

    await asyncio.gather(*(one(r) for r in rows if r.qty is not None))


async def store_stock(store_id: str) -> dict[str, float]:
    """Ombordagi barcha mahsulotlar qoldig'i {product_id: stock} (nol va minus ham)."""
    out: dict[str, float] = {}
    offset = 0
    while True:
        data = await api._request("GET", "/report/stock/all", params={
            "filter": f"store={api.MOYSKLAD_BASE_URL}/entity/store/{store_id}", "stockMode": "all", "limit": 1000, "offset": offset})
        rows = data.get("rows", [])
        for r in rows:
            try:
                out[api.entity_id(r)] = float(r.get("stock") or 0)
            except (KeyError, TypeError, ValueError):
                continue
        if len(rows) < 1000 or offset >= 9000:
            return out
        offset += 1000


# ----------------------------------------------------------------------
# Reja
# ----------------------------------------------------------------------
@dataclass
class Plan:
    enter: list[Row] = field(default_factory=list)       # ombordagi qoldiq kam -> оприходование
    loss: list[Row] = field(default_factory=list)        # ombordagi qoldiq ko'p -> списание
    same: list[Row] = field(default_factory=list)
    maybe: list[Row] = field(default_factory=list)       # aniq emas (include_maybe=False bo'lsa rejaga kirmaydi)
    none: list[Row] = field(default_factory=list)
    skipped: list[Row] = field(default_factory=list)     # miqdorsiz / tushunilmagan
    duplicates: list[Row] = field(default_factory=list)  # bitta mahsulotga ikki qator tushdi — ikkinchisi olinmaydi


def build_plan(rows: list[Row], stock: dict[str, float], include_maybe: bool = False) -> Plan:
    plan = Plan()
    used: dict[str, Row] = {}
    for r in rows:
        if r.qty is None or r.problem.startswith("api"):
            (plan.skipped if r.qty is None else plan.none).append(r)
            continue
        if r.status == "none" or not r.product_id:
            plan.none.append(r)
            continue
        if r.status in ("maybe", "bad") and not include_maybe:
            plan.maybe.append(r)
            continue
        if r.product_id in used:
            plan.duplicates.append(r)
            continue
        used[r.product_id] = r
        r.current = float(stock.get(r.product_id, 0.0))
        d = r.diff
        if d is None or abs(d) < 1e-9:
            plan.same.append(r)
        elif d > 0:
            plan.enter.append(r)
        else:
            plan.loss.append(r)
    return plan


def _n(x: float) -> str:
    return f"{int(x)}" if float(x).is_integer() else f"{x:.3f}".rstrip("0").rstrip(".")


def fmt_change(r: Row) -> str:
    d = r.diff or 0
    mark = "✅" if r.status == "ok" else "❓"
    nm = r.product_name if r.product_name.lower() == r.name.lower() else f"{r.name} → {r.product_name}"
    return f"{mark} {nm}: {_n(r.current or 0)} → <b>{_n(r.qty or 0)}</b> ({'+' if d > 0 else ''}{_n(d)}{(' ' + r.uom) if r.uom else ''})"


# ----------------------------------------------------------------------
# Hujjatlarni yaratish
# ----------------------------------------------------------------------
async def _buy_price(product_id: str) -> float:
    """Kirim narxi (so'm): mahsulotning buyPrice'i, yo'q bo'lsa 0."""
    try:
        p = await api._request("GET", f"/entity/product/{product_id}")
        return float(((p.get("buyPrice") or {}).get("value")) or 0) / 100
    except api.MoySkladError:
        return 0.0


async def apply_plan(plan: Plan, organization_id: str, store_id: str, comment: str, moment: str | None = None) -> dict:
    """Spisanie, so'ng оприходование yaratadi. Qaytaradi: {"loss": doc|None, "enter": doc|None, "errors": [str]}.
    Birinchisi yaratilib ikkinchisi xato bersa — qaysi biri yaratilgani natijada ko'rinadi (qayta yaratilmaydi)."""
    res: dict = {"loss": None, "enter": None, "errors": []}
    if plan.loss:
        items = [{"product_id": r.product_id, "quantity": -r.diff} for r in plan.loss]
        try:
            res["loss"] = await api.create_document("loss", organization_id, store_id, items, description=comment, moment=moment)
        except api.MoySkladError as e:
            res["errors"].append(f"Списание yaratilmadi: {e}")
    if plan.enter:
        items = []
        for r in plan.enter:
            items.append({"product_id": r.product_id, "quantity": r.diff, "price": await _buy_price(r.product_id)})
        try:
            res["enter"] = await api.create_document("enter", organization_id, store_id, items, description=comment, moment=moment)
        except api.MoySkladError as e:
            res["errors"].append(f"Оприходование yaratilmadi: {e}")
    return res
