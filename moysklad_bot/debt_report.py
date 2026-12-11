"""debt_report.py — muddati o'tgan qarzdorlar (haftalik eslatma va /qarzlar).

Nakladnoy DEBT_OVERDUE_DAYS (30) kundan oshgan va to'lanmagan bo'lsa «muddati o'tgan». Kontragentlar bo'yicha guruhlanadi,
eng katta qarzdan boshlab ro'yxat qilinadi; har biri uchun «💳 yopish» tugmasi (/qarz oqimini ochadi).
"""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, time as dtime, timedelta, timezone

import config
import debts
import moysklad_api as api

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))
_DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
TOP = 15


def _msk(day, end: bool = False) -> str:
    """Toshkent kuni boshi -> MoySklad (Moskva) vaqti."""
    return (datetime.combine(day, dtime.min) - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")


async def overdue(days: int | None = None) -> dict:
    """-> {"agents": [{"id","href","due","n","oldest":date}], "total": tiyin, "days": N}  (eng katta qarz birinchi)"""
    days = config.DEBT_OVERDUE_DAYS if days is None else days
    t = debts.today()
    flt = f"applicable=true;moment>={_msk(t - timedelta(days=config.DEBT_LOOKBACK_DAYS))};moment<{_msk(t - timedelta(days=days))}"
    rows, off = [], 0
    while True:
        part = (await api._request("GET", "/entity/demand", params={"filter": flt, "order": "moment,asc", "limit": 1000, "offset": off})).get("rows", [])
        rows += part
        if len(part) < 1000:
            break
        off += 1000
    by: dict[str, dict] = {}
    for r in rows:
        due = int(r.get("sum") or 0) - int(r.get("payedSum") or 0)
        href = ((r.get("agent") or {}).get("meta") or {}).get("href")
        if due <= 0 or not href:
            continue
        a = by.setdefault(href, {"id": href.rsplit("/", 1)[-1], "href": href, "due": 0, "n": 0, "oldest": None})
        a["due"] += due
        a["n"] += 1
        day = debts.demand_day(r.get("moment"))
        if day and (a["oldest"] is None or day < a["oldest"]):
            a["oldest"] = day
    agents = sorted(by.values(), key=lambda a: -a["due"])
    sem = asyncio.Semaphore(4)

    async def name(a):
        async with sem:
            try:
                a["name"] = (await api._request("GET", a["href"])).get("name", "?")
            except api.MoySkladError:
                a["name"] = "?"
    await asyncio.gather(*(name(a) for a in agents[:TOP]))
    return {"agents": agents, "total": sum(a["due"] for a in agents), "days": days}


def format_report(rep: dict) -> str:
    ag = rep["agents"]
    if not ag:
        return f"✅ Muddati o'tgan (>{rep['days']} kun) qarzdor yo'q."
    t = debts.today()
    lines = [f"⏰ <b>Muddati o'tgan qarzdorlar</b> (nakladnoy {rep['days']} kundan oshgan)", ""]
    for i, a in enumerate(ag[:TOP], 1):
        age = f" · eng eskisi {(t - a['oldest']).days} kun" if a["oldest"] else ""
        lines.append(f"{i}. <b>{html.escape(a.get('name', '?'))}</b> — {debts.money(a['due'])} · {a['n']} ta{age}")
    if len(ag) > TOP:
        lines.append(f"… va yana {len(ag) - TOP} ta kontragent")
    lines += ["", f"💰 Jami: <b>{debts.money(rep['total'])}</b> so'm · {len(ag)} ta kontragent"]
    return "\n".join(lines)


def next_run(now: datetime | None = None) -> datetime | None:
    """DEBT_REMIND («mon 09:00», Toshkent) bo'yicha keyingi ishga tushish vaqti; noto'g'ri/bo'sh bo'lsa None."""
    try:
        day, hm = config.DEBT_REMIND.split()
        hh, mm = (int(x) for x in hm.split(":"))
        wd = _DAYS[day[:3]]
    except (ValueError, KeyError):
        return None
    now = now or datetime.now(TASHKENT)
    run = now.replace(hour=hh, minute=mm, second=0, microsecond=0) + timedelta(days=(wd - now.weekday()) % 7)
    return run if run > now else run + timedelta(days=7)


async def weekly_loop(bot) -> None:
    if next_run() is None:
        logger.info("Qarz eslatmasi o'chiq (DEBT_REMIND bo'sh yoki noto'g'ri).")
        return
    while True:
        await asyncio.sleep(max((next_run() - datetime.now(TASHKENT)).total_seconds(), 1))
        try:
            await notify(bot)
        except Exception:
            logger.exception("Haftalik qarz eslatmasi xatosi")
        await asyncio.sleep(120)         # bir daqiqada ikki marta yuborilmasin


def kb(rep: dict):
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    b = InlineKeyboardBuilder()
    for a in rep["agents"][:8]:
        b.button(text=f"💳 {a.get('name', '?')[:40]} — yopish", callback_data=f"qd:{a['id']}")
    b.adjust(1)
    return b.as_markup()


async def notify(bot) -> None:
    rep = await overdue()
    text = format_report(rep)
    markup = kb(rep) if rep["agents"] else None
    for admin in config.ADMIN_IDS:
        try:
            await bot.send_message(admin, text, reply_markup=markup)
        except Exception:
            logger.exception("Adminga (%s) eslatma yuborib bo'lmadi", admin)
