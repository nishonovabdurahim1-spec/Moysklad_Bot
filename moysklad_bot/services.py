"""
services.py — bot (chat) va Mini App ikkalasi ishlatadigan umumiy biznes-mantiq.
"""
import asyncio
import re
import time

import config
import moysklad_api as api

from moysklad_api import entity_id, get_stock, search_products, total_stock


async def stock_report(query: str, store_id: str | None = None, limit: int = 8) -> list[dict]:
    """Mahsulotlarni nom/artikul bo'yicha topib, qoldig'ini qaytaradi.
    store_id berilsa — faqat shu ombor bo'yicha, aks holda barcha omborlar yig'indisi.
    Natija: [{"id", "name", "article", "stock"}]"""
    products = await search_products(query, limit=limit)

    async def one(p: dict) -> dict:
        rows = await get_stock(product_id=entity_id(p), store_id=store_id)
        return {"id": entity_id(p), "name": p.get("name", "?"),
                "article": p.get("article", ""), "stock": total_stock(rows)}

    return list(await asyncio.gather(*(one(p) for p in products)))


def _clean(x: float) -> int | float:
    return int(x) if float(x).is_integer() else round(x, 3)


_STOCK_TTL = 60.0                       # soniya
_STOCK_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
_STOCK_SEMS: dict[int, asyncio.Semaphore] = {}


def _stock_sem() -> asyncio.Semaphore:
    """MoySklad bir vaqtda 5 tadan ortiq parallel so'rovga ruxsat bermaydi (429), shuning uchun 3 ta.
    Barcha qidiruvlar uchun umumiy semafor (har event loop uchun bitta)."""
    key = id(asyncio.get_running_loop())
    if key not in _STOCK_SEMS:
        _STOCK_SEMS[key] = asyncio.Semaphore(3)
    return _STOCK_SEMS[key]


async def stock_matrix(query: str, stores: list[dict], limit: int = 5) -> list[dict]:
    """Mahsulotlar bo'yicha HAR OMBOR qoldig'i yonma-yon (bitta oynada ko'rish uchun).
    stores: [{\"id\", \"name\"}, ...].
    Natija: [{\"id\", \"name\", \"article\", \"stores\": [{\"id\", \"name\", \"stock\", \"reserve\"}],
              \"stock_total\", \"reserve_total\", \"available\"}]
    available = jami qoldiq - rezerv (MoySklad rezerv bermasa, qoldiqning o'zi)."""
    products = await search_products(query, limit=limit)

    async def cell(pid: str, st: dict) -> dict:
        key = (pid, st["id"])
        hit = _STOCK_CACHE.get(key)
        if hit and time.monotonic() - hit[0] < _STOCK_TTL:      # 60 soniya ichida qayta so'ramaymiz
            return {"id": st["id"], "name": st["name"], **hit[1]}
        async with _stock_sem():
            rows = await get_stock(product_id=pid, store_id=st["id"])
        vals = {"stock": total_stock(rows),
                "reserve": _clean(sum((r.get("reserve") or 0) for r in rows))}
        _STOCK_CACHE[key] = (time.monotonic(), vals)
        return {"id": st["id"], "name": st["name"], **vals}

    async def one(p: dict) -> dict:
        pid = entity_id(p)
        cells = await asyncio.gather(*(cell(pid, st) for st in stores))
        stock_total = _clean(sum(c["stock"] for c in cells))
        reserve_total = _clean(sum(c["reserve"] for c in cells))
        return {"id": pid, "name": p.get("name", "?"), "article": p.get("article", ""),
                "stores": list(cells), "stock_total": stock_total,
                "reserve_total": reserve_total, "available": _clean(stock_total - reserve_total)}

    return list(await asyncio.gather(*(one(p) for p in products)))


# ---------- Qoldiq jadvali: barcha mahsulotlar × omborlar ----------
_TABLE_TTL = 60.0
_TABLE_CACHE: dict[tuple, tuple[float, list[dict]]] = {}


def short_store_name(name: str) -> str:
    """Ustun sarlavhasi: config.STORE_SHORT_NAMES dan, bo'lmasa «Склад» so'zi olib tashlanib 7 belgigacha qisqartiriladi."""
    low = (name or "").lower()
    for part in config.STORE_SHORT_NAMES.split(";"):
        key, _, short = part.partition("=")
        if key.strip() and short.strip() and key.strip().lower() in low:
            return short.strip()
    base = re.sub(r"\s*склад\s*$", "", name or "", flags=re.I).strip() or (name or "?")
    return base if len(base) <= 7 else base[:6].rstrip() + "."


async def _store_rows(store_id: str) -> list[dict]:
    """Bitta ombordagi barcha qatorlar (MoySklad sahifalab beradi, har sahifa ≤1000)."""
    out: list[dict] = []
    offset = 0
    while True:
        data = await api._request("GET", "/report/stock/all", params={
            "filter": f"store={api.MOYSKLAD_BASE_URL}/entity/store/{store_id}", "limit": 1000, "offset": offset})
        rows = data.get("rows", [])
        out += rows
        if len(rows) < 1000 or offset >= 9000:
            return out
        offset += 1000


async def stock_table(stores: list[dict], query: str = "", flt: str = "all", limit: int = 300) -> dict:
    """Barcha mahsulotlar qoldig'i har ombor ustunida. flt: all | out (jami ≤ 0) | low (0 < jami ≤ STOCK_LOW_TOTAL).
    Natija: {"stores": [{id, name, short}], "rows": [{id, name, article, stock: [har ombor], total, reserve, available}],
             "count": filtrdan keyingi soni, "low_cell", "low_total"}"""
    key = tuple(s["id"] for s in stores)
    hit = _TABLE_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < _TABLE_TTL:
        merged = hit[1]
    else:
        async with _stock_sem():
            per_store = [await _store_rows(s["id"]) for s in stores]
        by_id: dict[str, dict] = {}
        for i, rows in enumerate(per_store):
            for r in rows:
                try:
                    pid = entity_id(r)
                except (KeyError, TypeError):
                    continue
                m = by_id.setdefault(pid, {"id": pid, "name": r.get("name", "?"), "article": r.get("article", ""),
                                           "stock": [0.0] * len(stores), "reserve": 0.0})
                m["stock"][i] += float(r.get("stock") or 0)
                m["reserve"] += float(r.get("reserve") or 0)
        merged = []
        for m in by_id.values():
            total = sum(m["stock"])
            merged.append({**m, "stock": [_clean(x) for x in m["stock"]], "total": _clean(total),
                           "reserve": _clean(m["reserve"]), "available": _clean(total - m["reserve"])})
        merged.sort(key=lambda m: m["name"].lower())
        _TABLE_CACHE[key] = (time.monotonic(), merged)
    q = " ".join((query or "").lower().split())
    rows = [m for m in merged if not q or q in m["name"].lower() or q in (m["article"] or "").lower()]
    if flt == "out":
        rows = [m for m in rows if m["total"] <= 0]
    elif flt == "low":
        rows = [m for m in rows if 0 < m["total"] <= config.STOCK_LOW_TOTAL]
    return {"stores": [{"id": s["id"], "name": s["name"], "short": short_store_name(s["name"])} for s in stores],
            "rows": rows[:limit], "count": len(rows), "low_cell": config.STOCK_LOW_CELL, "low_total": config.STOCK_LOW_TOTAL}


def clear_stock_cache() -> None:
    """Qoldiq o'zgargan (hujjat, sanash, ko'chirish, otgruzka) — 60 soniyalik keshni tashlaymiz."""
    _STOCK_CACHE.clear()
    _TABLE_CACHE.clear()
