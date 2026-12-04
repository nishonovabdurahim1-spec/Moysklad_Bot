"""
appdata.py — Mini ilova uchun ma'lumotlar: buyurtmalar ro'yxati va tafsiloti, holatni
o'zgartirish, izoh va kunlik xulosa.
Telegram'ga bog'liq emas (autoship.py kabi), shuning uchun alohida sinab ko'riladi.
(Yangi buyurtma yaratish, tarix va qoldiq loyihadagi «Hujjat», «Tarix», «Qoldiq» bo'limlarida bor.)
"""
import asyncio
import re
import time
from datetime import datetime, timedelta, timezone

import config
import draft_store
import moysklad_api as api
from autoship import (
    ShippingError, _cache, _id_from_href, fetch_order, fetch_positions,
    get_org, get_store, is_airport, list_demand_states, list_new_orders, list_ship_orders, norm,
)

STATE_NEW = "Новый"
STATE_CONFIRMED = "Подтвержден"
SETTABLE_STATES = (STATE_CONFIRMED, config.SHIP_TRIGGER_STATE)   # ilovadan o'rnatish mumkin


# ----------------------------------------------------------------------
# Buyurtma holatlari (nomi -> meta), kesh bilan
# ----------------------------------------------------------------------
async def order_states() -> list[dict]:
    if "order_states" not in _cache:
        data = await api._request("GET", "/entity/customerorder/metadata")
        _cache["order_states"] = [
            {"name": s.get("name", "?"), "meta": s["meta"]} for s in data.get("states", []) or []
        ]
    return _cache["order_states"]


async def _state_meta(name: str) -> dict:
    for s in await order_states():
        if norm(s["name"]) == norm(name):
            return s["meta"]
    raise ShippingError(f"Buyurtma holati «{name}» topilmadi.")


def _pos_id(r: dict) -> str:
    href = (r.get("meta") or {}).get("href")
    return r.get("id") or (_id_from_href(href) if href else "")


def _row(o: dict) -> dict:
    agent = (o.get("agent") or {}).get("name", "?")
    return {
        "id": o.get("id") or _id_from_href(o["meta"]["href"]),
        "name": o.get("name", "?"),
        "agent": agent,
        "state": (o.get("state") or {}).get("name", ""),
        "sum": (o.get("sum") or 0) / 100,
        "moment": (o.get("moment") or "")[:16],
        "positions": ((o.get("positions") or {}).get("meta") or {}).get("size", 0),
        "comment": (o.get("description") or "").strip()[:200],
        "airport": is_airport(agent),
        "has_demand": bool(o.get("demands")),
    }


async def state_names() -> list[str]:
    return [s["name"] for s in await order_states()]


async def list_orders(state: str | None = None, q: str | None = None, limit: int = 30) -> list[dict]:
    params = {"order": "moment,desc", "expand": "agent,state", "limit": limit}
    if state and state != "all":
        params["filter"] = f"state={(await _state_meta(state))['href']}"
    if q and q.strip():
        params["search"] = q.strip()
    data = await api._request("GET", "/entity/customerorder", params=params)
    return [_row(o) for o in data.get("rows", [])]


async def list_demands(q: str | None = None, limit: int = 30, date_from: str | None = None,
                       date_to: str | None = None) -> list[dict]:
    """Otgruzkalar (oxirgilari birinchi). id — bog'langan zakaz ID si (tafsilot/nakladnoy shu orqali), bo'lmasa bo'sh."""
    params = {"order": "moment,desc", "expand": "agent,state,customerOrder", "limit": limit}
    if q and q.strip():
        params["search"] = q.strip()
    flt = []
    try:                                     # sana chegaralari Toshkent kuni bo'yicha (MoySklad vaqtiga o'giriladi)
        if date_from:
            flt.append("moment>=" + api.tashkent_to_moysklad(f"{date_from}T00:00"))
        if date_to:
            flt.append("moment<=" + api.tashkent_to_moysklad(f"{date_to}T23:59"))
    except ValueError as e:
        raise ShippingError(str(e)) from None
    if flt:
        params["filter"] = ";".join(flt)
    if flt or params.get("search"):
        params["limit"] = 100                # qidiruv/davr bo'yicha ko'proq natija
    data = await api._request("GET", "/entity/demand", params=params)
    out = []
    for d in data.get("rows", []):
        order = d.get("customerOrder") or {}
        out.append({
            "id": d.get("id") or _id_from_href(d["meta"]["href"]),
            "order_id": order.get("id") or (_id_from_href(order["meta"]["href"]) if order.get("meta") else ""),
            "order_name": order.get("name", ""),
            "name": d.get("name", "?"),
            "agent": (d.get("agent") or {}).get("name", "?"),
            "state": (d.get("state") or {}).get("name", ""),
            "sum": (d.get("sum") or 0) / 100,
            "moment": (d.get("moment") or "")[:16],
            "comment": (d.get("description") or "").strip()[:200],
        })
    return out


