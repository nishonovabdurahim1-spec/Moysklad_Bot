"""
customers.py — kontragentlar bo'yicha buyurtma statistikasi (hafta / oy / yil).

Katta mijozlar (Feed Up va shunga o'xshash) hafta, oy, yil davomida necha marta buyurtma
berganini ko'rsatadi. Ma'lumot MoySklad'dagi «Заказ покупателя» hujjatlaridan olinadi;
«Отменен» holatidagi buyurtmalar hisobga olinmaydi. Telegram'ga bog'liq emas.

Vaqt MoySklad'da Moskva vaqtida (UTC+3) saqlanadi — hisob ham shu vaqtda.
"""
import asyncio
import time
from datetime import datetime, timedelta, timezone

import appdata
import config
import moysklad_api as api
from autoship import _id_from_href, norm

MSK = timezone(timedelta(hours=3))
PAGE = 1000            # MoySklad bitta so'rovda eng ko'pi bilan 1000 ta qator beradi
MAX_PAGES = 20         # xavfsizlik chegarasi: bitta hisobda eng ko'pi 20 000 buyurtma
CANCELLED_STATE = "Отменен"
PERIODS = (7, 30, 365)
CACHE_TTL = 300        # soniya: bir xil hisob 5 daqiqa keshda turadi
NAMES_TTL = 3600       # kontragent nomlari ro'yxati 1 soat keshda turadi
_cache: dict = {}
_sem: asyncio.Semaphore | None = None
_sem_loop = None


def clear_cache() -> None:
    _cache.clear()


def now_msk() -> datetime:
    return datetime.now(MSK).replace(tzinfo=None)


