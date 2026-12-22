"""webapp/makro_api.py — Mini App «Makro» bo'limi: Makro filiallari (kod -> «Макро - …» kontragent) va artikullar
(Makro artikuli -> MoySklad mahsuloti)ni o'rgatish. Mantiq makro_orders.py da; bu yerda faqat HTTP. Faqat admin
(ishchi/skladchi ruxsat ro'yxatlarida yo'q — api.py).

  GET  /api/makro                — filiallar, mahsulot mosliklari, kutayotgan (o'rgatilmagan) kod va artikullar takliflari bilan
  POST /api/makro/store          — {code, agent_id}: filialni bog'lash; agent_id bo'sh — bog'lanishni o'chirish
  POST /api/makro/product        — {art, product_id, makro_name?}: artikulni bog'lash; product_id bo'sh — o'chirish
  POST /api/makro/accept         — ishonchli takliflarni (makro_orders.best) hammasini tasdiqlash
  POST /api/makro/retry          — kutayotgan Makro zakazlarini qayta urinish (o'rgatilgach otgruzka yaratiladi)
"""
import logging

from aiohttp import web

import chain_orders
import database
import makro_orders

from .api import USER_ID, _err, _json

logger = logging.getLogger(__name__)


def _pending_orders() -> list[dict]:
    out = []
    for o in makro_orders._open_makro_orders():
        row = database.chain_order_get(o.order_no) or {}
        out.append({"order_no": o.order_no, "store": o.store, "status": row.get("status") or "", "items": len(o.items)})
    return out


async def overview(request: web.Request) -> web.Response:
    agents = await makro_orders.makro_agents()
    stores = makro_orders.stores()
    codes: dict[str, list[str]] = {}
    for s in stores:
        codes.setdefault(s["agent_id"], []).append(s["code"])
    try:
        cat_ids = {p["id"] for p in await makro_orders.catalog()}
    except Exception:
        logger.exception("Makro: mahsulot katalogi olinmadi")
        cat_ids = None
    products = [{**p, "missing": cat_ids is not None and p["product_id"] not in cat_ids, "auto": makro_orders.auto_score(p["art"])}
                for p in makro_orders.products()]
    pending = []
    for it in makro_orders.unmapped_items():
        cands = await makro_orders.candidates(it) if cat_ids is not None else []
        top = makro_orders.best(cands)
        pending.append({"art": it.sku, "name": it.name, "cands": cands, "best_id": top["id"] if top else ""})
    pend_stores = [{"code": makro_orders.store_code(s), "store": s} for s in makro_orders.unmapped_stores()]
    return web.json_response({
        "agents": [{**a, "codes": codes.get(a["id"], [])} for a in agents],
        "stores": stores, "pending_stores": pend_stores,
        "products": products, "pending": pending, "orders": _pending_orders(),
    })


async def set_store(request: web.Request) -> web.Response:
    """{code, agent_id}: code — Excel'dagi kod («M006»), to'liq yozuv («M006-ТАШ..ГЛИНКА») yoki filial nomi («ГЛИНКА»)."""
    body = await _json(request)
    text = " ".join(str(body.get("code") or "").split())
    if not text:
        return _err(400, "Excel'dagi kod (M006) yoki filial nomini yozing.")
    agent_id = str(body.get("agent_id") or "").strip()
    if not agent_id:
        gone = makro_orders.delete(text)
        database.log(request[USER_ID], "makro_store_del", {"code": text})
        return web.json_response({"ok": bool(gone)})
    agents = {a["id"]: a["name"] for a in await makro_orders.makro_agents()}
    if agent_id not in agents:
        return _err(400, "Bu Makro kontragenti topilmadi.")
    try:
        key = makro_orders.teach_store(text, agent_id, agents[agent_id])
    except ValueError as e:
        return _err(400, str(e))
    database.log(request[USER_ID], "makro_store", {"code": key, "agent": agents[agent_id]})
    return web.json_response({"ok": True, "code": key, "agent_name": agents[agent_id]})


async def set_product(request: web.Request) -> web.Response:
    body = await _json(request)
    art = str(body.get("art") or "").strip()
    if not art.isdigit():
        return _err(400, "Makro artikuli raqam bo'lishi kerak (masalan 1000121914).")
    pid = str(body.get("product_id") or "").strip()
    if not pid:
        makro_orders.delete(art)
        database.log(request[USER_ID], "makro_product_del", {"art": art})
        return web.json_response({"ok": True})
    cat = {p["id"]: p["name"] for p in await makro_orders.catalog()}
    if pid not in cat:
        cat = {p["id"]: p["name"] for p in await makro_orders.catalog(refresh=True)}
    if pid not in cat:
        return _err(400, "Mahsulot MoySklad'da topilmadi.")
    it = makro_orders.item_by_art(art)
    makro_name = str(body.get("makro_name") or "").strip() or (it.name if it else "")
    makro_orders.set_product(art, pid, cat[pid], makro_name)
    database.log(request[USER_ID], "makro_product", {"art": art, "product": cat[pid]})
    return web.json_response({"ok": True, "art": art, "product_name": cat[pid]})


async def set_active(request: web.Request) -> web.Response:
    """{art, active}: «Nofaol» — bizda vaqtincha yo'q mahsulot otgruzkaga qo'shilmaydi (MoySklad'ga tegilmaydi)."""
    body = await _json(request)
    art = str(body.get("art") or "").strip()
    if not art.isdigit():
        return _err(400, "Makro artikuli noto'g'ri.")
    active = bool(body.get("active"))
    makro_orders.set_off(art, not active)
    database.log(request[USER_ID], "makro_active", {"art": art, "active": active})
    return web.json_response({"ok": True, "art": art, "active": active})


async def accept_all(request: web.Request) -> web.Response:
    saved = []
    for it in makro_orders.unmapped_items():
        top = makro_orders.best(await makro_orders.candidates(it))
        if top:
            makro_orders.set_product(it.sku, top["id"], top["name"], it.name)
            saved.append({"art": it.sku, "product_name": top["name"]})
    database.log(request[USER_ID], "makro_products", {"saved": len(saved)})
    return web.json_response({"saved": saved})


async def retry(request: web.Request) -> web.Response:
    results = []
    for o in makro_orders._open_makro_orders():
        try:
            r = await chain_orders.retry(o.order_no)
        except Exception as e:
            logger.exception("Makro zakaz %s qayta urinilmadi", o.order_no)
            results.append({"order_no": o.order_no, "store": o.store, "status": chain_orders.ERROR, "text": str(e)})
            continue
        if r is None:
            continue
        text = r.error or ("otgruzka №" + r.demand if r.demand else chain_orders.STATUS_LABEL.get(r.status, r.status))
        results.append({"order_no": r.order_no, "store": r.store, "status": r.status, "text": text, "total": r.total,
                        "missing": r.missing_products or r.missing_prices})
    database.log(request[USER_ID], "makro_retry", {"n": len(results)})
    return web.json_response({"results": results})


def register(app: web.Application) -> None:
    app.add_routes([
        web.get("/api/makro", overview),
        web.post("/api/makro/store", set_store),
        web.post("/api/makro/product", set_product),
        web.post("/api/makro/accept", accept_all),
        web.post("/api/makro/active", set_active),
        web.post("/api/makro/retry", retry),
    ])
