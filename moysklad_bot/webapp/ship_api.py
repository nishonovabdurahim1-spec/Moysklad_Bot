"""
webapp/ship_api.py — avto-otgruzka uchun Mini App API va MoySklad webhook qabul qiluvchi.

  GET  /api/ship-orders           — otgruzka kutayotgan («Собран») buyurtmalar
  GET  /api/orders?state=&q=      — buyurtmalar (holat va qidiruv bo'yicha)
  GET  /api/orders/{id}           — buyurtma tafsiloti + mumkin bo'lgan amallar
  POST /api/orders/{id}/ship      — otgruzka yaratish (holati «Точка»)
  POST /api/orders/{id}/state     — holatni o'zgartirish (Подтвержден / Собран)
  POST /api/orders/{id}/comment   — izohni o'zgartirish
  POST /api/orders/{id}/items     — pozitsiyalar: miqdor / narx o'zgartirish, o'chirish
  GET  /api/summary               — kunlik xulosa
  GET  /api/customers?days=&q=    — kontragentlar: oxirgi 7/30/365 kunda necha marta buyurtma bergani
  GET  /api/customers/{id}        — bitta mijoz: haftalik/oylik statistika, oxirgi buyurtmalar
  POST /ms-webhook?secret=...     — MoySklad shu manzilga voqea yuboradi (Telegram orqali ham ishlaydi)

/api/* so'rovlari api.py dagi auth_middleware bilan himoyalangan (faqat ADMIN_IDS).
"""
import asyncio
import collections
import contextlib
import hmac
import html
import logging
import re
import time

from aiohttp import web

import appdata
import autoship
import config
import customers
import database
import invoice
import moysklad_api as api
from moysklad_api import MoySkladError

from .api import BOT, BOT_TOKEN, USER_ID, _err, _json

POLLER = web.AppKey("poller", asyncio.Task)

logger = logging.getLogger(__name__)

_ID_RE = re.compile(r"[0-9a-fA-F-]{8,40}")
_tasks: set[asyncio.Task] = set()
_last_error: dict[str, str] = {}      # bir xil xatoni qayta-qayta yubormaslik uchun


def _order_id(request: web.Request) -> str:
    oid = request.match_info["id"]
    if not _ID_RE.fullmatch(oid):
        raise web.HTTPBadRequest(text='{"error": "ID noto\'g\'ri"}', content_type="application/json")
    return oid


# ----------------------------------------------------------------------
# Mini App API
# ----------------------------------------------------------------------
async def ship_orders(request: web.Request) -> web.Response:
    """«Jo'natish» bo'limi: yangi tushgan («Новый») va otgruzka kutayotgan («Собран») buyurtmalar."""
    async def _new():
        try:
            return await autoship.list_new_orders()
        except autoship.ShippingError:
            return []
    ready, new = await asyncio.gather(autoship.list_ship_orders(), _new())
    # xulosa ham shu yerda hisoblanadi: ro'yxatlar qayta so'ralmaydi (MoySklad'ga so'rovlar 5 tadan 3 tagacha kamaydi)
    return web.json_response({"orders": ready, "new": new, "summary": await appdata.summary(ready, new)})


async def orders(request: web.Request) -> web.Response:
    state = request.query.get("state") or None
    q = request.query.get("q") or None
    return web.json_response({"orders": await appdata.list_orders(state, q),
                              "states": await appdata.state_names()})


async def feedup_parse(request: web.Request) -> web.Response:
    import feedup
    body = await _json(request) if request.can_read_body else {}
    text = str(body.get("text") or "")[:4000]
    if not text.strip():
        return web.json_response({"ok": False, "error": "Matn bo'sh."}, status=400)
    return web.json_response(await feedup.preview(text))


async def comment_check(request: web.Request) -> web.Response:
    """Izoh matnini qatorlarga ajratib, har birini MoySklad mahsulotiga moslaydi (hech narsa yaratmaydi)."""
    import comment_items
    text = str((await _json(request)).get("text") or "")[:4000]
    if not text.strip():
        return _err(400, "Matn bo'sh.")
    store_id = None
    try:
        import autoship
        store_id = autoship._id_from_href((await autoship.get_store())["meta"]["href"])
    except Exception:
        pass                                  # ombor aniqlanmasa — qoldiq ko'rsatilmaydi, qolgani ishlaydi
    return web.json_response({"items": await comment_items.preview(text, store_id)})


async def comment_aliases_list(request: web.Request) -> web.Response:
    """Izoh lug'ati: admin o'rgatgan so'zlar."""
    import database
    return web.json_response({"items": database.comment_aliases_all()})


async def comment_alias_save(request: web.Request) -> web.Response:
    """Izoh lug'atiga so'z qo'shadi/yangilaydi: {phrase, product («;» bilan bir nechta), per}. Mahsulot MoySklad'da bo'lishi shart."""
    import comment_alias
    import database
    body = await _json(request) if request.can_read_body else {}
    phrase = " ".join(str(body.get("phrase") or "").split())[:120]
    key = comment_alias.key(phrase)
    names = comment_alias.split_products(str(body.get("product") or ""))[:10]
    if not key or len(key) < 2:
        return _err(400, "So'z (tochka yozgan nom) kerak.")
    if not names:
        return _err(400, "Mahsulotni tanlang.")
    try:
        per = float(str(body.get("per") if body.get("per") not in (None, "") else 1).replace(",", "."))
    except ValueError:
        return _err(400, "«Nechta dona» noto'g'ri.")
    if not 0 < per <= 100000:
        return _err(400, "«Nechta dona» 0 dan katta bo'lishi kerak.")
    entry = {"product": ";".join(names)}
    _, missing = await comment_alias.products_of(entry)
    if missing:
        return _err(400, f"MoySklad'da topilmadi: «{'», «'.join(missing)}». Mahsulotni qidiruvdan tanlang.")
    database.comment_alias_set(key, phrase, entry["product"], per)
    return web.json_response({"ok": True, "alias": key, "phrase": phrase, "product": entry["product"], "per": per})