# ----------------------------------------------------------------------
# Buyurtma tafsiloti
# ----------------------------------------------------------------------
def _actions(state_name: str, has_demand: bool) -> list[dict]:
    """Asosiy tugma — bir bosishda otgruzka («Новый»/«Подтвержден» bo'lsa avtomatik «Собран» ga o'tadi)."""
    if has_demand:
        return []
    n = norm(state_name)
    ship = {"do": "ship", "label": "✅ Otgruzka qilish"}
    if n == norm(STATE_NEW):
        return [{**ship, "promote": True}, {"do": "state", "state": STATE_CONFIRMED, "label": "✔️ Tasdiqlash"}]
    if n == norm(STATE_CONFIRMED):
        return [{**ship, "promote": True}]
    if n == norm(config.SHIP_TRIGGER_STATE):
        return [ship]
    return []


async def _fetch_positions_by_id(order_id: str) -> list[dict]:
    data = await api._request("GET", f"/entity/customerorder/{order_id}/positions",
                              params={"expand": "assortment", "limit": 1000})
    return data.get("rows", [])


async def _ship_options() -> tuple[list[dict], str | None, list[str]]:
    """Otgruzka sozlamalari: omborlar, standart ombor ID si, otgruzka holatlari (hammasi keshlanadi)."""
    stores, store, states = await asyncio.gather(
        draft_store.get_catalog("store"), get_store(), list_demand_states())
    sid = store.get("id") or _id_from_href(store["meta"]["href"])
    return stores, (sid if any(x["id"] == sid for x in stores) else None), [x["name"] for x in states]


async def order_detail(order_id: str) -> dict:
    # Buyurtma, uning pozitsiyalari va otgruzka sozlamalari BIR VAQTDA so'raladi (oldin ketma-ket edi)
    order, rows, opts = await asyncio.gather(
        fetch_order(order_id), _fetch_positions_by_id(order_id), _ship_options(),
        return_exceptions=True)
    for r in (order, rows):
        if isinstance(r, BaseException):
            raise r
    items, total = [], 0.0
    for r in rows:
        qty = r.get("quantity") or 0
        if qty <= 0:
            continue
        price = (r.get("price") or 0) / 100
        discount = r.get("discount") or 0
        summ = qty * price * (1 - discount / 100)
        total += summ
        items.append({"id": _pos_id(r),
                      "name": (r.get("assortment") or {}).get("name", "?"),
                      "product_id": _assort_id(r),
                      "has_image": bool((((r.get("assortment") or {}).get("images") or {}).get("meta") or {}).get("size")),
                      "quantity": qty, "price": price, "discount": discount, "sum": summ})
    agent = (order.get("agent") or {}).get("name", "?")
    try:
        org_name = (await get_org("airport" if is_airport(agent) else "other")).get("name", "?")
        store_name = (await get_store()).get("name", "?")
    except Exception:                       # tafsilotni ko'rsatishga xalaqit bermasin
        org_name = store_name = "?"
    state_name = (order.get("state") or {}).get("name", "")
    has_demand = bool(order.get("demands"))
    stores, default_store, demand_states = [], None, []
    if not has_demand and not isinstance(opts, BaseException):
        stores, default_store, demand_states = opts
    return {
        "id": order.get("id") or order_id,
        "name": order.get("name", "?"),
        "moment": (order.get("moment") or "")[:16],
        "state": state_name,
        "agent": agent, "agent_id": _agent_id(order), "org": org_name, "store": store_name,
        "comment": (order.get("description") or "").strip(),
        "items": items, "total": total,
        "has_demand": has_demand,
        "demand_id": _id_from_href(order["demands"][0]["meta"]["href"]) if has_demand else None,
        "actions": _actions(state_name, has_demand),
        "demand_state": config.SHIP_DEMAND_STATE,
        "stores": stores, "default_store_id": default_store, "demand_states": demand_states,
    }


