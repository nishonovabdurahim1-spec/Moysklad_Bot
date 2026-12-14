"""stock_alert.py — kam qolgan va tugagan tovarlar haqida kunlik eslatma (va /kamqoldi buyrug'i).

Har kuni STOCK_ALERT_AT (standart 09:00, Toshkent) da barcha omborlar qoldig'i jamlanadi (Mini App «Qoldiq» jadvali bilan
bir xil hisob) va adminlarga ro'yxat yuboriladi:
  - 📉 Kam qolgan: 0 < jami ≤ STOCK_LOW_TOTAL
  - ⛔ Tugagan:    jami ≤ 0 (ko'p bo'lsa soni va birinchi bir nechtasi; STOCK_ALERT_OUT=0 bo'lsa bu qism chiqmaydi)
Oldingi eslatmada bo'lmagan (yangi kamaygan) tovarlar 🆕 bilan belgilanadi va ro'yxat boshida turadi.

Hech narsa yaratilmaydi va o'zgartirilmaydi — faqat xabar. O'chirish: STOCK_ALERT_AT= (bo'sh).
"""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timedelta, timezone

import config
from draft_store import get_catalog
from services import stock_table

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))
TOP_LOW = 25
TOP_OUT = 10

_last_seen: set[str] = set()     # oldingi eslatmadagi tovarlar (🆕 belgisi uchun; bot qayta yonsa tozalanadi)


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


async def collect() -> dict:
    """-> {"low": [...], "out": [...], "low_total": N}  (har biri stock_table qatori: id, name, total, ...)"""
    stores = await get_catalog("store")
    table = await stock_table(stores[:8], flt="all", limit=100000)
    rows = table["rows"]
    low = [r for r in rows if 0 < r["total"] <= config.STOCK_LOW_TOTAL]
    out = [r for r in rows if r["total"] <= 0] if config.STOCK_ALERT_OUT else []
    low.sort(key=lambda r: (r["total"], r["name"].lower()))
    return {"low": low, "out": out, "low_total": config.STOCK_LOW_TOTAL}


def _ordered(rows: list[dict], seen: set[str]) -> list[dict]:
    """Yangi (oldingi eslatmada bo'lmagan) tovarlar oldinga."""
    return [r for r in rows if r["id"] not in seen] + [r for r in rows if r["id"] in seen]


def format_report(rep: dict, seen: set[str] | None = None) -> str:
    seen = set() if seen is None else seen
    low, out = rep["low"], rep["out"]
    if not low and not out:
        return f"✅ Barcha tovarlar yetarli (jami {_num(rep['low_total'])} dan ko'p)."
    first_time = not seen
    lines = ["📦 <b>Qoldiq eslatmasi</b>", ""]
    if low:
        lines.append(f"📉 <b>Kam qolgan</b> (jami ≤ {_num(rep['low_total'])}): {len(low)} ta")
        for r in _ordered(low, seen)[:TOP_LOW]:
            new = "🆕 " if not first_time and r["id"] not in seen else ""
            lines.append(f"• {new}{html.escape(r['name'])} — <b>{_num(r['total'])}</b>")
        if len(low) > TOP_LOW:
            lines.append(f"… va yana {len(low) - TOP_LOW} ta")
        lines.append("")
    if out:
        lines.append(f"⛔ <b>Tugagan</b> (jami 0 yoki minus): {len(out)} ta")
        for r in _ordered(out, seen)[:TOP_OUT]:
            new = "🆕 " if not first_time and r["id"] not in seen else ""
            lines.append(f"• {new}{html.escape(r['name'])} — {_num(r['total'])}")
        if len(out) > TOP_OUT:
            lines.append(f"… va yana {len(out) - TOP_OUT} ta")
        lines.append("")
    lines.append("To'liq ro'yxat: ilova → 📦 Qoldiq → «Kam qolgan» / «Tugagan».")
    return "\n".join(lines)


def kb():
    """Ilovani ochish tugmasi (WEBAPP_URL bo'lsa)."""
    if not config.WEBAPP_URL:
        return None
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text="📦 Qoldiqni ochish", web_app=WebAppInfo(url=config.WEBAPP_URL))]])


def next_run(now: datetime | None = None) -> datetime | None:
    """STOCK_ALERT_AT («09:00», Toshkent) bo'yicha keyingi vaqt; bo'sh yoki noto'g'ri bo'lsa None."""
    try:
        hh, mm = (int(x) for x in config.STOCK_ALERT_AT.split(":"))
        now = now or datetime.now(TASHKENT)
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except ValueError:
        return None
    return t if t > now else t + timedelta(days=1)


async def notify(bot) -> None:
    global _last_seen
    rep = await collect()
    text = format_report(rep, _last_seen)
    _last_seen = {r["id"] for r in rep["low"] + rep["out"]}
    for admin in config.ADMIN_IDS:
        try:
            await bot.send_message(admin, text, reply_markup=kb())
        except Exception:
            logger.exception("Adminga (%s) qoldiq eslatmasi yuborib bo'lmadi", admin)


async def daily_loop(bot) -> None:
    if next_run() is None:
        logger.info("Qoldiq eslatmasi o'chiq (STOCK_ALERT_AT bo'sh yoki noto'g'ri).")
        return
    while True:
        await asyncio.sleep(max((next_run() - datetime.now(TASHKENT)).total_seconds(), 1))
        try:
            await notify(bot)
        except Exception:
            logger.exception("Kunlik qoldiq eslatmasi xatosi")
        await asyncio.sleep(120)         # bir daqiqada ikki marta yuborilmasin
