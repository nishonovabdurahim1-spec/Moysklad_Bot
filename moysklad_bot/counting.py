"""
counting.py — bosqichma-bosqich sanash: haqiqiy sonni yozsangiz, bot farqni hisoblab qoldiqni to'g'rilaydi.

Ortiqcha bo'lsa — Оприходование (enter), kam bo'lsa — Списание (loss).
Kuniga HAR OMBOR va HAR TUR uchun BITTA hujjat: keyingi saqlashlar o'sha hujjatga pozitsiya qo'shadi
(hujjat topilmasa, masalan o'chirilgan bo'lsa, yangisi yaratiladi).
Saqlashdan oldin farq har doim yangidan hisoblanadi (oraliqda otgruzka bo'lgan bo'lishi mumkin).
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

import database
import moysklad_api as api

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))
KINDS = {"enter": "Оприходование", "loss": "Списание", "move": "Перемещение"}


class CountError(Exception):
    """Foydalanuvchi kiritgan ma'lumot noto'g'ri."""


def _clean(x: float) -> int | float:
    return int(x) if float(x).is_integer() else round(x, 3)


def _day() -> str:
    return datetime.now(TASHKENT).strftime("%d.%m.%Y")


def _is_big(system: float, diff: float) -> bool:
    """Katta farq (xato bosilgan bo'lishi mumkin) — qo'shimcha tasdiq so'raladi."""
    return abs(diff) > max(10, 0.5 * abs(system))