async def set_order_state(order_id: str, state_name: str) -> str:
    allowed = {norm(s) for s in SETTABLE_STATES}
    if norm(state_name) not in allowed:
        raise ShippingError(f"Ilovadan «{state_name}» holatini o'rnatib bo'lmaydi.")
    order = await fetch_order(order_id)
    if order.get("demands"):
        raise ShippingError("Bu buyurtma allaqachon otgruzka qilingan, holatini o'zgartirib bo'lmaydi.")
    meta = await _state_meta(state_name)
    await api._request("PUT", f"/entity/customerorder/{order_id}", json_body={"state": {"meta": meta}})
    return state_name


MAX_QTY = 1_000_000


def _agent_id(order: dict) -> str:
    a = order.get("agent") or {}
    href = (a.get("meta") or {}).get("href")
    return a.get("id") or (_id_from_href(href) if href else "")


def _assort_id(row: dict) -> str:
    a = row.get("assortment") or {}
    href = (a.get("meta") or {}).get("href")
    return a.get("id") or (_id_from_href(href) if href else "")


def _assort_key(row: dict) -> str:
    return ((row.get("assortment") or {}).get("meta") or {}).get("href", "")


async def _sync_demand(order: dict, order_rows: list[dict], new: dict[str, tuple[float, float]],
                       added: list[tuple[str, float, float]] = ()) -> str | None:
    """Zakaz allaqachon otgruzka qilingan bo'lsa — otgruzkaning pozitsiyalarini ham xuddi shunday yangilaydi
    (miqdor, narx, o'chirish). Mahsulot nomi bo'yicha emas, mahsulotning o'zi (meta) bo'yicha moslashadi.
    Otgruzka nomini qaytaradi. Bir nechta otgruzka bo'lsa — aniq emas, shuning uchun to'xtatiladi."""
    demands = order.get("demands") or []
    if len(demands) != 1:
        raise ShippingError("Bu zakazga bir nechta otgruzka bog'langan — ilovadan o'zgartirib bo'lmaydi, MoySklad'da o'zgartiring.")
    did = _id_from_href(demands[0]["meta"]["href"])
    demand, drows = await asyncio.gather(
        api._request("GET", f"/entity/demand/{did}"),
        api._request("GET", f"/entity/demand/{did}/positions", params={"limit": 1000}))
    kept = {_assort_key(r): new[_pos_id(r)] for r in order_rows if _pos_id(r) in new}
    removed = {_assort_key(r) for r in order_rows if _pos_id(r) not in new and (r.get("quantity") or 0) > 0}
    positions = []
    for r in drows.get("rows", []):
        key = _assort_key(r)
        if key in kept:
            qty, price = kept[key]
            positions.append({"meta": r["meta"], "quantity": qty, "price": round(price * 100)})
        elif key in removed:
            continue                                     # zakazdan olib tashlangan mahsulot otgruzkadan ham chiqadi
        else:
            positions.append({"meta": r["meta"]})        # zakazda yo'q qo'shimcha pozitsiyaga tegmaymiz
    for pid, qty, price in added:                           # zakazga yangi qo'shilgan mahsulotlar otgruzkaga ham qo'shiladi
        positions.append({"assortment": api.make_meta("product", pid), "quantity": qty, "price": round(price * 100)})
    if not positions:
        raise ShippingError("Otgruzkada kamida bitta mahsulot qolishi kerak.")
    await api._request("PUT", f"/entity/demand/{did}", json_body={"positions": positions})
    return demand.get("name")


def _parse_edit_items(items) -> tuple[dict[str, tuple[float, float]], list[tuple[str, float, float]]]:
    if not isinstance(items, list) or not items:
        raise ShippingError("Kamida bitta mahsulot qolishi kerak.")
    new: dict[str, tuple[float, float]] = {}
    added: list[tuple[str, float, float]] = []             # zakazga YANGI qo'shilayotgan mahsulotlar
    for it in items:
        try:
            qty, price = float(it["quantity"]), float(it["price"])
            pid = str(it["id"]) if it.get("id") else None
            product_id = str(it["product_id"]) if not pid else None
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ShippingError("Mahsulot ma'lumoti noto'g'ri.") from None
        if not (0 < qty <= MAX_QTY) or not (0 <= price <= 1e12) or qty != qty or price != price:
            raise ShippingError("Miqdor noldan katta, narx manfiy bo'lmasligi kerak.")
        if pid:
            new[pid] = (qty, price)
        elif product_id and re.fullmatch(r"[0-9A-Za-z-]{4,64}", product_id):
            added.append((product_id, qty, price))
        else:
            raise ShippingError("Mahsulot ma'lumoti noto'g'ri.")
    return new, added