def parse_moment(value: str | None) -> datetime | None:
    try:
        return datetime.strptime((value or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _semaphore() -> asyncio.Semaphore:
    """MoySklad bir vaqtda 5 tadan ortiq so'rovga ruxsat bermaydi — 3 ta bilan cheklaymiz."""
    global _sem, _sem_loop
    loop = asyncio.get_running_loop()
    if _sem is None or _sem_loop is not loop:
        _sem, _sem_loop = asyncio.Semaphore(3), loop
    return _sem


async def _get(path: str, params: dict) -> dict:
    async with _semaphore():
        return await api._request("GET", path, params=params)


async def _paged(path: str, params: dict) -> tuple[list[dict], bool]:
    """Hamma sahifalarni o'qiydi (parallel, lekin cheklangan). (qatorlar, to'liq emasmi)"""
    first = await _get(path, {**params, "limit": PAGE, "offset": 0})
    rows = list(first.get("rows", []))
    size = (first.get("meta") or {}).get("size", len(rows))
    pages = min(MAX_PAGES, -(-size // PAGE)) if size else 1
    if pages > 1:
        rest = await asyncio.gather(*(
            _get(path, {**params, "limit": PAGE, "offset": i * PAGE}) for i in range(1, pages)))
        for r in rest:
            rows += r.get("rows", [])
    return rows, size > pages * PAGE


async def _cancelled_href() -> str | None:
    for s in await appdata.order_states():
        if norm(s["name"]) == norm(CANCELLED_STATE):
            return s["meta"]["href"]
    return None


async def fetch_orders(days: int, agent_id: str | None = None) -> tuple[list[dict], bool]:
    """Oxirgi `days` kundagi buyurtmalar (bekor qilinganlarsiz). agent_id berilsa — faqat shu mijozniki."""
    since = (now_msk() - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
    filters = [f"moment>={since}"]
    cancelled = await _cancelled_href()
    if cancelled:
        filters.append(f"state!={cancelled}")
    if agent_id:
        filters.append(f"agent={config.MOYSKLAD_BASE_URL}/entity/counterparty/{agent_id}")
    return await _paged("/entity/customerorder", {"filter": ";".join(filters), "order": "moment,desc"})


async def counterparty_names() -> dict[str, str]:
    cached = _cache.get("names")
    if cached and time.time() - cached[0] < NAMES_TTL:
        return cached[1]
    rows, _ = await _paged("/entity/counterparty", {})
    names = {r.get("id") or _id_from_href(r["meta"]["href"]): r.get("name", "?") for r in rows}
    _cache["names"] = (time.time(), names)
    return names


# ----------------------------------------------------------------------
# Hisoblash (sof funksiyalar — oson sinaladi)
# ----------------------------------------------------------------------
def _agent_id(order: dict) -> str | None:
    href = ((order.get("agent") or {}).get("meta") or {}).get("href")
    return _id_from_href(href) if href else None


def aggregate(rows: list[dict], names: dict[str, str]) -> list[dict]:
    """Buyurtmalarni kontragent bo'yicha guruhlaydi: soni, summasi, oxirgisi, o'rtacha oraliq (kun)."""
    groups: dict[str, dict] = {}
    for o in rows:
        aid, t = _agent_id(o), parse_moment(o.get("moment"))
        if not aid or t is None:
            continue
        g = groups.setdefault(aid, {"count": 0, "sum": 0.0, "times": []})
        g["count"] += 1
        g["sum"] += (o.get("sum") or 0) / 100
        g["times"].append(t)
    out = []
    for aid, g in groups.items():
        ts = sorted(g["times"])
        gap = round((ts[-1] - ts[0]).total_seconds() / 86400 / (len(ts) - 1), 1) if len(ts) > 1 else None
        out.append({"id": aid, "name": names.get(aid, "—"), "count": g["count"], "sum": g["sum"],
                    "last": ts[-1].strftime("%Y-%m-%d %H:%M"), "avg_gap": gap})
    out.sort(key=lambda d: (-d["count"], -d["sum"], d["name"]))
    return out


def customer_stats(rows: list[dict], now: datetime) -> dict:
    """Bitta mijozning buyurtmalari (oxirgi yil): 7/30/365 kunlik soni, haftalik va oylik qatorlar."""
    items = []
    for o in rows:
        t = parse_moment(o.get("moment"))
        if t is not None:
            items.append((t, (o.get("sum") or 0) / 100, o))
    items.sort(key=lambda x: x[0], reverse=True)

    periods = {}
    for days in PERIODS:
        edge = now - timedelta(days=days)
        sel = [it for it in items if it[0] >= edge]
        periods[str(days)] = {"count": len(sel), "sum": sum(it[1] for it in sel)}

    weekly = []                                  # oxirgi 8 hafta (7 kunlik oraliqlar), eskisi birinchi
    for i in range(7, -1, -1):
        end, start = now - timedelta(days=7 * i), now - timedelta(days=7 * (i + 1))
        weekly.append({"label": (start + timedelta(days=1)).strftime("%d.%m"),
                       "count": sum(1 for it in items if start < it[0] <= end)})

    monthly = []                                 # oxirgi 12 taqvim oyi, eskisi birinchi
    y, m = now.year, now.month
    months = []
    for _ in range(12):
        months.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    for (yy, mm) in reversed(months):
        sel = [it for it in items if it[0].year == yy and it[0].month == mm]
        monthly.append({"label": f"{mm:02d}.{str(yy)[2:]}", "count": len(sel), "sum": sum(it[1] for it in sel)})

    gap = None
    if len(items) > 1:
        gap = round((items[0][0] - items[-1][0]).total_seconds() / 86400 / (len(items) - 1), 1)
    return {
        "periods": periods, "weekly": weekly, "monthly": monthly, "avg_gap": gap,
        "last": items[0][0].strftime("%Y-%m-%d %H:%M") if items else None,
        "days_since_last": (now - items[0][0]).days if items else None,
        "recent": [{"id": o.get("id") or _id_from_href(o["meta"]["href"]), "name": o.get("name", "?"),
                    "moment": t.strftime("%Y-%m-%d %H:%M"), "sum": s} for t, s, o in items[:10]],
    }


# ----------------------------------------------------------------------
# API uchun
# ----------------------------------------------------------------------
async def customers_list(days: int, q: str = "", refresh: bool = False) -> dict:
    """Hamma kontragentlar: oxirgi `days` kunda necha marta buyurtma bergani."""
    if days not in PERIODS:
        days = 30
    key = ("list", days)
    cached = _cache.get(key)
    if cached and not refresh and time.time() - cached[0] < CACHE_TTL:
        data = cached[1]
    else:
        (rows, truncated), names = await asyncio.gather(fetch_orders(days), counterparty_names())
        agg = aggregate(rows, names)
        data = {"days": days, "clients": len(agg), "orders": sum(a["count"] for a in agg),
                "sum": sum(a["sum"] for a in agg), "truncated": truncated, "rows": agg}
        _cache[key] = (time.time(), data)
    query = norm(q)
    rows = [r for r in data["rows"] if not query or query in norm(r["name"])]
    return {**data, "rows": rows[:300], "shown": min(len(rows), 300), "found": len(rows)}


async def customer_detail(agent_id: str, refresh: bool = False) -> dict:
    key = ("detail", agent_id)
    cached = _cache.get(key)
    if cached and not refresh and time.time() - cached[0] < CACHE_TTL:
        return cached[1]
    agent_task = api._request("GET", f"/entity/counterparty/{agent_id}")
    (rows, truncated), agent = await asyncio.gather(fetch_orders(365, agent_id), agent_task)
    data = {"id": agent_id, "name": agent.get("name", "?"), "phone": agent.get("phone") or "",
            "truncated": truncated, **customer_stats(rows, now_msk())}
    _cache[key] = (time.time(), data)
    return data
