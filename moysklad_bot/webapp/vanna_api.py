"""webapp/vanna_api.py — Mini App «Vanna» bo'limi: kafelardagi vannalar hisobi (vanna.py).

  GET    /api/vanna                    — hamma kafelar va hozirgi vanna soni (?refresh=1 — keshsiz)
  POST   /api/vanna/cafes              — yangi kafe: {agent_id, agent_name, label, qty, rid}
  GET    /api/vanna/cafes/{id}         — bitta kafe: hisob va tarix (kim, qachon, nima; otgruzkalar)
  POST   /api/vanna/cafes/{id}/events  — {kind: return|set, qty, note, rid}: qaytgan vannalar / sanab chiqildi
  --- faqat admin ---
  POST   /api/vanna/cafes/{id}/rename  — {label}
  DELETE /api/vanna/cafes/{id}         — kafeni ro'yxatdan olib tashlash (tarixi bilan)
  DELETE /api/vanna/events/{id}        — xato yozuvni o'chirish
  GET    /api/vanna/products?q=        — tovar qidirish (vanna tovarini tanlash uchun)
  POST   /api/vanna/settings           — {keywords: [...], products: [{id, name}]}

Yordamchi (WORKER_IDS) faqat ko'radi, kafe qo'shadi va qaytgan/sanalgan sonni yozadi (api.py dagi ruxsatlar ro'yxati).
"""
import logging

from aiohttp import web

import database
import moysklad_api as api
import vanna

from .api import ROLE, USER_ID, USER_NAME, _err, _json

logger = logging.getLogger(__name__)


def _int_id(request: web.Request, key: str = "id") -> int:
    try:
        return int(request.match_info[key])
    except (KeyError, ValueError):
        raise web.HTTPBadRequest(text='{"error": "ID noto\'g\'ri"}', content_type="application/json") from None


def _admin(request: web.Request) -> web.Response | None:
    return None if request.get(ROLE, "admin") == "admin" else _err(403, "Bu amal faqat admin uchun.")


def _rid(body: dict) -> str | None:
    rid = str(body.get("rid") or "").strip()[:64]
    return rid or None


async def overview(request: web.Request) -> web.Response:
    data = await vanna.overview(refresh=request.query.get("refresh") == "1")
    data["role"] = request.get(ROLE, "admin")
    return web.json_response(data)


async def cafe_add(request: web.Request) -> web.Response:
    body = await _json(request)
    try:
        cafe = vanna.add_cafe(body.get("agent_id"), body.get("agent_name"), body.get("label"), body.get("qty"),
                              user_id=request[USER_ID], user_name=request[USER_NAME], rid=_rid(body))
    except vanna.VannaError as e:
        return _err(400, str(e))
    database.log(request[USER_ID], "vanna_cafe_add", {"cafe": cafe.get("id"), "label": cafe.get("label"), "qty": body.get("qty")})
    return web.json_response(await vanna.detail(cafe["id"]))


async def cafe_detail(request: web.Request) -> web.Response:
    try:
        return web.json_response(await vanna.detail(_int_id(request), refresh=request.query.get("refresh") == "1"))
    except vanna.VannaError as e:
        return _err(404, str(e))


async def cafe_event(request: web.Request) -> web.Response:
    cafe_id = _int_id(request)
    body = await _json(request)
    kind = str(body.get("kind") or "")
    try:
        ev = vanna.add_event(cafe_id, kind, body.get("qty"), user_id=request[USER_ID], user_name=request[USER_NAME],
                             note=body.get("note") or "", rid=_rid(body))
    except vanna.VannaError as e:
        return _err(400, str(e))
    database.log(request[USER_ID], "vanna_" + kind, {"cafe": cafe_id, "qty": ev["qty"], "event": ev["id"]})
    return web.json_response(await vanna.detail(cafe_id))


async def cafe_rename(request: web.Request) -> web.Response:
    if (denied := _admin(request)) is not None:
        return denied
    cafe_id = _int_id(request)
    try:
        vanna.rename_cafe(cafe_id, (await _json(request)).get("label"))
    except vanna.VannaError as e:
        return _err(400, str(e))
    return web.json_response(await vanna.detail(cafe_id))


async def cafe_delete(request: web.Request) -> web.Response:
    if (denied := _admin(request)) is not None:
        return denied
    cafe_id = _int_id(request)
    cafe = vanna.cafe_get(cafe_id)
    if not cafe or not vanna.delete_cafe(cafe_id):
        return _err(404, "Kafe topilmadi.")
    database.log(request[USER_ID], "vanna_cafe_delete", {"cafe": cafe_id, "label": cafe["label"]})
    return web.json_response({"ok": True})


async def event_delete(request: web.Request) -> web.Response:
    if (denied := _admin(request)) is not None:
        return denied
    try:
        ev = vanna.delete_event(_int_id(request))
    except vanna.VannaError as e:
        return _err(400, str(e))
    if not ev:
        return _err(404, "Yozuv topilmadi.")
    database.log(request[USER_ID], "vanna_event_delete", ev)
    return web.json_response(await vanna.detail(ev["cafe_id"]))


async def products(request: web.Request) -> web.Response:
    if (denied := _admin(request)) is not None:
        return denied
    q = request.query.get("q", "").strip()
    if len(q) < 2:
        return web.json_response([])
    rows = await api.search_products(q, limit=10)
    return web.json_response([{"id": api.entity_id(r), "name": r.get("name") or "?"} for r in rows])


async def save_settings(request: web.Request) -> web.Response:
    if (denied := _admin(request)) is not None:
        return denied
    body = await _json(request)
    try:
        conf = vanna.save_settings(body.get("keywords"), body.get("products"))
    except vanna.VannaError as e:
        return _err(400, str(e))
    database.log(request[USER_ID], "vanna_settings", conf)
    return web.json_response(conf)


def register(app: web.Application) -> None:
    app.add_routes([
        web.get("/api/vanna", overview),
        web.post("/api/vanna/cafes", cafe_add),
        web.get("/api/vanna/cafes/{id}", cafe_detail),
        web.post("/api/vanna/cafes/{id}/events", cafe_event),
        web.post("/api/vanna/cafes/{id}/rename", cafe_rename),
        web.delete("/api/vanna/cafes/{id}", cafe_delete),
        web.delete("/api/vanna/events/{id}", event_delete),
        web.get("/api/vanna/products", products),
        web.post("/api/vanna/settings", save_settings),
    ])