async def update_order_items(order_id: str, items: list[dict]) -> dict:
    """Buyurtma pozitsiyalarini o'zgartiradi: miqdor va narx (so'mda). Ro'yxatda yo'q pozitsiya o'chiriladi.
    items: [{"id": pozitsiya ID, "quantity": son, "price": so'm}].
    Zakaz otgruzka qilingan bo'lsa, bog'langan otgruzka ham yangilanadi (qoldiq va summa o'zgaradi)."""
    new, added = _parse_edit_items(items)
    order, rows = await asyncio.gather(fetch_order(order_id), _fetch_positions_by_id(order_id))
    known = {_pos_id(r): r for r in rows if _pos_id(r)}
    if not set(new) <= set(known):
        raise ShippingError("Buyurtma boshqa joyda o'zgargan — sahifani yangilab, qayta urinib ko'ring.")
    positions = []
    for pid, r in known.items():
        if pid in new:
            qty, price = new[pid]
            positions.append({"meta": r["meta"], "quantity": qty, "price": round(price * 100)})
        elif (r.get("quantity") or 0) <= 0:
            positions.append({"meta": r["meta"]})             # ko'rinmaydigan nol pozitsiyalarga tegmaymiz
        # qolganlari ro'yxatdan chiqarilgan -> o'chiriladi
    for pid, qty, price in added:
        positions.append({"assortment": api.make_meta("product", pid), "quantity": qty, "price": round(price * 100)})
    if order.get("demands"):
        await _sync_demand(order, rows, new, added)           # avval otgruzka (xato bo'lsa zakaz tegilmaydi)
    await api._request("PUT", f"/entity/customerorder/{order_id}", json_body={"positions": positions})
    return await order_detail(order_id)


async def doc_detail(doc_type: str, doc_id: str) -> dict:
    """Kirim (supply) yoki chiqim (demand) hujjati: ko'rish va o'zgartirish uchun (zakaz tafsiloti shaklida)."""
    if doc_type not in ("supply", "demand"):
        raise ShippingError("Bu hujjat turini ilovada ochib bo'lmaydi.")
    doc, prow = await asyncio.gather(
        api._request("GET", f"/entity/{doc_type}/{doc_id}", params={"expand": "agent,store,organization,state,customerOrder"}),
        api._request("GET", f"/entity/{doc_type}/{doc_id}/positions", params={"expand": "assortment", "limit": 1000}))
    items, total = [], 0.0
    for r in prow.get("rows", []):
        qty = r.get("quantity") or 0
        if qty <= 0:
            continue
        price = (r.get("price") or 0) / 100
        discount = r.get("discount") or 0
        summ = qty * price * (1 - discount / 100)
        total += summ
        a = r.get("assortment") or {}
        items.append({"id": _pos_id(r), "name": a.get("name", "?"), "product_id": _assort_id(r),
                      "has_image": bool(((a.get("images") or {}).get("meta") or {}).get("size")),
                      "quantity": qty, "price": price, "discount": discount, "sum": summ})
    order = doc.get("customerOrder") or {}
    return {
        "kind": doc_type, "id": doc.get("id") or doc_id, "name": doc.get("name", "?"),
        "moment": (doc.get("moment") or "")[:16], "state": (doc.get("state") or {}).get("name", ""),
        "agent": (doc.get("agent") or {}).get("name", "?"), "agent_id": _agent_id(doc),
        "org": (doc.get("organization") or {}).get("name", "?"), "store": (doc.get("store") or {}).get("name", "?"),
        "comment": (doc.get("description") or "").strip(),
        "items": items, "total": total, "has_demand": False, "demand_id": None, "actions": [],
        "order_id": order.get("id") or (_id_from_href(order["meta"]["href"]) if order.get("meta") else ""),
    }