async def comment_alias_delete(request: web.Request) -> web.Response:
    import comment_alias
    import database
    key = comment_alias.key(request.query.get("alias", ""))
    if not key:
        return _err(400, "So'z kerak.")
    return web.json_response({"ok": True, "deleted": database.comment_alias_delete(key)})


async def standards_list(request: web.Request) -> web.Response:
    import standards
    return web.json_response({"standards": standards.load(), "enabled": config.STANDARDS})


async def standards_save(request: web.Request) -> web.Response:
    import standards
    body = await _json(request)
    name = str(body.get("name") or "").strip()[:200]
    try:
        step = float(body.get("step"))
        minimum = float(body["min"]) if body.get("min") not in (None, "") else None
        up = float(body.get("up", 0.5))
    except (TypeError, ValueError):
        return _err(400, "Son noto'g'ri.")
    if not name or step <= 0 or (minimum is not None and minimum < 0) or not 0 < up <= 1:
        return _err(400, "Nom, qadam (>0) va yaxlitlash to'g'ri kiritilishi kerak.")
    database.standard_set(name, step, minimum, up, (body.get("unit") or None))
    standards.reset_cache()
    database.log(request[USER_ID], "standard_set", {"name": name, "step": step})
    return web.json_response({"ok": True})


async def standards_check(request: web.Request) -> web.Response:
    import standards
    return web.json_response({"items": await standards.check_against_moysklad()})


async def standards_rename(request: web.Request) -> web.Response:
    """Standart nomini MoySklad'dagi to'g'ri nomga almashtiradi (qadam va boshqa sozlamalar saqlanadi)."""
    import standards
    body = await _json(request)
    old, new = str(body.get("old") or "").strip(), str(body.get("new") or "").strip()[:200]
    cur = next((x for x in standards.load() if x["name"] == old), None)
    if not cur or not new:
        return _err(400, "Standart topilmadi.")
    database.standard_set(new, cur["step"], cur.get("min"), cur.get("up", 0.5), cur.get("unit"))
    if new != old:
        database.standard_delete(old)
    standards.reset_cache()
    database.log(request[USER_ID], "standard_rename", {"old": old, "new": new})
    return web.json_response({"ok": True})


async def standards_delete(request: web.Request) -> web.Response:
    import standards
    name = request.query.get("name", "").strip()
    if not name:
        return _err(400, "Nom kerak.")
    database.standard_delete(name)
    standards.reset_cache()
    database.log(request[USER_ID], "standard_delete", {"name": name})
    return web.json_response({"ok": True})


async def feedup_agents(request: web.Request) -> web.Response:
    import feedup
    names = sorted({feedup.short_name(a["name"]) for a in await feedup.feed_agents()}, key=str.casefold)
    return web.json_response({"names": names})


async def abarot(request: web.Request) -> web.Response:
    import abarot as ab
    from datetime import datetime as _dt, timedelta as _td
    raw = request.query.get("date")
    try:
        day = _dt.strptime(raw, "%Y-%m-%d").date() if raw else (_dt.utcnow() + _td(hours=5, minutes=0)).date()
    except ValueError:
        return _err(400, "Sana noto'g'ri.")
    if not raw and (_dt.utcnow() + _td(hours=5)).hour >= config.SHIP_CUTOFF_HOUR:
        day += _td(days=1)                  # 19:00 dan keyin «bugun» = ertangi kun (yangi zakazlar shu kunga)
    return web.json_response(await ab.abarot_day(day))


async def demands(request: web.Request) -> web.Response:
    q = request.query
    rows = await appdata.list_demands(q.get("q") or None, date_from=q.get("from") or None, date_to=q.get("to") or None)
    return web.json_response({"demands": rows})


async def order_detail(request: web.Request) -> web.Response:
    return web.json_response(await appdata.order_detail(_order_id(request)))


async def ship(request: web.Request) -> web.Response:
    oid = _order_id(request)
    opts: dict = {}
    if request.can_read_body:
        body = await _json(request)
        if body.get("store_id"):
            opts["store_id"] = str(body["store_id"])
        if body.get("state"):
            opts["state_name"] = str(body["state"])[:100]
        if body.get("moment"):
            try:
                opts["moment"] = api.tashkent_to_moysklad(body["moment"])
            except ValueError as e:
                return _err(400, str(e))
        if body.get("promote"):
            opts["promote"] = True       # «Новый» buyurtma: avtomatik «Собран» ga o'tib, otgruzka qilinadi
    async with autoship.order_lock(oid):
        rec = database.ship_get(oid)
        if rec and rec["status"] == "done":
            return _err(409, "Bu buyurtma allaqachon otgruzka qilingan.")
        demand = await autoship.create_shipment(oid, **opts)
        name = demand.get("name", "?")
        if rec is None:
            database.ship_claim(oid)
        database.ship_set_status(oid, "done", name)
        database.log(request[USER_ID], "shipment_created", {"order": oid, "demand": name, "via": "webapp"})
    from handlers.ship_cb import mark_shipped
    await mark_shipped(request.app.get(BOT), oid, name, opts.get("state_name") or demand.get("_state"), adjust=demand.get("_adjustments"), notes=demand.get("_notes"))   # Telegramdagi «Yangi zakaz» xabari yangilanadi
    return web.json_response({"ok": True, "name": name, "state": config.SHIP_DEMAND_STATE, "adjusted": demand.get("_adjustments") or [], "notes": demand.get("_notes") or []})


