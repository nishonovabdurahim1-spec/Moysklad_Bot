"""
services.py — bot (chat) va Mini App ikkalasi ishlatadigan umumiy biznes-mantiq.
"""
import asyncio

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


async def stock_matrix(query: str, stores: list[dict], limit: int = 8) -> list[dict]:
    """Mahsulotlar bo'yicha HAR OMBOR qoldig'i yonma-yon (bitta oynada ko'rish uchun).
    stores: [{\"id\", \"name\"}, ...].
    Natija: [{\"id\", \"name\", \"article\", \"stores\": [{\"id\", \"name\", \"stock\", \"reserve\"}],
              \"stock_total\", \"reserve_total\", \"available\"}]
    available = jami qoldiq - rezerv (MoySklad rezerv bermasa, qoldiqning o'zi)."""
    products = await search_products(query, limit=limit)
    sem = asyncio.Semaphore(6)       # MoySklad so'rov limitiga urilmaslik uchun

    async def cell(pid: str, st: dict) -> dict:
        async with sem:
            rows = await get_stock(product_id=pid, store_id=st["id"])
        reserve = sum((r.get("reserve") or 0) for r in rows)
        return {"id": st["id"], "name": st["name"],
                "stock": total_stock(rows), "reserve": _clean(reserve)}

    async def one(p: dict) -> dict:
        pid = entity_id(p)
        cells = await asyncio.gather(*(cell(pid, st) for st in stores))
        stock_total = _clean(sum(c["stock"] for c in cells))
        reserve_total = _clean(sum(c["reserve"] for c in cells))
        return {"id": pid, "name": p.get("name", "?"), "article": p.get("article", ""),
                "stores": list(cells), "stock_total": stock_total,
                "reserve_total": reserve_total, "available": _clean(stock_total - reserve_total)}

    return list(await asyncio.gather(*(one(p) for p in products)))
