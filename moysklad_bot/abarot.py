"""«Abarot» bo'limi: faqat «свои» guruhidagi kontragentlar (filiallar) kun bo'yicha nima va qancha olgani.

Kun chegarasi: D kuni = (D-1) kuni 19:00 dan D kuni 19:00 gacha tushgan zakazlar (Toshkent vaqti, SHIP_CUTOFF_HOUR).
Mahsulot bo'yicha jami, mahsulot ustiga bosilsa — qaysi filial qancha olgani; filial qatori — zakaz (nakladnoy) ochiladi.
"""
import asyncio
import logging
import time
from datetime import date, datetime, timedelta

import config
import moysklad_api as api
from appdata import _agent_id, _assort_id, _id_from_href, _pos_id

logger = logging.getLogger(__name__)

_cache: dict = {}
_GROUP_TTL = 600       # «свои» ro'yxati 10 daqiqa eslab qolinadi
_DAY_TTL = 45          # kunlik natija qisqa keshlanadi (zakazlar tez-tez tushadi)
_SEM = asyncio.Semaphore(6)


def day_window_msk(day: date) -> tuple[str, str]:
    """Abarot kuni -> MoySklad (Moskva) vaqt oralig'i: (D-1) cutoff dan D cutoff gacha (Toshkent)."""
    h = config.SHIP_CUTOFF_HOUR
    end = datetime.combine(day, datetime.min.time()) + timedelta(hours=h)
    start = end - timedelta(days=1)
    f = "%Y-%m-%d %H:%M:%S"
    return (start - timedelta(hours=2)).strftime(f), (end - timedelta(hours=2)).strftime(f)


async def _paged(path: str, params: dict, page: int = 1000) -> list[dict]:
    """page: expand ishlatilsa MoySklad limitni 100 dan oshirishga ruxsat bermaydi (aks holda expand ishlamaydi)."""
    rows, offset = [], 0
    while True:
        data = await api._request("GET", path, params={**params, "limit": page, "offset": offset})
        part = data.get("rows", [])
        rows += part
        if len(part) < page:
            return rows
        offset += page


async def group_agent_ids() -> set[str]:
    """«свои» belgisi/guruhi bor kontragentlar (teg yoki guruh nomi bo'yicha)."""
    hit = _cache.get("group")
    if hit and time.time() - hit[0] < _GROUP_TTL:
        return hit[1]
    name = config.ABAROT_GROUP
    ids: set[str] = set()
    by_tag = await _paged("/entity/counterparty", {"filter": f"tags={name}"})
    ids |= {r.get("id") or _id_from_href(r["meta"]["href"]) for r in by_tag}
    try:
        groups = (await api._request("GET", "/entity/group", params={"limit": 100})).get("rows", [])
        for g in groups:
            if (g.get("name") or "").strip().lower() == name.lower():
                rows = await _paged("/entity/counterparty", {"filter": f"group={g['meta']['href']}"})
                ids |= {r.get("id") or _id_from_href(r["meta"]["href"]) for r in rows}
    except api.MoySkladError as e:
        logger.warning("Guruhlar ro'yxati olinmadi: %s", e)
    _cache["group"] = (time.time(), ids)
    return ids


async def _uoms() -> dict[str, str]:
    hit = _cache.get("uom")
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    try:
        rows = await _paged("/entity/uom", {})
        m = {r.get("id") or _id_from_href(r["meta"]["href"]): (r.get("name") or "") for r in rows}
    except api.MoySkladError:
        m = {}
    _cache["uom"] = (time.time(), m)
    return m


async def _positions(order_id: str) -> list[dict]:
    async with _SEM:
        data = await api._request("GET", f"/entity/customerorder/{order_id}/positions",
                                  params={"expand": "assortment", "limit": 1000})
    return data.get("rows", [])


async def abarot_day(day: date) -> dict:
    key = ("day", day.isoformat())
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < _DAY_TTL:
        return hit[1]
    start, end = day_window_msk(day)
    ids, uoms, orders = await asyncio.gather(
        group_agent_ids(), _uoms(),
        _paged("/entity/customerorder", {"expand": "agent", "order": "moment,asc",
                                         "filter": f"moment>{start};moment<={end}"}, page=100))
    mine = [o for o in orders if _agent_id(o) in ids]
    poss = await asyncio.gather(*[_positions(o.get("id") or _id_from_href(o["meta"]["href"])) for o in mine])
    products: dict[str, dict] = {}
    branches: dict[str, dict] = {}
    for o, rows in zip(mine, poss):
        oid = o.get("id") or _id_from_href(o["meta"]["href"])
        aid = _agent_id(o)
        aname = (o.get("agent") or {}).get("name", "?")
        br = branches.setdefault(aid, {"agent_id": aid, "agent": aname, "orders": [], "kinds": set()})
        br["orders"].append({"id": oid, "name": o.get("name", "?"), "moment": (o.get("moment") or "")[:16]})
        for r in rows:
            qty = r.get("quantity") or 0
            if qty <= 0:
                continue
            a = r.get("assortment") or {}
            pid = _assort_id(r) or a.get("name", "?")
            uom_href = ((a.get("uom") or {}).get("meta") or {}).get("href", "")
            uom = uoms.get(_id_from_href(uom_href), "") if uom_href else ""
            p = products.setdefault(pid, {"id": pid, "name": a.get("name", "?"), "uom": uom, "total": 0.0,
                                          "has_image": bool(((a.get("images") or {}).get("meta") or {}).get("size")),
                                          "by": {}})
            p["total"] += qty
            b = p["by"].setdefault(aid, {"agent_id": aid, "agent": aname, "qty": 0.0, "orders": []})
            b["qty"] += qty
            b["orders"].append({"id": oid, "name": o.get("name", "?"), "qty": qty})
            br["kinds"].add(pid)
    out_products = []
    for p in sorted(products.values(), key=lambda x: x["name"].lower()):
        p["by"] = sorted(p["by"].values(), key=lambda b: -b["qty"])
        out_products.append(p)
    out_branches = []
    for b in sorted(branches.values(), key=lambda x: x["agent"].lower()):
        b["kinds"] = len(b["kinds"])
        out_branches.append(b)
    res = {"date": day.isoformat(), "products": out_products, "branches": out_branches,
           "orders": len(mine), "group": config.ABAROT_GROUP,
           "window": {"from": start, "to": end}}
    _cache[key] = (time.time(), res)
    return res