async def order_state(request: web.Request) -> web.Response:
    oid = _order_id(request)
    data = await _json(request)
    async with autoship.order_lock(oid):
        state = await appdata.set_order_state(oid, str(data.get("state", "")))
    return web.json_response({"ok": True, "state": state})


async def order_items(request: web.Request) -> web.Response:
    oid = _order_id(request)
    data = await _json(request)
    async with autoship.order_lock(oid):
        detail = await appdata.update_order_items(oid, data.get("items"))
        database.log(request[USER_ID], "order_items_updated", {"order": oid})
    if detail.get("has_demand") and request.app.get(BOT):          # Telegramdagi otgruzka xabari ham yangilansin
        from handlers.ship_cb import mark_shipped
        try:
            await mark_shipped(request.app.get(BOT), oid, "?", edited=True)
        except Exception:
            logger.exception("Telegram xabarini yangilab bo'lmadi")
    return web.json_response(detail)


async def invoice_link(request: web.Request) -> web.Response:
    """Nakladnoyni brauzerda (tashqarida) ochish uchun qisqa muddatli imzolangan havola — u yerdan chop etiladi."""
    oid = _order_id(request)
    exp, sig = invoice.sign_link(request.app[BOT_TOKEN], oid)
    base = config.WEBAPP_URL or f"https://{request.host}"
    return web.json_response({"url": f"{base}/invoice/{oid}/nakladnaya.pdf?e={exp}&s={sig}"})