def _clean_items(items: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for it in items or []:
        pid = str(it.get("product_id") or "").strip()
        try:
            counted = float(it.get("counted"))
        except (TypeError, ValueError):
            raise CountError(f"«{it.get('name', pid)}» uchun son noto'g'ri.") from None
        if not pid or counted < 0:
            raise CountError(f"«{it.get('name', pid)}» uchun son manfiy bo'lmasligi kerak.")
        out[pid] = {"product_id": pid, "name": it.get("name") or "?", "counted": counted,
                    "from_store": str(it.get("from_store") or "").strip() or None}
    if not out:
        raise CountError("Sanalgan mahsulot yo'q.")
    if len(out) > 50:
        raise CountError("Bir vaqtda ko'pi bilan 50 ta mahsulot saqlash mumkin.")
    return list(out.values())


async def preview(store_id: str, items: list[dict]) -> list[dict]:
    """Hech narsa yozmaydi: har mahsulot uchun tizimdagi qoldiq, farq va hujjat turi."""
    items = _clean_items(items)
    sem = asyncio.Semaphore(3)               # MoySklad parallel so'rov limiti (429)

    async def one(it: dict) -> dict:
        async with sem:
            rows = await api.get_stock(product_id=it["product_id"], store_id=store_id)
        system = api.total_stock(rows)
        price = next((r.get("price") for r in rows if r.get("price")), 0) or 0     # tiyinda
        diff = it["counted"] - system
        src = it.get("from_store")
        from_stock, kind = None, "enter" if diff > 0 else "loss" if diff < 0 else None
        if diff > 0 and src and src != store_id:           # tovar aslida boshqa skladniki -> Перемещение
            async with sem:
                from_stock = api.total_stock(await api.get_stock(product_id=it["product_id"], store_id=src))
            kind = "move"
        return {"product_id": it["product_id"], "name": it["name"], "system": system,
                "counted": _clean(it["counted"]), "diff": _clean(diff), "price": int(price),
                "kind": kind, "big": _is_big(system, diff), "from_store": src if kind == "move" else None,
                "from_stock": from_stock, "short": kind == "move" and diff > from_stock}

    return list(await asyncio.gather(*(one(i) for i in items)))


async def apply(store_id: str, store_name: str, org_id: str, items: list[dict], user_id: int,
                names: dict[str, str] | None = None) -> dict:
    """Farqni yangidan hisoblab, kunlik hujjatga yozadi."""
    rows = await preview(store_id, items)
    changes = [r for r in rows if r["kind"]]
    day = _day()
    docs = []
    names = names or {}
    moves: dict[str, list[dict]] = {}
    for r in changes:
        if r["kind"] == "move":
            moves.setdefault(r["from_store"], []).append(r)
    for from_id, part in moves.items():                      # boshqa skladdan Перемещение
        docs.append(await _write_move(day, org_id, from_id, names.get(from_id, "?"), store_id, store_name,
                                      [{"product_id": r["product_id"], "name": r["name"], "qty": r["diff"],
                                        "from_stock": r["from_stock"]} for r in part], user_id))
    for kind in ("enter", "loss"):
        part = [r for r in changes if r["kind"] == kind]
        if not part:
            continue
        positions = [{"assortment": api.make_meta("product", r["product_id"]),
                      "quantity": abs(r["diff"]), "price": r["price"]} for r in part]
        doc = None
        existing = database.count_doc_get(day, store_id, kind)
        if existing:
            try:
                await api._request("POST", f"/entity/{kind}/{existing['doc_id']}/positions", json_body=positions)
                doc = {"id": existing["doc_id"], "name": existing["doc_name"], "added": True}
            except api.MoySkladError:
                logger.warning("Kunlik %s hujjatiga qo'shib bo'lmadi, yangisi yaratiladi", kind, exc_info=True)
        if doc is None:
            body = {"organization": api.make_meta("organization", org_id), "store": api.make_meta("store", store_id),
                    "applicable": True, "description": f"Sanash {day} · {store_name} (bot)", "positions": positions}
            created = await api._request("POST", f"/entity/{kind}", json_body=body)
            doc = {"id": created["id"], "name": created.get("name", "?"), "added": False}
            database.count_doc_set(day, store_id, kind, doc["id"], doc["name"])
        for r in part:
            database.count_log_add(user_id, store_id, store_name, r["product_id"], r["name"],
                                   r["system"], r["counted"], r["diff"], kind, doc["name"])
        docs.append({"kind": kind, "label": KINDS[kind], "name": doc["name"], "added": doc["added"],
                     "positions": len(part)})
    return {"docs": docs, "changed": len(changes), "unchanged": len(rows) - len(changes)}


async def _write_move(day: str, org_id: str, from_id: str, from_name: str, to_id: str, to_name: str,
                      items: list[dict], user_id: int) -> dict:
    """Kuniga har juft (qayerdan -> qayerga) uchun BITTA Перемещение; keyingi saqlashlar pozitsiya qo'shadi."""
    kind_key = f"move:{to_id}"
    positions = [{"assortment": api.make_meta("product", i["product_id"]), "quantity": i["qty"]} for i in items]
    doc = None
    existing = database.count_doc_get(day, from_id, kind_key)
    if existing:
        try:
            await api._request("POST", f"/entity/move/{existing['doc_id']}/positions", json_body=positions)
            doc = {"name": existing["doc_name"], "added": True}
        except api.MoySkladError:
            logger.warning("Kunlik Перемещение hujjatiga qo'shib bo'lmadi, yangisi yaratiladi", exc_info=True)
    if doc is None:
        body = {"organization": api.make_meta("organization", org_id), "sourceStore": api.make_meta("store", from_id),
                "targetStore": api.make_meta("store", to_id), "applicable": True,
                "description": f"Joyini to'g'rilash {day}: {from_name} → {to_name} (bot)", "positions": positions}
        created = await api._request("POST", "/entity/move", json_body=body)
        doc = {"name": created.get("name", "?"), "added": False}
        database.count_doc_set(day, from_id, kind_key, created["id"], doc["name"])
    for i in items:
        before = i.get("from_stock") or 0
        database.count_log_add(user_id, from_id, f"{from_name} → {to_name}", i["product_id"], i["name"],
                               before, _clean(before - i["qty"]), -i["qty"], "move", doc["name"])
    return {"kind": "move", "label": KINDS["move"], "name": doc["name"], "added": doc["added"], "positions": len(items)}


def _clean_move_items(items: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for it in items or []:
        pid = str(it.get("product_id") or "").strip()
        try:
            qty = float(it.get("qty"))
        except (TypeError, ValueError):
            raise CountError(f"«{it.get('name', pid)}» uchun son noto'g'ri.") from None
        if not pid or qty <= 0:
            raise CountError(f"«{it.get('name', pid)}» uchun son 0 dan katta bo'lishi kerak.")
        out[pid] = {"product_id": pid, "name": it.get("name") or "?", "qty": qty}
    if not out:
        raise CountError("Ko'chiriladigan mahsulot yo'q.")
    if len(out) > 50:
        raise CountError("Bir vaqtda ko'pi bilan 50 ta mahsulot saqlash mumkin.")
    return list(out.values())


async def preview_move(from_id: str, to_id: str, items: list[dict]) -> list[dict]:
    """Ko'chirishdan oldin: manba skladda tizim bo'yicha qancha bor (yetmasa ogohlantiradi)."""
    if not from_id or not to_id or from_id == to_id:
        raise CountError("Qayerdan va qayerga — ikki xil ombor tanlang.")
    items = _clean_move_items(items)
    sem = asyncio.Semaphore(3)

    async def one(it: dict) -> dict:
        async with sem:
            have = api.total_stock(await api.get_stock(product_id=it["product_id"], store_id=from_id))
        return {"product_id": it["product_id"], "name": it["name"], "qty": _clean(it["qty"]),
                "from_stock": have, "short": it["qty"] > have}

    return list(await asyncio.gather(*(one(i) for i in items)))


async def apply_move(from_id: str, from_name: str, to_id: str, to_name: str, org_id: str,
                     items: list[dict], user_id: int) -> dict:
    rows = await preview_move(from_id, to_id, items)
    doc = await _write_move(_day(), org_id, from_id, from_name, to_id, to_name,
                            [{"product_id": r["product_id"], "name": r["name"], "qty": r["qty"],
                              "from_stock": r["from_stock"]} for r in rows], user_id)
    return {"docs": [doc], "changed": len(rows), "unchanged": 0}