async def update_doc_items(doc_type: str, doc_id: str, items: list[dict]) -> dict:
    """Kirim/chiqim pozitsiyalarini o'zgartiradi (miqdor, narx, o'chirish, yangi mahsulot)."""
    if doc_type not in ("supply", "demand"):
        raise ShippingError("Bu hujjat turini o'zgartirib bo'lmaydi.")
    new, added = _parse_edit_items(items)
    doc, prow = await asyncio.gather(
        api._request("GET", f"/entity/{doc_type}/{doc_id}"),
        api._request("GET", f"/entity/{doc_type}/{doc_id}/positions", params={"limit": 1000}))
    if doc.get("customerOrder"):
        raise ShippingError("Bu otgruzka zakazga bog'langan — zakazni ochib o'zgartiring (otgruzka o'zi yangilanadi).")
    rows = prow.get("rows", [])
    known = {_pos_id(r): r for r in rows if _pos_id(r)}
    if not set(new) <= set(known):
        raise ShippingError("Hujjat boshqa joyda o'zgargan — sahifani yangilab, qayta urinib ko'ring.")
    positions = []
    for pid, r in known.items():
        if pid in new:
            qty, price = new[pid]
            positions.append({"meta": r["meta"], "quantity": qty, "price": round(price * 100)})
        elif (r.get("quantity") or 0) <= 0:
            positions.append({"meta": r["meta"]})
    for pid, qty, price in added:
        positions.append({"assortment": api.make_meta("product", pid), "quantity": qty, "price": round(price * 100)})
    await api._request("PUT", f"/entity/{doc_type}/{doc_id}", json_body={"positions": positions})
    return await doc_detail(doc_type, doc_id)


async def set_moment(kind: str, doc_id: str, local_value: str) -> str:
    """Hujjat sanasi va soatini o'zgartiradi (Toshkent vaqti kiritiladi). Otgruzkasi bor zakazda otgruzka ham
    o'zgaradi — nakladnoy otgruzka sanasi bilan chiqadi. MoySklad vaqtini qaytaradi."""
    if kind not in ("customerorder", "supply", "demand"):
        raise ShippingError("Bu hujjat turining sanasini o'zgartirib bo'lmaydi.")
    try:
        moment = api.tashkent_to_moysklad(local_value)
    except ValueError as e:
        raise ShippingError(str(e)) from None
    if not moment:
        raise ShippingError("Sana va soatni kiriting.")
    if kind == "customerorder":
        order = await fetch_order(doc_id)
        demands = order.get("demands") or []
        if len(demands) > 1:
            raise ShippingError("Bir nechta otgruzka bog'langan — sanani MoySklad'da o'zgartiring.")
        if demands:
            await api._request("PUT", f"/entity/demand/{_id_from_href(demands[0]['meta']['href'])}",
                               json_body={"moment": moment})
    await api._request("PUT", f"/entity/{kind}/{doc_id}", json_body={"moment": moment})
    _cache.pop("today_demands", None)
    return moment


async def set_order_comment(order_id: str, text: str) -> str:
    text = (text or "").strip()[:2000]
    await api._request("PUT", f"/entity/customerorder/{order_id}", json_body={"description": text})
    return text


# ----------------------------------------------------------------------
# Tarix va xulosa
# ----------------------------------------------------------------------
def _today_start_msk() -> str:
    """Bugun boshlanishi: Toshkent yarim kechasi (UTC+5), MoySklad vaqtiga (Moskva, UTC+3) o'girilgan."""
    now = datetime.now(timezone(timedelta(hours=5)))
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=2)
    return start.strftime("%Y-%m-%d %H:%M:%S")


_TODAY_TTL = 60      # soniya: bugungi otgruzkalar qisqa muddat keshlanadi (ilova tez-tez yangilanadi)


async def _today_demands(limit: int = 100) -> list[dict]:
    hit = _cache.get("today_demands")
    if hit and time.time() - hit[0] < _TODAY_TTL:
        return hit[1]
    data = await api._request("GET", "/entity/demand", params={
        "order": "moment,desc", "limit": limit, "filter": f"moment>={_today_start_msk()}"})
    rows = data.get("rows", [])
    _cache["today_demands"] = (time.time(), rows)
    return rows


async def _ready(value):
    return value


async def summary(pending: list | None = None, new: list | None = None) -> dict:
    """Kunlik xulosa. pending/new oldindan berilsa (ro'yxat bilan birga yuklangan bo'lsa) — qayta so'ralmaydi."""
    async def _new():
        try:
            return await list_new_orders(limit=100)
        except ShippingError:               # «Новый» holati topilmasa — xulosa baribir ishlasin
            return []
    pending, new, today = await asyncio.gather(
        list_ship_orders(limit=100) if pending is None else _ready(pending),
        _new() if new is None else _ready(new),
        _today_demands())
    new_count = len(new)
    done = [d for d in today if d.get("applicable", True)]
    return {
        "new": new_count,
        "pending": len(pending),
        "pending_sum": sum(o["sum"] for o in pending),
        "today_count": len(done),
        "today_sum": sum((d.get("sum") or 0) / 100 for d in done),
    }