async def invoice_public(request: web.Request) -> web.Response:
    """Imzolangan havola bo'yicha PDF (auth sarlavhasiz; havola 10 daqiqa amal qiladi)."""
    oid = request.match_info["id"]
    q = request.query
    if not _ID_RE.fullmatch(oid) or not invoice.check_link(request.app[BOT_TOKEN], oid, q.get("e", ""), q.get("s", "")):
        return web.Response(status=403, text="Havola eskirgan yoki noto'g'ri. Ilovadan qayta oching.")
    pdf, name = await invoice.build_invoice(oid)
    return web.Response(body=pdf, content_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{name}"', "Cache-Control": "no-store"})


def _doc_args(request: web.Request) -> tuple[str, str]:
    t, i = request.match_info["type"], request.match_info["id"]
    if t not in invoice.DOC_TEMPLATES or not _ID_RE.fullmatch(i):
        raise web.HTTPBadRequest(text='{"error": "Noto\'g\'ri hujjat."}', content_type="application/json")
    return t, i


async def doc_detail(request: web.Request) -> web.Response:
    t, i = _doc_args(request)
    return web.json_response(await appdata.doc_detail(t, i))


async def doc_items(request: web.Request) -> web.Response:
    t, i = _doc_args(request)
    body = await _json(request)
    det = await appdata.update_doc_items(t, i, body.get("items"))
    database.log(request[USER_ID], "doc_items_edit", {"doc": f"{t}:{i}"})
    return web.json_response(det)


async def order_moment(request: web.Request) -> web.Response:
    oid = _order_id(request)
    data = await _json(request)
    async with autoship.order_lock(oid):
        m = await appdata.set_moment("customerorder", oid, data.get("moment"))
    database.log(request[USER_ID], "moment_changed", {"doc": f"customerorder:{oid}"})
    return web.json_response({"moment": m[:16]})


async def doc_moment(request: web.Request) -> web.Response:
    t, i = _doc_args(request)
    data = await _json(request)
    m = await appdata.set_moment(t, i, data.get("moment"))
    database.log(request[USER_ID], "moment_changed", {"doc": f"{t}:{i}"})
    return web.json_response({"moment": m[:16]})


async def doc_invoice_link(request: web.Request) -> web.Response:
    t, i = _doc_args(request)
    exp, sig = invoice.sign_link(request.app[BOT_TOKEN], f"{t}:{i}")
    base = config.WEBAPP_URL or f"https://{request.host}"
    return web.json_response({"url": f"{base}/invoice-doc/{t}/{i}/nakladnaya.pdf?e={exp}&s={sig}"})


async def doc_invoice_public(request: web.Request) -> web.Response:
    t, i = request.match_info["type"], request.match_info["id"]
    q = request.query
    if t not in invoice.DOC_TEMPLATES or not _ID_RE.fullmatch(i) or \
            not invoice.check_link(request.app[BOT_TOKEN], f"{t}:{i}", q.get("e", ""), q.get("s", "")):
        return web.Response(status=403, text="Havola eskirgan yoki noto'g'ri. Ilovadan qayta oching.")
    pdf, name = await invoice.build_doc_invoice(t, i)
    return web.Response(body=pdf, content_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{name}"', "Cache-Control": "no-store"})


async def doc_invoice_send(request: web.Request) -> web.Response:
    t, i = _doc_args(request)
    bot = request.app.get(BOT)
    if bot is None:
        return _err(503, "Bot ulanmagan.")
    from aiogram.types import BufferedInputFile
    pdf, name = await invoice.build_doc_invoice(t, i)
    await bot.send_document(request[USER_ID], BufferedInputFile(pdf, filename=name), caption=f"🧾 {name[:-4].replace('_', ' ')}")
    database.log(request[USER_ID], "invoice_sent", {"doc": f"{t}:{i}"})
    return web.json_response({"ok": True})


async def invoice_send(request: web.Request) -> web.Response:
    """Nakladnoy PDF ni so'ragan adminning o'ziga Telegramda yuboradi (u mijozga forward qilishi mumkin)."""
    oid = _order_id(request)
    bot = request.app.get(BOT)
    if bot is None:
        return _err(503, "Bot ulanmagan.")
    from aiogram.types import BufferedInputFile
    pdf, name = await invoice.build_invoice(oid)
    await bot.send_document(request[USER_ID], BufferedInputFile(pdf, filename=name), caption=f"🧾 {name[:-4].replace('_', ' ')}")
    database.log(request[USER_ID], "invoice_sent", {"order": oid})
    return web.json_response({"ok": True})


async def order_comment(request: web.Request) -> web.Response:
    oid = _order_id(request)
    data = await _json(request)
    text = await appdata.set_order_comment(oid, str(data.get("text", "")))
    return web.json_response({"ok": True, "comment": text})


async def summary(request: web.Request) -> web.Response:
    return web.json_response(await appdata.summary())


# ----------------------------------------------------------------------
# Mijozlar statistikasi (hafta / oy / yil)
# ----------------------------------------------------------------------
async def customers_list(request: web.Request) -> web.Response:
    try:
        days = int(request.query.get("days", "30"))
    except ValueError:
        days = 30
    return web.json_response(await customers.customers_list(
        days, request.query.get("q", ""), refresh=request.query.get("refresh") == "1"))


async def customer_detail(request: web.Request) -> web.Response:
    return web.json_response(await customers.customer_detail(
        _order_id(request), refresh=request.query.get("refresh") == "1"))


# ----------------------------------------------------------------------
# Qarz: kontragent qarzdorligi va to'lov hujjati bilan yopish (faqat admin)
# ----------------------------------------------------------------------
def _som(kop) -> float:
    return round((kop or 0) / 100, 2)


async def debts_info(request: web.Request) -> web.Response:
    import debts
    aid = _order_id(request)
    dems = await debts.unpaid_demands(aid)
    return web.json_response({
        "live": config.DEBT_LIVE, "count": len(dems), "total": _som(sum(d["due"] for d in dems)),
        "ages": [{"label": lbl, "n": n, "sum": _som(sm)} for lbl, n, sm in debts.age_summary(dems)],
        "demands": [{"id": d["id"], "name": d["name"], "day": d["day"].isoformat() if d["day"] else "", "due": _som(d["due"])} for d in dems[:200]],
    })


_PAID: dict[str, tuple[float, dict]] = {}          # request_id -> (vaqt, natija): ikki marta bosilsa to'lov takrorlanmasin
_PAYING: set[str] = set()


async def debts_pay(request: web.Request) -> web.Response:
    import debts
    body = await _json(request)
    rid = str(body.get("request_id") or "")
    aid = str(body.get("agent_id") or "")
    if not rid or not _ID_RE.fullmatch(aid):
        return _err(400, "So'rov to'liq emas.")
    now = time.time()
    for k in [k for k, (t, _) in _PAID.items() if now - t > 3600]:
        del _PAID[k]
    if rid in _PAID:
        return web.json_response(_PAID[rid][1])
    if rid in _PAYING:
        return _err(409, "To'lov yaratilmoqda, kuting...")
    doc_type = str(body.get("doc_type") or "cashin")
    mode = body.get("mode")
    _PAYING.add(rid)
    try:
        dems = await debts.unpaid_demands(aid)
        if mode == "amount":
            try:
                amount = int(round(float(str(body.get("amount")).replace(" ", "").replace(",", ".")) * 100))
            except (TypeError, ValueError, OverflowError):
                return _err(400, "Summa noto'g'ri.")
            if amount <= 0:
                return _err(400, "Summa noto'g'ri.")
            alloc = debts.allocate(dems, amount)
        elif mode == "all":
            alloc = debts.select_recent(dems, None)
        elif isinstance(mode, int) and not isinstance(mode, bool) and mode in (1, 3, 6, 12):
            alloc = debts.select_recent(dems, mode)
        else:
            return _err(400, "To'lov usuli noto'g'ri.")
        if not alloc:
            return _err(400, "Yopiladigan nakladnoy topilmadi.")
        try:
            res = await debts.pay({"meta": api.make_meta("counterparty", aid)["meta"]}, alloc, doc_type)
        except debts.DebtError as e:
            return _err(400, str(e))
        out = {"live": res["live"], "paid": _som(res["paid"]), "planned": res.get("planned", len(alloc)),
               "docs": [{"name": d["name"], "sum": _som(d["sum"]), "n": d["n"]} for d in res["docs"]],
               "skipped": res["skipped"], "unverified": res["unverified"]}
        if res["live"]:
            database.log(request[USER_ID], "debt_pay", {"agent": aid, "paid": out["paid"], "docs": [d["name"] for d in out["docs"]]})
            _PAID[rid] = (now, out)
        return web.json_response(out)
    finally:
        _PAYING.discard(rid)


# ----------------------------------------------------------------------
# MoySklad webhook
# ----------------------------------------------------------------------
async def _notify(bot, text: str, order_id: str | None = None) -> None:
    from handlers.ship_cb import ship_kb          # aiogram faqat kerak bo'lganda yuklanadi
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text,
                                   reply_markup=ship_kb(order_id) if order_id else None)
        except Exception:
            logger.exception("Adminga (%s) xabar yuborib bo'lmadi", admin_id)
    for wid in config.WORKER_IDS:            # ishchilar: faqat xabar, tugmasiz
        try:
            await bot.send_message(wid, text)
        except Exception:
            logger.exception("Ishchiga (%s) xabar yuborib bo'lmadi", wid)


RATE_RETRY_DELAYS = (30, 60, 120, 300, 600)   # 429 bo'lsa: shuncha soniyadan keyin qayta (jami ~18 daqiqa)
_rate_retry: dict[str, int] = {}              # zakaz -> nechanchi qayta urinish navbatda
RETRY_PREFIX = "ship_retry:"                  # bazada: qayta urinish kutayotgan / tayyorlanmagan zakazlar


def _mark(order_id: str, status: str, attempt: int = 0, error: str = "", keep_t: bool = False) -> None:
    """keep_t=True: navbatga birinchi tushgan vaqt saqlanadi (24 soatdan keyin voz kechish uchun)."""
    import json as _json
    first = int(time.time())
    if keep_t:
        old = next((r for r in retry_list() if r["order_id"] == order_id), None)
        if old:
            first = old.get("first", old.get("t", first))
    try:
        database.vil_meta_set(RETRY_PREFIX + order_id, _json.dumps(
            {"status": status, "attempt": attempt, "error": error[:200], "t": int(time.time()), "first": first},
            ensure_ascii=False))
    except Exception:
        logger.exception("Otgruzka navbatini saqlab bo'lmadi")


def _unmark(order_id: str) -> None:
    try:
        with database._conn() as conn:
            conn.execute("DELETE FROM vil_meta WHERE k = ?", (RETRY_PREFIX + order_id,))
    except Exception:
        logger.exception("Otgruzka navbatidan o'chirib bo'lmadi")


def retry_list() -> list[dict]:
    """Bazadagi navbat: [{order_id, status (kutmoqda|tayyorlanmadi), attempt, error, t}] — eng yangisi birinchi."""
    import json as _json
    out = []
    for k, v in database.vil_meta_prefixed(RETRY_PREFIX).items():
        try:
            d = _json.loads(v)
        except ValueError:
            continue
        out.append({"order_id": k[len(RETRY_PREFIX):], **d})
    return sorted(out, key=lambda x: -x.get("t", 0))


async def handle_order(bot, order_id: str, attempt: int = 0) -> None:
    async with autoship.order_lock(order_id):
        try:
            text = await autoship.check_order(order_id)
        except api.MoySkladRateLimit as e:
            if attempt < len(RATE_RETRY_DELAYS):        # MoySklad band — xato emas: navbatga qo'yiladi
                delay = RATE_RETRY_DELAYS[attempt]
                logger.warning("Buyurtma %s: MoySklad 429, %s s dan keyin qayta (%s/%s)",
                               order_id, delay, attempt + 1, len(RATE_RETRY_DELAYS))
                _mark(order_id, "kutmoqda", attempt + 1, str(e))
                _schedule_retry(bot, order_id, attempt + 1, delay)
                return
            _rate_retry.pop(order_id, None)        # tezkor urinishlar tugadi: navbatda qoladi, har 15 daqiqada qayta
            _mark(order_id, "kutmoqda", attempt + 1, str(e), keep_t=True)
            return
        except Exception as e:
            logger.exception("Buyurtma %s ni tekshirishda xato", order_id)
            await _fail(bot, order_id, str(e))
            return
        _last_error.pop(order_id, None)
        _rate_retry.pop(order_id, None)
        _unmark(order_id)
        if text and bot is not None:
            await _notify(bot, text, order_id)


def _schedule_retry(bot, order_id: str, attempt: int, delay: float) -> None:
    if _rate_retry.get(order_id, 0) >= attempt:        # shu zakaz allaqachon navbatda
        return
    _rate_retry[order_id] = attempt

    async def later():
        await asyncio.sleep(delay)
        if _rate_retry.get(order_id) == attempt:
            await handle_order(bot, order_id, attempt)
    task = asyncio.create_task(later())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _fail(bot, order_id: str, msg: str) -> None:
    _rate_retry.pop(order_id, None)
    _mark(order_id, "tayyorlanmadi", 0, msg)
    if bot is not None and _last_error.get(order_id) != msg:
        _last_error[order_id] = msg
        await _notify(bot, f"⚠️ Buyurtma <code>{order_id}</code> bo'yicha otgruzka "
                           f"tayyorlanmadi:\n{html.escape(msg)}\n\nQayta urinish: /otgruzka_qayta "
                           "(yoki MoySklad'da zakaz holatini o'zgartirib, yana «Собран» qiling).")


async def retry_orders(bot, ids: list[str] | None = None) -> list[str]:
    """Berilgan (yoki navbatdagi hamma) zakazlarni qayta tekshiradi, bittadan, oraliq bilan. Qaytaradi: id lar."""
    ids = ids or [r["order_id"] for r in retry_list()]
    for i, oid in enumerate(ids):
        _rate_retry.pop(oid, None)
        _last_error.pop(oid, None)
        if i:
            await asyncio.sleep(2)
        await handle_order(bot, oid)
    return ids


GIVE_UP_SEC = 24 * 3600


async def resume_pending(bot, delay: float = 60) -> None:
    """Navbatdagi (429 tufayli kutayotgan) zakazlar qayta tekshiriladi: bot yonganda va keyin har 15 daqiqada.
    24 soatdan beri o'tmaganlari «tayyorlanmadi» bo'ladi va adminga BITTA umumiy xabar boradi."""
    await asyncio.sleep(delay)
    now = time.time()
    old_ones = [r for r in retry_list() if r.get("status") == "kutmoqda"
                and now - r.get("first", r.get("t", now)) > GIVE_UP_SEC]
    for r in old_ones:
        _mark(r["order_id"], "tayyorlanmadi", 0, r.get("error", ""))
    if old_ones and bot is not None:
        ids = "\n".join(f"<code>{html.escape(r['order_id'])}</code>" for r in old_ones[:20])
        await _notify(bot, f"⚠️ {len(old_ones)} ta zakaz bo'yicha otgruzka 24 soat ichida tayyorlanmadi "
                           f"(MoySklad band edi):\n{ids}\n\nQayta urinish: /otgruzka_qayta")
    pend = [r["order_id"] for r in retry_list() if r.get("status") == "kutmoqda"]
    if pend:
        logger.info("Otgruzka navbati: %d ta zakaz qayta tekshiriladi", len(pend))
        await retry_orders(bot, pend)


_announced: set[str] = set()      # yangi zakaz haqida xabar allaqachon yuborilganlar (takrorlanmasin)


async def handle_new_order(bot, order_id: str) -> None:
    """Yangi zakaz haqida adminlarga Telegram xabari yuboradi (webhook yoki zaxira tekshiruvdan).
    Bitta zakaz uchun xabar faqat bir marta ketadi (xotirada va bazada belgilanadi)."""
    if bot is None or order_id in _announced:
        return
    _announced.add(order_id)
    if not database.announce_claim(order_id):
        return                                    # oldin yuborilgan (masalan, bot qayta ishga tushgan)
    try:                 # faqat «Только Касса» / «Мешок для инкассации» — holat avtomatik o'zgaradi, otgruzka kerak emas
        if await autoship.is_cash_only(order_id):
            await autoship.set_cash_state(order_id)
            database.ship_claim(order_id)
            database.ship_set_status(order_id, "cash")
            note = await autoship.format_new_order(order_id)
            for admin_id in config.ADMIN_IDS:
                try:
                    await bot.send_message(admin_id, f"{note}\n\n💵 Holati «{config.CASH_STATE}» ga o'tkazildi — otgruzka kerak emas.",
                                           disable_notification=True)
                except Exception:
                    logger.exception("Adminga (%s) xabar yuborib bo'lmadi", admin_id)
            for wid in config.WORKER_IDS:
                try:
                    await bot.send_message(wid, f"{note}\n\n💵 Holati «{config.CASH_STATE}» ga o'tkazildi.", disable_notification=True)
                except Exception:
                    logger.exception("Ishchiga (%s) xabar yuborib bo'lmadi", wid)
            return
    except Exception:
        logger.exception("«Только касса» tekshiruvi bajarilmadi — zakaz oddiy tartibda e'lon qilinadi")
    try:
        text = await autoship.format_new_order(order_id)
    except Exception:
        _announced.discard(order_id)
        database.announce_release(order_id)
        logger.exception("Yangi buyurtma %s haqida xabar tayyorlab bo'lmadi", order_id)
        return
    from handlers.ship_cb import new_order_kb
    auto = False
    if config.AUTO_SHIP:
        try:
            auto = await autoship.is_auto_agent(((await autoship.fetch_order(order_id)).get("agent") or {}).get("meta", {}).get("href", "").rsplit("/", 1)[-1])
        except Exception:
            auto = False
    base_text = text
    if auto:
        text += f"\n\n🤖 {autoship.auto_ship_eta_text(time.time())} avtomatik otgruzka bo'ladi."
    markup = new_order_kb(order_id, auto=auto)
    for admin_id in config.ADMIN_IDS:
        try:
            msg = await bot.send_message(admin_id, text, reply_markup=markup)
            database.announce_msg_add(order_id, admin_id, msg.message_id, base_text)
        except Exception:
            logger.exception("Adminga (%s) xabar yuborib bo'lmadi", admin_id)
    for wid in config.WORKER_IDS:        # ishchilar ham xabar oladi (tugmalarsiz — o'zgartira olmaydi), holat yangilanganda xabari ham yangilanadi
        try:
            msg = await bot.send_message(wid, text)
            database.announce_msg_add(order_id, wid, msg.message_id, base_text)
        except Exception:
            logger.exception("Ishchiga (%s) xabar yuborib bo'lmadi", wid)


POLL_INTERVAL = 20           # soniya: webhook kelmay qolsa ham yangi zakaz shu vaqt ichida topiladi
POLL_WINDOW = 15 * 60        # soniya: faqat shu vaqt ichida yaratilgan zakazlar haqida xabar beriladi


async def check_new_orders(bot) -> int:
    """MoySklad'dagi oxirgi zakazlarni tekshiradi; hali e'lon qilinmagan YANGILARI haqida xabar yuboradi.
    Webhook sozlanmagan / uxlab qolgan / o'chirilgan bo'lsa ham xabar kelishini kafolatlaydi.
    Eski zakazlar (POLL_WINDOW dan oldingi) jim belgilanadi — bot ishga tushganda spam bo'lmasin."""
    now = time.time()
    sent = 0
    for o in await autoship.recent_created_orders():
        oid = o["id"]
        if oid in _announced:
            continue
        created = o["created"]
        if created is None or now - created > POLL_WINDOW:
            _announced.add(oid)
            continue
        await handle_new_order(bot, oid)
        sent += 1
    return sent


async def run_auto_ship(bot) -> int:
    """«свои» tochkalaridan kelgan va kutish vaqti o'tgan zakazlarni avtomatik otgruzka qiladi. Qaytaradi: yaratilganlar soni."""
    if not config.AUTO_SHIP:
        return 0
    from handlers.ship_cb import mark_shipped, auto_report
    n = 0
    for o in await autoship.auto_ship_due():
        oid = o["id"]
        try:
            demand = await autoship.auto_ship_one(oid)
        except Exception as e:
            logger.warning("Avto-otgruzka %s: %s", oid, e)
            await auto_report(bot, f"❌ Avtomatik otgruzka bo'lmadi (zakaz {oid[:8]}…):\n{e}", oid)
            continue
        if demand:
            n += 1
            database.log(0, "auto_shipment_created", {"order": oid, "demand": demand.get("name")})
            await mark_shipped(bot, oid, demand.get("name", "?"), demand.get("_state"), auto=True, adjust=demand.get("_adjustments"), notes=demand.get("_notes"))
    return n


async def _poll_loop(bot) -> None:
    rounds = 0
    while True:
        rounds += 1
        if rounds % 45 == 4:                       # ~1 daqiqadan keyin, so'ng har 15 daqiqada: 429 navbatidagi otgruzkalar
            try:
                await resume_pending(bot, delay=0)
            except Exception as e:
                logger.warning("Otgruzka navbatini qayta tekshirib bo'lmadi: %s", e)
        try:
            await check_new_orders(bot)
            await run_auto_ship(bot)
            await autoship.deliver_due()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("Yangi zakazlarni tekshirishda xato: %s", e)
        await asyncio.sleep(POLL_INTERVAL)


async def _start_poller(app: web.Application) -> None:
    app[POLLER] = asyncio.create_task(_poll_loop(app[BOT]))


async def _stop_poller(app: web.Application) -> None:
    task = app.get(POLLER)
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def ms_webhook(request: web.Request) -> web.Response:
    """MoySklad javobni tez kutadi: darrov "ok" qaytarib, buyurtmani fonda qayta ishlaymiz."""
    secret = request.query.get("secret", "")
    if not config.WEBHOOK_SECRET or not hmac.compare_digest(
        secret.encode(), config.WEBHOOK_SECRET.encode()
    ):
        return web.Response(status=403, text="forbidden")
    try:
        payload = await request.json()
    except ValueError:
        return web.Response(status=400, text="bad json")
    for order_id in autoship.extract_created_order_ids(payload):
        task = asyncio.create_task(handle_new_order(request.app.get(BOT), order_id))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    now = time.time()
    for uid in autoship.extract_event_uids(payload):
        _wh_uid.append((now, uid))
    created = set(autoship.extract_created_order_ids(payload))
    for order_id in autoship.extract_order_ids(payload):
        _wh_log.append((now, order_id))
        if order_id in created:
            continue                              # yangi zakaz: yuqorida e'lon qilinadi, «Собран» emas
        _pending.setdefault(order_id, now)        # o'qish emas: navbatga — har 3 s da bitta so'rov bilan tekshiriladi
    _ensure_batcher(request.app.get(BOT))
    return web.Response(text="ok")


_pending: dict[str, float] = {}                 # webhook kelgan, hali holati tekshirilmagan zakazlar
_wh_uid: collections.deque = collections.deque(maxlen=5000)   # (vaqt, kim o'zgartirdi)
_batcher: dict = {}
BATCH_EVERY = 3.0                               # soniya
BATCH_SIZE = 50


def _ensure_batcher(bot) -> None:
    t = _batcher.get("task")
    if t is None or t.done():
        _batcher["task"] = asyncio.create_task(_batch_loop(bot))


async def _batch_loop(bot) -> None:
    """Webhook'lar oqimi: har BATCH_EVERY soniyada navbatdagi zakazlar holati BITTA so'rov bilan o'qiladi.
    Faqat «Собран» bo'lib otgruzkasi yo'qlari to'liq tekshiruvga (handle_order) o'tadi. 429 bo'lsa — kutib, keyin."""
    backoff = 0.0
    idle = 0
    while True:
        await asyncio.sleep(BATCH_EVERY + backoff)
        if not _pending:
            idle += 1
            if idle > 100:                         # 5 daqiqa jim — keyingi webhook yana ishga tushiradi
                return
            continue
        idle = 0
        ids = sorted(_pending, key=_pending.get)[:BATCH_SIZE]
        try:
            brief = await autoship.orders_state_brief(ids)
        except api.MoySkladRateLimit:
            backoff = min(120.0, (backoff or 5.0) * 2)
            logger.warning("Webhook navbati: MoySklad 429, %d ta zakaz %.0f s keyin tekshiriladi", len(_pending), backoff)
            continue
        except Exception as e:                     # ommaviy so'rov ishlamasa — eski usul: har zakaz alohida
            logger.warning("Webhook navbatini bitta so'rov bilan tekshirib bo'lmadi (%s) — alohida tekshiriladi", e)
            brief = {oid: {"collected": True, "has_demand": False} for oid in ids}
        backoff = 0.0
        for oid in ids:
            _pending.pop(oid, None)
            b = brief.get(oid)
            if not b:
                continue                           # o'chirilgan zakaz
            if not b["collected"]:
                database.ship_forget(oid)          # «Собран» dan chiqdi — keyingi safar yana so'raladi
                continue
            if b["has_demand"]:
                continue
            if oid in _inflight:
                _again.add(oid)
                continue
            task = asyncio.create_task(_handle_coalesced(bot, oid))
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)


