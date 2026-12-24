"""
daily_summary.py — kechki xulosa: guruh zakazlari va Snabjeniya nakladnoylari bo'yicha kun yakuni.

Har kuni GROUP_SUMMARY_AT da (standart 21:00, Toshkent) adminlarga bot orqali:
  - guruhlardan nechta xabar AI'da tekshirildi, nechtasi zakaz bo'lib chiqdi, nechta zakaz yaratildi,
  - qaysi mahsulot nomlari topilmadi (o'rgatish uchun), nechta ovozli xabar o'qildi,
  - Snabjeniya: bugun nechta nakladnoy keldi, tasdiqlandi, bekor qilindi va nechtasi hali kutyapti,
  - profil ulanmagan bo'lsa — shu haqda ogohlantirish.
/xulosa — xuddi shu xulosa hozir.
Hisoblagichlar bazada (vil_meta «grp_stat:YYYY-MM-DD»), bot qayta ishga tushsa ham yo'qolmaydi.
"""
import asyncio
import html
import json
import logging
from datetime import datetime, timedelta, timezone

import config
import database

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))
_NAMES_MAX = 15


def today(now: datetime | None = None) -> str:
    return (now or datetime.now(TASHKENT)).strftime("%Y-%m-%d")


def _key(day: str) -> str:
    return f"grp_stat:{day}"


def _load(day: str) -> dict:
    try:
        return json.loads(database.vil_meta_get(_key(day)) or "{}")
    except ValueError:
        return {}


def bump(kind: str, n: int = 1) -> None:
    """Hisoblagichni oshiradi. «unresolved_names:a|b» — topilmagan nomlar ro'yxatiga qo'shadi."""
    day = today()
    d = _load(day)
    if kind.startswith("unresolved_names:"):
        names = d.setdefault("names", [])
        for nm in kind.split(":", 1)[1].split("|"):
            nm = nm.strip()
            if nm and nm not in names and len(names) < _NAMES_MAX:
                names.append(nm)
    else:
        d[kind] = d.get(kind, 0) + n
    database.vil_meta_set(_key(day), json.dumps(d, ensure_ascii=False))


def _kirim(day: str) -> dict:
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=TASHKENT).timestamp()
    end = start + 86400
    out = {"new": 0, "ok": 0, "cancel": 0, "pending": 0, "pending_names": []}
    try:
        with database._conn() as conn:
            for r in conn.execute("SELECT status, created_at, updated_at, supplier FROM kirim_log WHERE created_at >= ?",
                                  (start - 7 * 86400,)):
                st, cr, up, sup = r[0], r[1] or 0, r[2] or 0, r[3] or ""
                if start <= cr < end:
                    out["new"] += 1
                if start <= up < end and st == "tasdiqlandi":
                    out["ok"] += 1
                if start <= up < end and st == "bekor":
                    out["cancel"] += 1
                if st == "kutilmoqda":
                    out["pending"] += 1
                    if sup and len(out["pending_names"]) < 5:
                        out["pending_names"].append(sup)
    except Exception:
        logger.exception("Snabjeniya jurnalini o'qib bo'lmadi")
    return out


def collect(day: str | None = None) -> dict:
    day = day or today()
    return {"day": day, "group": _load(day), "kirim": _kirim(day)}


def format_report(rep: dict) -> str:
    import group_orders
    import kirim as kirim_mod
    import user_reader
    g, k = rep["group"], rep["kirim"]
    lines = [f"🌙 <b>Kun yakuni — {rep['day']}</b>", ""]
    if group_orders.watched_chats():
        lines.append("🛒 <b>Guruh zakazlari</b>")
        if not g.get("checked") and not g.get("orders"):
            lines.append("  Bugun guruhlardan zakaz kelmadi.")
        else:
            lines.append(f"  Tekshirilgan xabarlar: {g.get('checked', 0)}")
            lines.append(f"  Zakaz deb topilgan: {g.get('orders', 0)}")
            lines.append(f"  MoySklad'da yaratilgan: {g.get('created', 0)}")
            if g.get("voice"):
                lines.append(f"  Ovozli xabarlar o'qildi: {g['voice']}")
        if g.get("names"):
            lines.append("  ❓ Topilmagan nomlar: " + ", ".join(html.escape(n) for n in g["names"]))
            lines.append("  Bir marta tanlasangiz bot eslab qoladi (/guruh_lugat).")
        lines.append("")
    if kirim_mod.watched_chats():
        lines.append("📥 <b>Snabjeniya</b>")
        lines.append(f"  Bugun kelgan nakladnoylar: {k['new']}, tasdiqlangan: {k['ok']}, bekor: {k['cancel']}")
        if k["pending"]:
            who = (" (" + ", ".join(html.escape(x) for x in k["pending_names"]) + ")") if k["pending_names"] else ""
            lines.append(f"  ⏳ Tasdiq kutayotgan: {k['pending']}{who} — /kirim_tarix")
        lines.append("")
    bad = [s for s in user_reader.statuses() if s["state"] != "ok"]
    for s in bad:
        lines.append(f"⚠️ {s['n']}-profil ulanmagan ({html.escape(s['state'])}): guruhlar o'qilmayapti. /oqish")
    if len(lines) <= 2:
        return ""
    return "\n".join(lines).rstrip()


def next_run(now: datetime | None = None) -> datetime | None:
    try:
        hh, mm = (int(x) for x in config.GROUP_SUMMARY_AT.split(":"))
        now = now or datetime.now(TASHKENT)
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except ValueError:
        return None
    return t if t > now else t + timedelta(days=1)


async def send(bot, day: str | None = None, only: int | None = None) -> bool:
    text = format_report(collect(day))
    if not text:
        return False
    from handlers.guruh import _alert_ids
    for uid in ([only] if only else _alert_ids()):
        try:
            await bot.send_message(uid, text, disable_web_page_preview=True)
        except Exception as e:
            logger.warning("Kechki xulosani %s ga yuborib bo'lmadi: %s", uid, e)
    return True


async def daily_loop(bot) -> None:
    if next_run() is None:
        logger.info("Kechki xulosa o'chiq (GROUP_SUMMARY_AT bo'sh yoki noto'g'ri).")
        return
    while True:
        await asyncio.sleep(max((next_run() - datetime.now(TASHKENT)).total_seconds(), 1))
        try:
            await send(bot)
        except Exception:
            logger.exception("Kechki xulosa xatosi")
        await asyncio.sleep(120)
        _cleanup()


def _cleanup(keep_days: int = 40) -> None:
    """Eski hisoblagichlarni o'chiradi."""
    cutoff = (datetime.now(TASHKENT) - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    try:
        with database._conn() as conn:
            conn.execute("DELETE FROM vil_meta WHERE k LIKE 'grp_stat:%' AND k < ?", (_key(cutoff),))
    except Exception:
        logger.debug("Eski hisoblagichlarni o'chirib bo'lmadi", exc_info=True)

