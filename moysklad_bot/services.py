"""
services.py — bot (chat) va Mini App ikkalasi ishlatadigan umumiy biznes-mantiq.
"""
import asyncio
import time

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
