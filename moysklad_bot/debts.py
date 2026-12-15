"""debts.py — kontragent qarzdorligi (yopilmagan otgruzkalar) va uni to'lov hujjati bilan yopish.

MoySklad'da otgruzka «to'langan» bo'lishi uchun unga BOG'LANGAN to'lov hujjati kerak: «Приходный ордер» (cashin, naqd) yoki
«Входящий платёж» (paymentin, bank). To'lov hujjatidagi operations[] orqali bitta hujjat bir nechta otgruzkani yopadi.
Telegramga bog'liq emas (faqat MoySklad) — shuning uchun alohida sinash oson.
Pul tiyinda (kopeyka) saqlanadi: 1 so'm = 100.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

import config
import moysklad_api as api

logger = logging.getLogger(__name__)
DOC_TYPES = {"cashin": "Приходный ордер (naqd)", "paymentin": "Входящий платёж (bank)"}
MAX_OPS = 50            # bitta to'lov hujjatidagi otgruzkalar soni chegarasi
BUCKETS = ((30, "0–30 kun"), (90, "31–90 kun"), (180, "91–180 kun"), (365, "181–365 kun"), (10 ** 6, "1 yildan eski"))


class DebtError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato."""


def money(kopecks: int | float) -> str:
    return f"{(kopecks or 0) / 100:,.0f}".replace(",", " ")


def today() -> date:
    return (datetime.utcnow() + timedelta(hours=5)).date()          # Toshkent


def demand_day(moment: str | None) -> date | None:
    """MoySklad vaqti (Moskva) -> Toshkent kuni."""
    try:
        return (datetime.strptime((moment or "")[:19], "%Y-%m-%d %H:%M:%S") + timedelta(hours=2)).date()
    except ValueError:
        return None


async def unpaid_demands(agent_id: str) -> list[dict]:
    """Kontragentning to'lanmagan (yoki qisman to'langan) o'tkazilgan otgruzkalari, eskisidan yangisiga."""
    href = api.make_meta("counterparty", agent_id)["meta"]["href"]
    rows, off = [], 0
    while True:
        data = await api._request("GET", "/entity/demand", params={"filter": f"agent={href};applicable=true",
                                                                     "order": "moment,asc", "limit": 1000, "offset": off})
        part = data.get("rows", [])
        rows += part
        if len(part) < 1000:
            break
        off += 1000
    out = []
    for r in rows:
        due = int(r.get("sum") or 0) - int(r.get("payedSum") or 0)
        if due > 0:
            day = demand_day(r.get("moment"))
            out.append({"id": r.get("id") or r["meta"]["href"].rsplit("/", 1)[-1], "name": r.get("name", "?"), "day": day,
                        "sum": int(r.get("sum") or 0), "due": due})
    return out


def age_summary(dems: list[dict]) -> list[tuple[str, int, int]]:
    """[(davr nomi, soni, qarz tiyinda)] — faqat bo'sh bo'lmagan davrlar."""
    res = {label: [0, 0] for _, label in BUCKETS}
    t = today()
    for d in dems:
        days = (t - d["day"]).days if d["day"] else 10 ** 6
        label = next(lbl for lim, lbl in BUCKETS if days <= lim)
        res[label][0] += 1
        res[label][1] += d["due"]
    return [(lbl, n, s) for lbl, (n, s) in res.items() if n]


def select_recent(dems: list[dict], months: int | None) -> list[tuple[dict, int]]:
    """So'nggi N oy (30 kun × N) ichidagi hamma qarz; months=None — hammasi. -> [(otgruzka, to'lanadigan summa)]"""
    if months is None:
        return [(d, d["due"]) for d in dems]
    since = today() - timedelta(days=30 * months)
    return [(d, d["due"]) for d in dems if d["day"] and d["day"] >= since]


MONTHS = ("", "yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr")


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())                          # dushanba


def in_range(dems: list[dict], start: date, end: date) -> list[dict]:
    """[start, end] (ikkalasi ham kiradi) kunlaridagi otgruzkalar."""
    return [d for d in dems if d["day"] and start <= d["day"] <= end]


def week_label(monday: date) -> str:
    sun = monday + timedelta(days=6)
    return f"{monday:%d.%m}–{sun:%d.%m.%Y}"


def month_label(y: int, m: int) -> str:
    return f"{MONTHS[m].capitalize()} {y}"


def month_range(y: int, m: int) -> tuple[date, date]:
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return date(y, m, 1), nxt - timedelta(days=1)