_wh_log: collections.deque = collections.deque(maxlen=5000)   # (vaqt, zakaz) — webhook'dan kelgan o'zgarishlar
_inflight: set[str] = set()
_again: set[str] = set()


async def _handle_coalesced(bot, order_id: str) -> None:
    """Bitta zakaz bo'yicha ketma-ket kelgan webhook'lar bitta tekshiruvga birlashtiriladi (MoySklad limitini tejaydi)."""
    _inflight.add(order_id)
    try:
        while True:
            _again.discard(order_id)
            await handle_order(bot, order_id)
            if order_id not in _again:
                break
    finally:
        _inflight.discard(order_id)


def webhook_stats(minutes: float = 10) -> dict:
    since = time.time() - minutes * 60
    rows = [oid for t, oid in _wh_log if t >= since]
    by: dict[str, int] = {}
    for t, uid in _wh_uid:
        if t >= since:
            by[uid] = by.get(uid, 0) + 1
    return {"events": len(rows), "orders": len(set(rows)), "pending": len(_pending),
            "who": sorted(by.items(), key=lambda x: -x[1])[:3]}


# ----------------------------------------------------------------------
# Viloyat: yuk xati → nakladnoy
# ----------------------------------------------------------------------
async def vil_parse(request: web.Request) -> web.Response:
    import viloyat
    body = await _json(request)
    text = str(body.get("text") or "")[:6000]
    branch = str(body.get("branch") or "")[:200]
    picks = body.get("picks") if isinstance(body.get("picks"), dict) else None
    try:
        groups = body.get("groups") if isinstance(body.get("groups"), dict) else None
        return web.json_response(await viloyat.preview(branch, text, picks, str(body.get("agent_id") or "") or None, groups))
    except MoySkladError as e:
        return _err(502, f"MoySklad: {e}")


