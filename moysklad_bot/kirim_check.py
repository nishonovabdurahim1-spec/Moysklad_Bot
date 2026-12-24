"""
kirim_check.py — Snabjeniya nazorati (handlers/kirim.py ishlatadi):

1. Dublikat: bitta nakladnoy ikki marta tashlansa ogohlantiradi —
   a) aynan shu rasm avval kelgan bo'lsa (rasm izi, vil_meta «kirim_img:<sha>»),
   b) shu postavshikdan shu raqamli nakladnoy (yoki raqamsiz: shu sana va shu summa) 90 kun ichida bo'lsa.
   Avvalgisi tasdiqlangan bo'lsa Оприходование raqami ham aytiladi, ikki marta kirim qilinmasin.
2. Narx: tasdiqlangan nakladnoylardagi har bir tovar narxi eslab qolinadi (vil_meta «kirim_price:<tovar>»);
   yangi nakladnoyda narx KIRIM_PRICE_ALERT_PCT (standart 5%) dan ko'p o'zgarsa kartochkada ko'rsatiladi.
"""
import hashlib
import json
import logging
import time
from datetime import datetime, timedelta, timezone

import config
import database

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))
IMG_PREFIX = "kirim_img:"
PRICE_PREFIX = "kirim_price:"
_DUP_DAYS = 90


def _when(ts: float | int | None) -> str:
    if not ts:
        return "?"
    return datetime.fromtimestamp(ts, TASHKENT).strftime("%d.%m %H:%M")


def image_hash(image_b64: str) -> str:
    return hashlib.sha256((image_b64 or "").encode()).hexdigest()[:32]


def _norm(s: str | None) -> str:
    return " ".join(str(s or "").lower().replace("ё", "е").split())


def _status_text(row: dict) -> str:
    st = row.get("status") or ""
    if st == "tasdiqlandi":
        return f"tasdiqlangan — Оприходование № {row.get('enter_name') or '?'}"
    if st == "bekor":
        return "bekor qilingan"
    return "hali tasdiqlanmagan"


def duplicates(inv: dict, image_b64: str, sid: str) -> list[str]:
    """Shu nakladnoy avval kelganmi — ogohlantirish matnlari (bo'sh = yo'q)."""
    out: list[str] = []
    seen_sids: set[str] = set()
    v = database.vil_meta_get(IMG_PREFIX + image_hash(image_b64))
    if v:
        try:
            prev = json.loads(v)
        except ValueError:
            prev = {}
        row = database.kirim_log_get(prev.get("sid", "")) or {}
        if prev.get("sid") and prev["sid"] != sid:
            seen_sids.add(prev["sid"])
            out.append(f"Aynan shu rasm {_when(prev.get('t'))} da ham tashlangan ({_status_text(row)}).")
    sup, num = _norm(inv.get("supplier")), _norm(inv.get("number"))
    if not sup:
        return out
    since = time.time() - _DUP_DAYS * 86400
    try:
        with database._conn() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM kirim_log WHERE created_at >= ? AND sid != ? ORDER BY created_at DESC", (since, sid))]
    except Exception:
        logger.exception("Snabjeniya jurnalini o'qib bo'lmadi")
        return out
    for r in rows:
        if r["sid"] in seen_sids or _norm(r.get("supplier")) != sup:
            continue
        same = (num and _norm(r.get("number")) == num) or (
            not num and inv.get("date") and r.get("inv_date") == inv.get("date")
            and abs(float(r.get("total") or 0) - float(inv.get("sum") or 0)) < 1)
        if same:
            what = f"№ {inv.get('number')}" if num else f"{inv.get('date')} sanali, shu summadagi"
            out.append(f"{inv.get('supplier')} dan {what} nakladnoy {_when(r.get('created_at'))} da ham kelgan "
                       f"({_status_text(r)}). Ikki marta kirim qilinmasin.")
            break
    return out


def remember_image(image_b64: str, sid: str) -> None:
    key = IMG_PREFIX + image_hash(image_b64)
    if not database.vil_meta_get(key):
        database.vil_meta_set(key, json.dumps({"sid": sid, "t": int(time.time())}))


def price_changes(items: list[dict], supplier: str = "") -> list[str]:
    """items = kirim.positions(...) (MoySklad birligidagi narx). Oldingi tasdiqlangan narxdan farq qilganlar."""
    pct = float(config.KIRIM_PRICE_ALERT_PCT)
    out = []
    for it in items:
        v = database.vil_meta_get(PRICE_PREFIX + it["product_id"])
        if not v or not it.get("price"):
            continue
        try:
            prev = json.loads(v)
            old = float(prev.get("price") or 0)
        except (ValueError, TypeError):
            continue
        if old <= 0:
            continue
        diff = (float(it["price"]) - old) / old * 100
        if abs(diff) >= pct:
            arrow = "📈" if diff > 0 else "📉"
            src = f", {prev['supplier']}" if prev.get("supplier") and _norm(prev["supplier"]) != _norm(supplier) else ""
            out.append(f"{arrow} {it['name']}: {_fmt(old)} → {_fmt(it['price'])} ({diff:+.0f}%, oldingisi "
                       f"{_when(prev.get('t'))}{src})")
    return out


def remember_prices(items: list[dict], supplier: str = "") -> None:
    """Tasdiqlangan Оприходование narxlarini eslab qoladi (keyingi nakladnoy shu bilan solishtiriladi)."""
    now = int(time.time())
    for it in items:
        if it.get("price"):
            database.vil_meta_set(PRICE_PREFIX + it["product_id"], json.dumps(
                {"price": float(it["price"]), "supplier": supplier, "t": now}, ensure_ascii=False))


def _fmt(x) -> str:
    x = float(x or 0)
    return f"{x:,.0f}".replace(",", " ") if x == int(x) or x >= 100 else f"{x:,.2f}".replace(",", " ")