def by_week(dems: list[dict]) -> list[tuple[date, int, int]]:
    """Qarzi bor haftalar, yangisidan: [(dushanba, soni, qarz)]."""
    acc: dict[date, list[int]] = {}
    for d in dems:
        if d["day"]:
            a = acc.setdefault(week_start(d["day"]), [0, 0])
            a[0] += 1
            a[1] += d["due"]
    return [(k, n, sm) for k, (n, sm) in sorted(acc.items(), reverse=True)]


def by_month(dems: list[dict]) -> list[tuple[int, int, int, int]]:
    """Qarzi bor oylar, yangisidan: [(yil, oy, soni, qarz)]."""
    acc: dict[tuple[int, int], list[int]] = {}
    for d in dems:
        if d["day"]:
            a = acc.setdefault((d["day"].year, d["day"].month), [0, 0])
            a[0] += 1
            a[1] += d["due"]
    return [(y, m, n, sm) for (y, m), (n, sm) in sorted(acc.items(), reverse=True)]


def allocate(dems: list[dict], amount: int) -> list[tuple[dict, int]]:
    """Summani eng eski otgruzkadan boshlab taqsimlaydi; oxirgisi qisman bo'lishi mumkin."""
    left, out = amount, []
    for d in dems:
        if left <= 0:
            break
        pay = min(d["due"], left)
        out.append((d, pay))
        left -= pay
    return out


def _moment_now() -> str:
    return (datetime.utcnow() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")          # MoySklad vaqti (Moskva)


async def pay(agent: dict, allocation: list[tuple[dict, int]], doc_type: str = "cashin", live: bool | None = None) -> dict:
    """To'lov hujjati(lari)ni yaratadi. Har otgruzka qayta o'qiladi (boshqa joyda yopilgan bo'lishi mumkin).
    -> {"docs": [...], "paid": tiyin, "skipped": [...], "unverified": [...], "live": bool}"""
    if doc_type not in DOC_TYPES:
        raise DebtError("Noma'lum to'lov hujjati turi.")
    live = config.DEBT_LIVE if live is None else live
    fresh, skipped = [], []
    for d, want in allocation:
        cur = await api._request("GET", f"/entity/demand/{d['id']}")
        due = int(cur.get("sum") or 0) - int(cur.get("payedSum") or 0)
        amount = min(int(want), due)
        if amount > 0:
            fresh.append((cur, amount))
        else:
            skipped.append(d["name"])
    paid = sum(a for _, a in fresh)
    if not fresh or not live:
        return {"docs": [], "paid": paid, "skipped": skipped, "unverified": [], "live": live, "planned": len(fresh)}

    groups: dict[str, list] = {}
    for cur, amount in fresh:      # to'lov hujjati va otgruzka tashkiloti bir xil bo'lishi shart
        groups.setdefault(cur["organization"]["meta"]["href"], []).append((cur, amount))
    docs = []
    for items in groups.values():
        for i in range(0, len(items), MAX_OPS):
            chunk = items[i:i + MAX_OPS]
            body = {"organization": {"meta": chunk[0][0]["organization"]["meta"]}, "agent": {"meta": agent["meta"]},
                    "sum": sum(a for _, a in chunk), "moment": _moment_now(), "applicable": True,
                    "description": f"Bot orqali qarz yopildi: {len(chunk)} ta otgruzka",
                    "operations": [{"meta": c["meta"], "linkedSum": a} for c, a in chunk]}
            try:
                doc = await api._request("POST", f"/entity/{doc_type}", json_body=body)
            except api.MoySkladError as e:
                if docs:      # oldingilari yaratilgan — foydalanuvchi bilishi shart
                    raise DebtError(f"{len(docs)} ta hujjat yaratildi, keyingisida xato: {e}. Qayta urinsangiz, yopilganlari takrorlanmaydi.") from e
                raise
            docs.append({"id": doc.get("id"), "name": doc.get("name", "?"), "sum": body["sum"], "n": len(chunk)})
    unverified = []      # tekshiruv: har otgruzkaning to'langan summasi haqiqatan oshdimi?
    for cur, amount in fresh:
        try:
            now = await api._request("GET", f"/entity/demand/{cur['id']}")
            if int(now.get("payedSum") or 0) < int(cur.get("payedSum") or 0) + amount:
                unverified.append(cur.get("name", "?"))
        except api.MoySkladError:
            unverified.append(cur.get("name", "?"))
    return {"docs": docs, "paid": paid, "skipped": skipped, "unverified": unverified, "live": True}