async def vil_list(request: web.Request) -> web.Response:
    import viloyat
    viloyat.ensure_seed()
    viloyat._migrate_groups()
    return web.json_response({"items": [{**x, "grp": viloyat.group_of_products(x["product"])} for x in database.vil_items_all()], "branches": database.vil_branches_all(),
                              "price_type": config.VILOYAT_PRICE_TYPE})


async def vil_item_save(request: web.Request) -> web.Response:
    import viloyat
    body = await _json(request)
    alias = " ".join(str(body.get("alias") or "").split())[:120]
    product = ";".join(p.strip() for p in str(body.get("product") or "").split(";") if p.strip())[:400]
    try:
        per = float(str(1 if body.get("per") in (None, "") else body.get("per")).replace(",", "."))
        price = body.get("price")
        price = None if price in (None, "") else float(str(price).replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return _err(400, "Son noto'g'ri.")
    if not alias or per <= 0 or (price is not None and price < 0):
        return _err(400, "Nom va soni (>0) to'g'ri kiritilishi kerak.")
    old = str(body.get("old") or "").strip()
    database.vil_item_set(alias, product, per, price, (str(body.get("note") or "").strip() or None),
                          "kond" if body.get("grp") == "kond" else "vil")
    if old and old != alias:
        database.vil_item_delete(old)
    viloyat.clear_cache()
    database.log(request[USER_ID], "vil_item_set", {"alias": alias, "product": product, "price": price})
    return web.json_response({"ok": True})


async def vil_item_delete(request: web.Request) -> web.Response:
    alias = request.query.get("alias", "").strip()
    if not alias:
        return _err(400, "Nom kerak.")
    database.vil_item_delete(alias)
    database.log(request[USER_ID], "vil_item_delete", {"alias": alias})
    return web.json_response({"ok": True})


async def vil_branch_save(request: web.Request) -> web.Response:
    body = await _json(request)
    alias = " ".join(str(body.get("alias") or "").split())[:120]
    if not alias:
        return _err(400, "Filial nomi kerak.")
    old = str(body.get("old") or "").strip()
    database.vil_branch_set(alias, str(body.get("agent") or "").strip()[:200])
    if old and old != alias:
        database.vil_branch_delete(old)
    return web.json_response({"ok": True})


async def vil_branch_delete(request: web.Request) -> web.Response:
    alias = request.query.get("alias", "").strip()
    if not alias:
        return _err(400, "Nom kerak.")
    database.vil_branch_delete(alias)
    return web.json_response({"ok": True})


async def vil_check(request: web.Request) -> web.Response:
    import viloyat
    try:
        return web.json_response({"items": await viloyat.check_items()})
    except MoySkladError as e:
        return _err(502, f"MoySklad: {e}")


def register(app: web.Application) -> None:
    if app.get(BOT) is not None:                    # faqat haqiqiy bot bor bo'lganda (testlarda emas)
        app.on_startup.append(_start_poller)
        app.on_cleanup.append(_stop_poller)
    app.add_routes([
        web.get("/api/ship-orders", ship_orders),
        web.get("/api/orders", orders),
        web.get("/api/demands", demands),
        web.get("/api/abarot", abarot),
        web.post("/api/feedup/parse", feedup_parse),
        web.get("/api/feedup/agents", feedup_agents),
        web.post("/api/comment-check", comment_check),
        web.get("/api/comment-aliases", comment_aliases_list),
        web.post("/api/comment-aliases", comment_alias_save),
        web.delete("/api/comment-aliases", comment_alias_delete),
        web.post("/api/viloyat/parse", vil_parse),
        web.get("/api/viloyat", vil_list),
        web.post("/api/viloyat/items", vil_item_save),
        web.delete("/api/viloyat/items", vil_item_delete),
        web.post("/api/viloyat/branches", vil_branch_save),
        web.delete("/api/viloyat/branches", vil_branch_delete),
        web.get("/api/viloyat/check", vil_check),
        web.get("/api/standards", standards_list),
        web.post("/api/standards", standards_save),
        web.delete("/api/standards", standards_delete),
        web.get("/api/standards/check", standards_check),
        web.post("/api/standards/rename", standards_rename),
        web.get("/api/orders/{id}", order_detail),
        web.post("/api/orders/{id}/ship", ship),
        web.post("/api/orders/{id}/state", order_state),
        web.post("/api/orders/{id}/comment", order_comment),
        web.post("/api/orders/{id}/items", order_items),
        web.post("/api/orders/{id}/moment", order_moment),
        web.post("/api/docs/{type}/{id}/moment", doc_moment),
        web.post("/api/orders/{id}/invoice/link", invoice_link),
        web.post("/api/orders/{id}/invoice/send", invoice_send),
        web.get("/invoice/{id}/nakladnaya.pdf", invoice_public),
        web.get("/api/docs/{type}/{id}", doc_detail),
        web.post("/api/docs/{type}/{id}/items", doc_items),
        web.post("/api/docs/{type}/{id}/invoice/link", doc_invoice_link),
        web.post("/api/docs/{type}/{id}/invoice/send", doc_invoice_send),
        web.get("/invoice-doc/{type}/{id}/nakladnaya.pdf", doc_invoice_public),
        web.get("/api/summary", summary),
        web.get("/api/customers", customers_list),
        web.get("/api/customers/{id}", customer_detail),
        web.get("/api/debts/{id}", debts_info),
        web.post("/api/debts/pay", debts_pay),
        web.post("/ms-webhook", ms_webhook),
    ])
