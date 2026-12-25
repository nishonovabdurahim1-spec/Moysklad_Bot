"""
autoship.py — Buyurtma «Собран» bo'lganda otgruzka tayyorlash mantig'i.

Bu modul Telegram'ga bog'liq emas (faqat MoySklad bilan ishlaydi), shuning uchun
alohida sinab ko'rish oson.

Ish tartibi:
  1. MoySklad webhook yuboradi -> extract_order_ids()
  2. check_order()   -> buyurtma «Собран» va hali otgruzka yo'q bo'lsa, Telegram uchun
                        ko'rinish matnini qaytaradi (adminga tasdiqlash uchun)
  3. create_shipment() -> admin ✅ bosganda: buyurtmani qayta o'qiydi, otgruzkani
                        yaratadi (provedено) va holatini «Точка» qiladi
"""
import asyncio
import time
from datetime import datetime, timedelta, timezone
import html
import logging
import re

import config
import database
import draft_store
import moysklad_api as api

logger = logging.getLogger(__name__)


class ShippingError(Exception):
    """Otgruzkani tayyorlab bo'lmaydigan holat (foydalanuvchiga ko'rsatiladi)."""


class ShippingSkip(Exception):
    """Xato emas: bu buyurtma bilan hozir hech narsa qilish shart emas."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason  # "not_trigger" | "has_demand"


# ----------------------------------------------------------------------
# Yordamchilar
# ----------------------------------------------------------------------
def norm(s: str | None) -> str:
    """Nomlarni solishtirish uchun: ё=е, katta-kichik harf va ortiqcha bo'shliqlarsiz."""
    s = (s or "").replace("ё", "е").replace("Ё", "Е").casefold()
    return re.sub(r"\s+", " ", s).strip()


def is_airport(agent_name: str | None) -> bool:
    return norm(agent_name) in {norm(x) for x in config.AIRPORT_AGENTS}


def org_rule(orgs: list[dict]) -> dict:
    """Zakaz yozishda tashkilot qoidasi (ilova avtomatik tanlashi uchun):
    kontragent nomi `airports` ro'yxatida bo'lsa — HASANOV GOODS, aks holda — UNIGEL BIZNES."""
    def pick(keyword: str, override: str) -> str | None:
        if override:
            return override
        found = [o["id"] for o in orgs if norm(keyword) in norm(o.get("name"))]
        return found[0] if len(found) == 1 else None
    return {
        "airports": [norm(x) for x in config.AIRPORT_AGENTS],
        "airport_org_id": pick(config.ORG_AIRPORT_KEYWORD, config.ORG_AIRPORT_ID),
        "other_org_id": pick(config.ORG_OTHER_KEYWORD, config.ORG_OTHER_ID),
    }


def fmt_money(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ")


def _id_from_href(href: str) -> str:
    return href.split("?")[0].rstrip("/").rsplit("/", 1)[-1]


def extract_order_ids(payload: dict) -> list[str]:
    """Webhook xabaridan buyurtma ID larini ajratadi (takrorlarsiz, tartib saqlanadi)."""
    ids: list[str] = []
    for ev in (payload or {}).get("events", []) or []:
        meta = ev.get("meta") or {}
        if meta.get("type") != "customerorder":
            continue
        if ev.get("action") not in ("UPDATE", "CREATE"):
            continue
        href = meta.get("href") or ""
        if not href:
            continue
        oid = _id_from_href(href)
        if oid and oid not in ids:
            ids.append(oid)
    return ids


def extract_event_uids(payload: dict) -> list[str]:
    """Webhook'dagi har bir zakaz o'zgarishini kim qilgani (MoySklad foydalanuvchi logini yoki ilova)."""
    out = []
    for ev in (payload or {}).get("events", []) or []:
        if (ev.get("meta") or {}).get("type") == "customerorder" and ev.get("action") == "UPDATE":
            out.append(str(ev.get("uid") or "?"))
    return out


async def orders_state_brief(ids: list[str]) -> dict[str, dict]:
    """Bir nechta zakazning holatini BITTA so'rov bilan o'qiydi: {id: {"collected": bool, "has_demand": bool}}.
    429 da qayta urinmaydi (chaqiruvchi navbatga qaytaradi)."""
    trig = await _order_state_href(config.SHIP_TRIGGER_STATE)
    flt = ";".join(f"id={i}" for i in ids)
    data = await api._request("GET", "/entity/customerorder", params={"filter": flt, "limit": 100}, retry_429=False)
    out = {}
    for o in data.get("rows", []):
        oid = o.get("id") or _id_from_href(o["meta"]["href"])
        href = ((o.get("state") or {}).get("meta") or {}).get("href", "")
        out[oid] = {"collected": href.split("?")[0] == trig.split("?")[0], "has_demand": bool(o.get("demands"))}
    return out


def extract_created_order_ids(payload: dict) -> list[str]:
    """Webhook xabaridan faqat YANGI yaratilgan (CREATE) buyurtmalar ID larini ajratadi."""
    ids: list[str] = []
    for ev in (payload or {}).get("events", []) or []:
        meta = ev.get("meta") or {}
        if meta.get("type") != "customerorder" or ev.get("action") != "CREATE":
            continue
        oid = _id_from_href(meta.get("href") or "")
        if oid and oid not in ids:
            ids.append(oid)
    return ids


# Bir buyurtma bo'yicha amallar bir vaqtda ikki marta ishlamasligi uchun
_locks: dict[str, asyncio.Lock] = {}


def order_lock(order_id: str) -> asyncio.Lock:
    lock = _locks.get(order_id)
    if lock is None:
        lock = _locks[order_id] = asyncio.Lock()
    return lock


# ----------------------------------------------------------------------
# Tashkilot, ombor, holat, majburiy maydon — nomi bo'yicha topiladi (kesh bilan)
# ----------------------------------------------------------------------
_cache: dict = {}


def clear_cache() -> None:
    _cache.clear()


async def _find_by_keyword(entity: str, keyword: str, label: str) -> dict:
    data = await api._request("GET", f"/entity/{entity}", params={"limit": 100})
    rows = data.get("rows", [])
    found = [r for r in rows if norm(keyword) in norm(r.get("name"))]
    if len(found) == 1:
        return found[0]
    names = ", ".join(r.get("name", "?") for r in rows) or "—"
    if not found:
        raise ShippingError(f"{label} topilmadi («{keyword}» so'zi bilan). Mavjudlari: {names}")
    raise ShippingError(
        f"{label} bir nechta chiqdi: {', '.join(r.get('name', '?') for r in found)}. "
        f"Aniq ID ni .env ga yozing."
    )


async def get_org(kind: str) -> dict:
    """kind: 'airport' -> HASANOV GOODS, 'other' -> UNIGEL BIZNES. Natija: {name, meta, ...}"""
    key = f"org:{kind}"
    if key in _cache:
        return _cache[key]
    if kind == "airport":
        override, keyword, label = config.ORG_AIRPORT_ID, config.ORG_AIRPORT_KEYWORD, "HASANOV GOODS tashkiloti"
    else:
        override, keyword, label = config.ORG_OTHER_ID, config.ORG_OTHER_KEYWORD, "UNIGEL BIZNES tashkiloti"
    if override:
        org = await api._request("GET", f"/entity/organization/{override}")
    else:
        org = await _find_by_keyword("organization", keyword, label)
    _cache[key] = org
    return org


async def get_store() -> dict:
    if "store" in _cache:
        return _cache["store"]
    if config.SHIP_STORE_ID:
        store = await api._request("GET", f"/entity/store/{config.SHIP_STORE_ID}")
    else:
        store = await _find_by_keyword("store", config.SHIP_STORE_KEYWORD, "Green life ombori")
    _cache["store"] = store
    return store


async def list_demand_states() -> list[dict]:
    """Otgruzka (demand) holatlari: [{name, meta}] (kesh bilan)."""
    if "demand_states" not in _cache:
        data = await api._request("GET", "/entity/demand/metadata")
        _cache["demand_states"] = [{"name": st.get("name", "?"), "meta": st["meta"]}
                                   for st in data.get("states", []) or [] if st.get("meta")]
    return _cache["demand_states"]


async def get_demand_state_meta(state_name: str | None = None) -> dict:
    """Otgruzka holati meta si. state_name berilmasa — standart (config.SHIP_DEMAND_STATE)."""
    wanted = state_name or config.SHIP_DEMAND_STATE
    states = await list_demand_states()
    for st in states:
        if norm(st["name"]) == norm(wanted):
            return st["meta"]
    names = ", ".join(s["name"] for s in states) or "—"
    raise ShippingError(f"Otgruzka holati «{wanted}» topilmadi. Mavjud holatlar: {names}")


async def get_payment_attribute(value: str | None = None) -> dict | None:
    """Otgruzkadagi majburiy «Тип оплаты» maydoni uchun tayyor qiymat (yoki None — maydon yo'q).
    Maydon nomi config.PAYMENT_ATTR_NAME, qiymati value (berilmasa config.PAYMENT_ATTR_VALUE) (draft_store orqali)."""
    wanted = value or config.PAYMENT_ATTR_VALUE
    pay = await draft_store.get_payment_options("demand")
    if not pay or not pay["options"]:
        return None
    opt = next((o for o in pay["options"] if norm(o["name"]) == norm(wanted)), None)
    if opt is None:
        names = ", ".join(o["name"] for o in pay["options"])
        raise ShippingError(
            f"«{config.PAYMENT_ATTR_NAME}» ro'yxatida «{wanted}» topilmadi. "
            f"Mavjudlari: {names}"
        )
    return {"meta": pay["attr_meta"], "value": {"meta": opt["meta"]}}


# ----------------------------------------------------------------------
# Buyurtmani o'qish va tekshirish
# ----------------------------------------------------------------------
async def fetch_order(order_id: str) -> dict:
    return await api._request(
        "GET", f"/entity/customerorder/{order_id}", params={"expand": "agent,state"}
    )


async def fetch_positions(order: dict) -> list[dict]:
    href = (order.get("positions") or {}).get("meta", {}).get("href")
    if not href:
        return []
    rows, off = [], 0
    while True:      # expand faqat limit ≤ 100 da ishlaydi (aks holda nomlar kelmaydi) — 100 tadan sahifalaymiz
        part = (await api._request("GET", href, params={"expand": "assortment", "limit": 100, "offset": off})).get("rows", [])
        rows += part
        if len(part) < 100:
            return rows
        off += 100


def build_positions(rows: list[dict]) -> list[dict]:
    """Buyurtma pozitsiyalarini otgruzka pozitsiyalariga ko'chiradi (narx, QQS, chegirma bilan)."""
    positions = []
    for r in rows:
        qty = r.get("quantity") or 0
        assortment = r.get("assortment") or {}
        if qty <= 0 or not assortment.get("meta"):
            continue
        pos = {"assortment": {"meta": assortment["meta"]}, "quantity": qty}
        for key in ("price", "discount", "vat"):
            if r.get(key) is not None:
                pos[key] = r[key]
        if "vatEnabled" in r:
            pos["vatEnabled"] = r["vatEnabled"]
        positions.append(pos)
    return positions


PROMOTABLE_STATES = ("Новый", "Подтвержден")      # bir tugma bilan otgruzka qilinsa, avtomatik «Собран» ga o'tadi


async def _collect_state_meta() -> dict:
    data = await api._request("GET", "/entity/customerorder/metadata")
    for st in data.get("states", []) or []:
        if norm(st.get("name")) == norm(config.SHIP_TRIGGER_STATE):
            return st["meta"]
    raise ShippingError(f"Buyurtma holati «{config.SHIP_TRIGGER_STATE}» topilmadi.")


async def prepare(order_id: str, promote: bool = False) -> dict:
    """Buyurtmani o'qib, otgruzka uchun kerakli hamma narsani yig'adi.
    promote=True bo'lsa, «Новый»/«Подтвержден» buyurtma avval «Собран» holatiga o'tkaziladi.
    ShippingSkip — bugun hech narsa qilish shart emas; ShippingError — muammo bor."""
    order = await fetch_order(order_id)

    state_name = (order.get("state") or {}).get("name")
    if order.get("demands"):
        raise ShippingSkip("has_demand")
    if norm(state_name) != norm(config.SHIP_TRIGGER_STATE):
        if not (promote and norm(state_name) in {norm(x) for x in PROMOTABLE_STATES}):
            raise ShippingSkip("not_trigger")
        meta = await _collect_state_meta()
        await api._request("PUT", f"/entity/customerorder/{order_id}", json_body={"state": {"meta": meta}})
        order["state"] = {"name": config.SHIP_TRIGGER_STATE, "meta": meta}

    agent = order.get("agent") or {}
    if not agent.get("meta"):
        raise ShippingError("Buyurtmada kontragent ko'rsatilmagan.")

    rows = await fetch_positions(order)
    positions = build_positions(rows)
    if not positions:
        raise ShippingError("Buyurtmada pozitsiyalar yo'q.")

    org = await get_org("airport" if is_airport(agent.get("name")) else "other")
    store = await get_store()
    return {
        "order": order, "agent": agent, "rows": rows, "positions": positions,
        "org": org, "store": store,
    }


EXCEL_ORDER_PREFIXES = ("excel zakaz №", "excel №")     # chain_orders.py / excel_order.py yozadigan zakaz izohi boshi


def is_excel_order(order: dict | None) -> bool:
    """Zakaz Excel fayldan (do'kon zanjiri, masalan «Теген») bot tomonidan ochilganmi — izohi bo'yicha."""
    desc = " ".join(((order or {}).get("description") or "").split()).lower()
    return desc.startswith(EXCEL_ORDER_PREFIXES)


def business_moment(order_moment: str | None, now: datetime | None = None) -> str | None:
    """Otgruzka SANASI zakaz sanasi bo'yicha (Toshkent kuni; zakaz SHIP_CUTOFF_HOUR=19:00 dan keyin tushsa — ertangi kun),
    SOATI esa o'zgarmaydi: otgruzka qilingan paytdagi soat qoladi.
    Kirish/chiqish: MoySklad vaqti (Moskva, UTC+3) "YYYY-MM-DD HH:MM:SS"."""
    try:
        msk = datetime.strptime((order_moment or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    day = msk + timedelta(hours=2)                      # zakaz vaqti, Toshkent
    date = day.date() + (timedelta(days=1) if day.hour >= config.SHIP_CUTOFF_HOUR else timedelta(0))
    now_tash = now or (datetime.utcnow() + timedelta(hours=5))        # hozirgi Toshkent vaqti (soat shu)
    tash = datetime.combine(date, now_tash.time().replace(microsecond=0))
    return (tash - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")


def build_demand_body(ctx: dict, state_meta: dict, payment_attr: dict | None) -> dict:
    order = ctx["order"]
    body = {
        "organization": {"meta": ctx["org"]["meta"]},
        "agent": {"meta": ctx["agent"]["meta"]},
        "store": {"meta": ctx["store"]["meta"]},
        "customerOrder": {"meta": order["meta"]},
        "positions": ctx["positions"],
        "applicable": True,                      # «Проведено» — qoldiqni kamaytiradi
        "state": {"meta": state_meta},           # «Точка»
    }
    if ctx.get("_org_account"):
        body["organizationAccount"] = ctx["_org_account"]
    if payment_attr:
        body["attributes"] = [payment_attr]
    for key in ("vatEnabled", "vatIncluded"):
        if key in order:
            body[key] = order[key]
    return body


# ----------------------------------------------------------------------
# Telegram uchun ko'rinish matni
# ----------------------------------------------------------------------
def format_preview(ctx: dict) -> str:
    esc = html.escape
    order, rows = ctx["order"], ctx["rows"]
    lines = [
        f"📦 <b>Buyurtma №{esc(str(order.get('name', '?')))}</b> — <b>{esc(config.SHIP_TRIGGER_STATE)}</b>",
        f"👤 Kontragent: <b>{esc(ctx['agent'].get('name', '?'))}</b>",
        f"🏢 Tashkilot: <b>{esc(ctx['org'].get('name', '?'))}</b>",
        f"🏬 Ombor: <b>{esc(ctx['store'].get('name', '?'))}</b>",
        "",
        "🛒 <b>Mahsulotlar:</b>",
    ]
    total = 0.0
    shown = 0
    for r in rows:
        qty = r.get("quantity") or 0
        if qty <= 0:
            continue
        price = (r.get("price") or 0) / 100
        discount = r.get("discount") or 0
        summ = qty * price * (1 - discount / 100)
        total += summ
        shown += 1
        if shown <= 40:
            name = (r.get("assortment") or {}).get("name", "?")
            qty_s = f"{qty:g}"
            price_s = f" × {fmt_money(price)} = {fmt_money(summ)}" if price else ""
            lines.append(f"  {shown}. {esc(name)} — {qty_s}{price_s}")
    if shown > 40:
        lines.append(f"  … va yana {shown - 40} ta pozitsiya")
    if total:
        lines += ["", f"💰 <b>Jami: {fmt_money(total)} so'm</b>"]

    comment = (order.get("description") or "").strip()
    if comment:
        lines += [
            "",
            "📝 <b>Buyurtma izohi:</b>",
            esc(comment[:1000]),
            "<i>🤖 Izohdagi mahsulotlar otgruzka paytida avtomatik qo'shiladi (aniq topilganlari).</i>" if config.COMMENT_ITEMS
            else "<i>⚠️ Izohda qo'shimcha zakaz bo'lishi mumkin — tekshiring.</i>",
        ]
    lines += ["", f"Otgruzka qilinsa, holati «{esc(config.SHIP_DEMAND_STATE)}» bo'ladi."]
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Asosiy amallar
# ----------------------------------------------------------------------
async def check_order(order_id: str) -> str | None:
    """Webhook kelganda chaqiriladi.
    Adminga so'rash kerak bo'lsa — ko'rinish matnini qaytaradi, aks holda None."""
    try:
        ctx = await prepare(order_id)
    except ShippingSkip as skip:
        if skip.reason == "not_trigger":
            database.ship_forget(order_id)   # Собран dan chiqdi — keyingi safar yana so'raladi
        return None
    if not database.ship_claim(order_id, str(ctx["order"].get("name", ""))):
        return None                          # bu buyurtma uchun xabar allaqachon yuborilgan
    return format_preview(ctx)


async def apply_comment_items(ctx: dict) -> list[str]:
    """Zakaz izohidagi mahsulotlarni (AI tahlili) otgruzka pozitsiyalariga qo'shadi. Qaytaradi: adminga xabar qatorlari.
    Izoh tahlili xato bersa ham otgruzka to'xtamaydi (faqat log)."""
    if not config.COMMENT_ITEMS:
        return []
    comment = (ctx["order"].get("description") or "").strip()
    if not comment:
        return []
    try:
        import comment_ai
        items = await comment_ai.extract(comment)
        if not items:
            return []
        price_type = ((ctx.get("agent") or {}).get("priceType") or {}).get("name")
        store_href = ((ctx.get("store") or {}).get("meta") or {}).get("href", "")
        res = await comment_ai.resolve(items, ctx.get("rows") or [], price_type, _id_from_href(store_href) if store_href else None)
    except Exception:
        logger.exception("Zakaz izohini tahlil qilib bo'lmadi (otgruzka davom etadi)")
        return []
    ctx["_base_positions"] = list(ctx["positions"])        # MoySklad izoh mahsulotini rad etsa — shularsiz qayta urinamiz
    ctx["positions"] = list(ctx["positions"]) + res["positions"]
    return [f"✅ Qo'shildi: {x}" for x in res["added"]] + [f"⚠️ Qo'shilmadi: {x}" for x in res["skipped"]]


def _is_name_conflict(e: Exception) -> bool:
    """MoySklad 412: «нарушено ограничение уникальности параметра 'name'» — hujjat raqami allaqachon bor."""
    msg = str(e).lower()
    return "412" in msg and "'name'" in msg and ("уникальн" in msg or "unique" in msg)


async def _next_demand_numbers() -> list[str]:
    """Eng katta raqamli otgruzka nomidan keyingi bo'sh raqamlar (xuddi shu uzunlikda, bosh nollar saqlanadi)."""
    names: list[str] = []
    for order in ("moment,desc", "name,desc"):
        data = await api._request("GET", "/entity/demand", params={"order": order, "limit": 100})
        names += [str(r.get("name") or "") for r in data.get("rows", [])]
    nums = [(int(re.sub(r"\D", "", n)), n) for n in names if re.fullmatch(r"\D*\d+\D*", n)]
    if not nums:
        raise ShippingError("Otgruzka raqamini avtomatik tanlab bo'lmadi — MoySklad'da raqamlashni tekshiring.")
    top, top_name = max(nums)
    width = len(re.sub(r"\D", "", top_name))
    return [str(top + i).zfill(width) for i in range(1, 4)]


async def post_demand(body: dict) -> dict:
    """Otgruzkani yaratadi. MoySklad raqam to'qnashuvi (412 name) bersa — bo'sh raqamni o'zi topib qayta uriniladi."""
    try:
        return await api._request("POST", "/entity/demand", json_body=body)
    except api.MoySkladError as e:
        if not _is_name_conflict(e):
            raise
        logger.warning("Otgruzka raqami band (412), bo'sh raqam qidirilmoqda: %s", e)
        first = e
    last: Exception = first
    for number in await _next_demand_numbers():
        try:
            demand = await api._request("POST", "/entity/demand", json_body={**body, "name": number})
            logger.info("Otgruzka bo'sh raqam bilan yaratildi: %s", number)
            return demand
        except api.MoySkladError as e:
            if not _is_name_conflict(e):
                raise
            last = e
    raise last



def _is_concurrency(e: Exception) -> bool:
    """MoySklad 412/1065: «объект уже изменен/удален в параллельном запросе» — qayta urinsa o'tadi."""
    t = str(e)
    return "1065" in t or "параллельном" in t


def _org_name_of(created: dict, dctx: dict, ctx: dict) -> str:
    """Hujjat haqiqatda qaysi tashkilot nomidan yaratilgan (zaxira holatida — zakaz tashkiloti)."""
    href = ((created.get("organization") or {}).get("meta") or {}).get("href")
    for org in (dctx["org"], ctx["org"]):
        if href and org["meta"]["href"] == href:
            return org.get("name", "?")
    return dctx["org"].get("name", "?") if not href else ctx["org"].get("name", "?")

async def create_shipment(order_id: str, store_id: str | None = None,
                          state_name: str | None = None, promote: bool = False,
                          moment: str | None = None, exact: bool = False, org: dict | None = None) -> dict:
    """Admin ✅ bosganda: buyurtmani qayta o'qiydi (o'zgargan bo'lishi mumkin) va otgruzka yaratadi.
    store_id / state_name — standart ombor / otgruzka holatini almashtirish (ilovadan tanlanganda).
    promote=True — «Новый» buyurtma ham to'g'ridan-to'g'ri otgruzka qilinadi (avval «Собран» bo'ladi).
    exact=True — miqdorlar aynan zakazdagidek qoladi (standartga yaxlitlash va izohni AI bilan tahlil qilish o'chiriladi: Excel zakaz uchun).
    org — tashkilotni majburan almashtirish (Excel'dagi «Поставщик» bo'yicha tanlangan)."""
    ctx = await prepare(order_id, promote=promote)
    if org:
        ctx["org"] = org
    if store_id:
        stores = await draft_store.get_catalog("store")
        st = next((x for x in stores if x["id"] == store_id), None)
        if st is None:
            raise ShippingError("Tanlangan ombor topilmadi.")
        ctx["store"] = {"name": st["name"], "meta": api.make_meta("store", store_id)["meta"]}
    adjustments = [] if exact else await apply_standards(ctx)
    notes = [] if exact else await apply_comment_items(ctx)
    pay_name = None
    if is_excel_order(ctx["order"]):            # Excel (zanjir) zakazi: «Договор» + «Перечисление» (tochkalardagi «Точка» emas)
        state_name = state_name or config.CHAIN_DEMAND_STATE or None
        pay_name = config.CHAIN_PAYMENT or None
    state_meta = await get_demand_state_meta(state_name)
    payment_attr = await (get_payment_attribute(pay_name) if pay_name else get_payment_attribute())
    long_pos: list[dict] = []
    if not exact and await _split_applies(ctx):
        ctx["positions"], long_pos = await split_long_positions(ctx)
        if long_pos and "_base_positions" in ctx:          # izoh fallback'i faqat oddiy nakladnoy qatorlari bilan ishlasin
            ctx["_base_positions"] = [p for p in ctx["_base_positions"] if not any(p is q for q in long_pos)]
    docs = []                                              # [(ctx, state, moment, izoh, long_shelf)] — ketma-ket yaratiladi
    if ctx.get("positions") or not long_pos:           # ajratish bo'lmasa — avvalgidek bitta hujjat
        docs.append((ctx, state_meta, moment or business_moment(ctx["order"].get("moment")), "", False))    # qo'lda tanlangan bo'lmasa — zakaz sanasi qoidasi
    if long_pos:
        long_state = await get_demand_state_meta(config.LONG_SHELF_STATE)
        groups, warn = await long_org_groups(ctx, long_pos)        # yogurt -> Hasanov Goods, птичье молоко -> Unigel Biznes
        if warn:
            notes = notes + [warn]
        for target, gpos in groups:
            dctx = {**ctx, "positions": gpos}
            if target and target[0]["meta"]["href"] != ctx["org"]["meta"]["href"]:
                dctx["org"], dctx["_org_account"] = target[0], target[1]
            docs.append((dctx, long_state, moment or business_moment(_now_msk_str()), None, True))   # izohga hech narsa yozilmaydi   # sana — otgruzka kuni
    created: list[dict] = []
    for dctx, st, mom, desc, is_long in docs:
        body = build_demand_body(dctx, st, payment_attr)
        if mom:
            body["moment"] = mom
        if desc:
            body["description"] = desc
        logger.info("Otgruzka yaratilmoqda: buyurtma %s%s", ctx["order"].get("name"), " (6 oylik)" if is_long else "")
        try:
            try:
                for attempt in range(4):                            # 412/1065 parallel xato — xuddi shu hujjat bilan qayta
                    try:
                        created.append(await post_demand(body))
                        break
                    except api.MoySkladError as e0:
                        if not _is_concurrency(e0) or attempt == 3:
                            raise
                        logger.warning("MoySklad parallel so'rov xatosi (%d), qayta urinamiz: %s", attempt + 1, e0)
                        await asyncio.sleep(2 * (attempt + 1))
            except api.MoySkladError as e:
                if is_long and dctx["org"] is not ctx["org"]:
                    # boshqa tashkilot nomidan rad etildi — zakaz tashkiloti bilan qayta urinamiz (otgruzka to'xtab qolmasin)
                    logger.warning("6 oylik nakladnoy %s nomidan rad etildi (%s), zakaz tashkiloti bilan", dctx["org"].get("name"), e)
                    body["organization"] = {"meta": ctx["org"]["meta"]}
                    body.pop("organizationAccount", None)
                    c = await post_demand(body)
                    c.setdefault("organization", body["organization"])        # izohda haqiqiy tashkilot ko'rinsin
                    created.append(c)
                    notes = notes + [f"⚠️ Alohida nakladnoy {dctx['org'].get('name', '?')} nomidan yaratilmadi ({e}) — zakaz tashkiloti qoldi"]
                    continue
                base = dctx.get("_base_positions")
                if is_long or base is None or len(dctx["positions"]) == len(base):
                    raise
                # izohdan qo'shilgan mahsulot (masalan skladda yetmaydi va minus taqiqlangan) tufayli rad etildi — asosiy otgruzkani saqlab qolamiz
                logger.warning("Otgruzka izoh mahsulotlari bilan rad etildi (%s), ularsiz qayta urinilmoqda", e)
                body["positions"] = base
                created.append(await post_demand(body))
                notes = [n for n in notes if not n.startswith("✅")] + [f"⚠️ Izoh mahsulotlari qo'shilmadi — MoySklad rad etdi: {e}"]
        except api.MoySkladError as e:
            if not created:
                raise
            await _rollback(created, e)                    # ikkinchi hujjat yaratilmadi — birinchisini ham o'chiramiz (qayta urinish toza bo'lsin)
    demand = created[0]
    demand["_state"] = state_name or config.SHIP_DEMAND_STATE
    longs = [(c, d[0]) for c, d in zip(created, docs) if d[4]]
    desc_l = ", ".join(f"{c.get('name', '?')} ({_org_name_of(c, dc, ctx)})" for c, dc in longs)
    if longs and not docs[0][4]:
        notes = notes + [f"📦 Птичье молоко / Пробиотик alohida nakladnoyda: {desc_l} («{config.LONG_SHELF_STATE}»)"]
        demand["_long"] = {"id": longs[0][0].get("id"), "name": longs[0][0].get("name")}
    elif long_pos:
        notes = notes + [f"📦 Faqat Птичье молоко / Пробиотик: nakladnoy «{config.LONG_SHELF_STATE}» holatida, sana — otgruzka kuni: {desc_l}"]
    if notes:
        demand["_notes"] = notes
        logger.info("Izoh bo'yicha (%s): %s", ctx["order"].get("name"), "; ".join(notes))
    if adjustments:
        demand["_adjustments"] = adjustments
        logger.info("Standartga yaxlitlandi (%s): %s", ctx["order"].get("name"), "; ".join(adjustments))
    return demand


def _now_msk_str() -> str:
    return (datetime.utcnow() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")


def is_long_shelf(name: str | None) -> bool:
    n = norm(name)
    return bool(n) and any(norm(k) in n for k in config.LONG_SHELF_KEYWORDS)


def is_long_shelf_exempt(agent: dict | None) -> bool:
    """Tochka LONG_SHELF_EXEMPT ro'yxatida (nomi yoki id bo'yicha) — Птичье молоко / Пробиотик qoidasi qo'llanmaydi."""
    agent = agent or {}
    aid = agent.get("id") or _id_from_href(((agent.get("meta") or {}).get("href") or ""))
    name = norm(agent.get("name"))
    for x in config.LONG_SHELF_EXEMPT:
        if (aid and x == aid) or (name and norm(x) == name):
            return True
    return False


async def _split_applies(ctx: dict) -> bool:
    """Qoida faqat «свои» guruhidagi tochkalar uchun (LONG_SHELF_EXEMPT dagilardan tashqari)."""
    if not config.LONG_SHELF_SPLIT or not config.LONG_SHELF_KEYWORDS:
        return False
    if is_long_shelf_exempt(ctx.get("agent")):
        return False
    href = ((ctx.get("agent") or {}).get("meta") or {}).get("href", "")
    return await is_auto_agent_any(_id_from_href(href))


async def split_long_positions(ctx: dict) -> tuple[list[dict], list[dict]]:
    """ctx["positions"] ni (oddiy, 6 oylik) ga bo'ladi. Nom — zakaz qatoridan, topilmasa MoySklad'dan (izohdan qo'shilganlar uchun)."""
    names = {((r.get("assortment") or {}).get("meta") or {}).get("href"): (r.get("assortment") or {}).get("name")
             for r in ctx.get("rows") or []}
    rest, long_pos = [], []
    cache = ctx.setdefault("_pos_names", {})
    for pos in ctx["positions"]:
        href = (pos.get("assortment", {}).get("meta") or {}).get("href")
        name = names.get(href)
        if not name and href:
            try:
                name = (await api._request("GET", href)).get("name")
            except api.MoySkladError:
                name = None
        cache[href] = name
        (long_pos if is_long_shelf(name) else rest).append(pos)
    return rest, long_pos


async def long_org_groups(ctx: dict, long_pos: list[dict]) -> tuple[list[tuple], str | None]:
    """6 oylik qatorlarni tovariga qarab tashkilot bo'yicha guruhlaydi (config.LONG_SHELF_ORGS, qoidalar resplit.py da).
    [((tashkilot, hisob)|None, qatorlar)], ogohlantirish. Tashkilot topilmasa — bitta guruh, zakaz tashkiloti."""
    import resplit                                         # resplit autoship'ni import qiladi — shu yerda, aylana bo'lmasin
    if not config.LONG_SHELF_ORGS:
        return [(None, long_pos)], None
    try:
        rctx = await resplit.make_ctx()
    except (resplit.ResplitError, api.MoySkladError) as e:
        logger.warning("6 oylik tovar tashkiloti aniqlanmadi: %s", e)
        return [(None, long_pos)], f"⚠️ Птичье молоко / Пробиотик tashkiloti aniqlanmadi — zakaz tashkiloti qoldi ({e})"
    names = ctx.get("_pos_names") or {}
    out: dict[str, list] = {}
    tgt: dict[str, tuple | None] = {}
    for pos in long_pos:
        t = rctx.target_of(names.get((pos.get("assortment", {}).get("meta") or {}).get("href")))
        key = t[0]["meta"]["href"] if t else ""
        out.setdefault(key, []).append(pos)
        tgt[key] = t
    order = [o["meta"]["href"] for _, o, _ in rctx.targets] + [""]
    return [(tgt[k], out[k]) for k in sorted(out, key=order.index)], None


async def _rollback(created: list[dict], err: Exception) -> None:
    deleted = []
    for d in created:
        try:
            await api._request("DELETE", f"/entity/demand/{d['id']}")
            deleted.append(d.get("name", "?"))
        except api.MoySkladError:
            logger.exception("Otgruzkani o'chirib bo'lmadi: %s", d.get("name"))
    left = [d.get("name", "?") for d in created if d.get("name", "?") not in deleted]
    if left:
        raise ShippingError(f"Птичье молоко / Пробиотик nakladnoyi yaratilmadi ({err}). Asosiy nakladnoy {', '.join(left)} yaratilgan va o'chirilmadi — "
                            f"MoySklad'da uni qo'lda o'chirib, qayta urinib ko'ring.")
    raise ShippingError(f"Птичье молоко / Пробиотик nakladnoyi yaratilmadi ({err}). Hech narsa yaratilmadi — qayta urinib ko'ring.")


async def mark_order_done(order_id: str) -> bool:
    """Otgruzka yaratilgach zakaz holatini ORDER_DONE_STATE («Доставлен») ga o'tkazadi.
    Xato bo'lsa otgruzkaga ta'sir qilmaydi (faqat log) — otgruzka allaqachon yaratilgan."""
    if not config.ORDER_DONE_STATE:
        return False
    try:
        href = await _order_state_href(config.ORDER_DONE_STATE)
        await api._request("PUT", f"/entity/customerorder/{order_id}",
                           json_body={"state": {"meta": {"href": href, "type": "state", "mediaType": "application/json"}}})
        return True
    except Exception as e:
        logger.warning("Zakaz %s holatini «%s» ga o'tkazib bo'lmadi: %s", order_id, config.ORDER_DONE_STATE, e)
        return False


async def _uom_name(assortment: dict) -> str:
    href = ((assortment.get("uom") or {}).get("meta") or {}).get("href", "")
    if not href:
        return ""
    import abarot
    return (await abarot._uoms()).get(_id_from_href(href), "")


async def apply_standards(ctx: dict) -> list[str]:
    """«свои» tochkasi zakazidagi miqdorlarni standart qadamga yaxlitlaydi (ctx["positions"] yangilanadi).
    Qaytaradi: o'zgarishlar ro'yxati, masalan «Смесь: 7 → 5»."""
    if not config.STANDARDS:
        return []
    if not config.STANDARDS_ALL and not await is_auto_agent_any(_id_from_href(((ctx.get("agent") or {}).get("meta") or {}).get("href", ""))):
        return []
    import standards
    changes: list[str] = []
    rows = []
    for r in ctx.get("rows") or []:
        a = r.get("assortment") or {}
        qty = r.get("quantity") or 0
        if qty > 0 and a.get("meta"):
            name = a.get("name")
            if not name:                           # expand ishlamagan bo'lsa — nomni alohida olamiz
                try:
                    a = await api._request("GET", a["meta"]["href"])
                    name = a.get("name")
                except Exception:
                    name = None
            new, changed = standards.adjust(name, qty, await _uom_name(a))
            if changed:
                changes.append(f"{name}: {qty:g} → {new:g}")
                r = {**r, "quantity": new}
        rows.append(r)
    if changes:
        ctx["positions"] = build_positions(rows)
    return changes


async def is_auto_agent_any(agent_id: str | None) -> bool:
    """«свои» guruhidami (AUTO_SHIP yoqilgan-yoqilmaganidan qat'iy nazar)."""
    if not agent_id:
        return False
    import abarot
    try:
        return agent_id in await abarot.group_agent_ids()
    except Exception as e:
        logger.warning("Standart: guruhni aniqlab bo'lmadi: %s", e)
        return False


# ----------------------------------------------------------------------
# Mini ilova (Telegram Mini App) uchun
# ----------------------------------------------------------------------
async def _order_state_href(state_name: str | None = None) -> str:
    state_name = state_name or config.SHIP_TRIGGER_STATE
    key = "order_state" if state_name == config.SHIP_TRIGGER_STATE else f"order_state:{state_name}"
    if key in _cache:
        return _cache[key]
    data = await api._request("GET", "/entity/customerorder/metadata")
    for st in data.get("states", []) or []:
        if norm(st.get("name")) == norm(state_name):
            _cache[key] = st["meta"]["href"]
            return _cache[key]
    raise ShippingError(f"Buyurtma holati «{state_name}» topilmadi.")


async def _list_orders_in_state(state_name: str, limit: int) -> list[dict]:
    href = await _order_state_href(state_name)
    data = await api._request(
        "GET", "/entity/customerorder",
        params={"filter": f"state={href}", "expand": "agent", "order": "moment,desc", "limit": limit},
    )
    out = []
    for o in data.get("rows", []):
        if o.get("demands"):
            continue
        agent = (o.get("agent") or {}).get("name", "?")
        out.append({
            "id": o.get("id") or _id_from_href(o["meta"]["href"]),
            "name": o.get("name", "?"),
            "agent": agent,
            "state": state_name,
            "sum": (o.get("sum") or 0) / 100,
            "moment": (o.get("moment") or "")[:16],
            "positions": ((o.get("positions") or {}).get("meta") or {}).get("size", 0),
            "comment": (o.get("description") or "").strip()[:200],
            "airport": is_airport(agent),
        })
    return out


async def list_ship_orders(limit: int = 50) -> list[dict]:
    """«Собран» holatidagi, hali otgruzkasi yo'q buyurtmalar (yangilari birinchi)."""
    return await _list_orders_in_state(config.SHIP_TRIGGER_STATE, limit)


NEW_STATE = "Новый"


async def list_new_orders(limit: int = 50) -> list[dict]:
    """«Новый» holatidagi (yangi tushgan, hali ko'rilmagan) buyurtmalar (yangilari birinchi)."""
    return await _list_orders_in_state(NEW_STATE, limit)


def created_epoch(created: str | None) -> float | None:
    """MoySklad `created` maydoni ("2026-11-24 09:48:12.345", Moskva vaqti) -> UNIX vaqt."""
    from datetime import datetime, timedelta, timezone
    try:
        dt = datetime.strptime((created or "")[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone(timedelta(hours=3))).timestamp()


async def recent_created_orders(limit: int = 15) -> list[dict]:
    """Eng oxirgi yaratilgan buyurtmalar (webhook kelmay qolsa, zaxira tekshiruv uchun)."""
    data = await api._request("GET", "/entity/customerorder",
                              params={"order": "created,desc", "limit": limit})
    return [{"id": o.get("id") or _id_from_href(o["meta"]["href"]),
             "created": created_epoch(o.get("created")),
             "agent_id": _id_from_href(((o.get("agent") or {}).get("meta") or {}).get("href", ""))} for o in data.get("rows", [])]


async def format_new_order(order_id: str) -> str:
    """Yangi buyurtma haqida adminga yuboriladigan qisqa xabar matni."""
    esc = html.escape
    order = await fetch_order(order_id)
    rows = await fetch_positions(order)
    items = [r for r in rows if (r.get("quantity") or 0) > 0]
    lines = [
        f"🆕 <b>Yangi zakaz №{esc(str(order.get('name', '?')))}</b>",
        f"👤 Kontragent: <b>{esc((order.get('agent') or {}).get('name', '?'))}</b>",
    ]
    state = (order.get("state") or {}).get("name")
    if state:
        lines.append(f"📌 Holati: {esc(state)}")
    lines.append(f"🛒 Pozitsiyalar: {len(items)} ta")
    for i, r in enumerate(items[:15], 1):
        name = (r.get("assortment") or {}).get("name", "?")
        lines.append(f"  {i}. {esc(name)} — {r.get('quantity'):g}")
    if len(items) > 15:
        lines.append(f"  … va yana {len(items) - 15} ta")
    total = (order.get("sum") or 0) / 100
    if total:
        lines.append(f"💰 Jami: <b>{fmt_money(total)}</b>")
    if order.get("description"):
        lines.append(f"💬 Izoh: {esc(str(order['description']))[:300]}")
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Avtomatik otgruzka («свои» tochkalari)
# ----------------------------------------------------------------------
async def is_auto_agent(agent_id: str | None) -> bool:
    if not config.AUTO_SHIP or not agent_id:
        return False
    import abarot
    try:
        return agent_id in await abarot.group_agent_ids()
    except Exception as e:
        logger.warning("Avto-otgruzka: guruhni aniqlab bo'lmadi: %s", e)
        return False


def _ship_at() -> tuple[int, int] | None:
    try:
        h, m = config.AUTO_SHIP_AT.split(":")
        return int(h), int(m)
    except (ValueError, AttributeError):
        return None


def scheduled_ship_time(created: float) -> float:
    """Zakaz qachon avtomatik otgruzka bo'lishi (epoch): AUTO_SHIP_AT (06:30 Toshkent) dan OLDIN tushgan zakaz — shu kuni 06:30 da,
    keyin tushgan — tushganidan AUTO_SHIP_DELAY_MIN daqiqadan keyin."""
    at = _ship_at()
    if at:
        tash = datetime.utcfromtimestamp(created) + timedelta(hours=5)
        if (tash.hour, tash.minute) < at:
            sched = tash.replace(hour=at[0], minute=at[1], second=0, microsecond=0) - timedelta(hours=5)
            return sched.replace(tzinfo=timezone.utc).timestamp()
    return created + config.AUTO_SHIP_DELAY_MIN * 60


def auto_ship_eta_text(created: float) -> str:
    """Telegram xabari uchun: «06:30 da» yoki «2 daqiqadan keyin»."""
    at = _ship_at()
    if at and scheduled_ship_time(created) > created + config.AUTO_SHIP_DELAY_MIN * 60 + 1:
        return f"{at[0]:02d}:{at[1]:02d} da"
    return f"{config.AUTO_SHIP_DELAY_MIN:g} daqiqadan keyin"


async def auto_ship_due(now: float | None = None) -> list[dict]:
    """Avtomatik otgruzka qilinishi kerak zakazlar: «свои» guruhi, kamida AUTO_SHIP_DELAY_MIN daqiqa oldin yaratilgan,
    oynadan (AUTO_SHIP_WINDOW_H) eski emas, hali bazada belgisi yo'q."""
    now = now or time.time()
    out = []
    for o in await recent_created_orders(limit=40):
        created = o.get("created")
        if created is None or now < scheduled_ship_time(created) or now - created > config.AUTO_SHIP_WINDOW_H * 3600:
            continue
        if database.ship_get(o["id"]) is not None:
            continue                                # allaqachon otgruzka / rad / to'xtatilgan / xato
        if await is_auto_agent(o.get("agent_id")):
            out.append(o)
    return out


async def auto_ship_one(order_id: str) -> dict | None:
    """Bitta zakazni otgruzka qiladi. Muvaffaqiyatda demand, o'tkazib yuborilsa None; xatoda ShippingError/MoySkladError."""
    async with order_lock(order_id):
        if not database.ship_claim(order_id):
            return None                              # parallel jarayon/admin allaqachon band qilgan
        try:
            demand = await create_shipment(order_id, promote=True)
        except ShippingSkip:
            database.ship_set_status(order_id, "skipped")
            return None
        except Exception:
            database.ship_set_status(order_id, "error")
            raise
        database.ship_set_status(order_id, "done", demand.get("name", "?"))
        return demand


# ----------------------------------------------------------------------
# «Только касса» zakazlari (otgruzka kerak emas)
# ----------------------------------------------------------------------
def _cash_key(name: str | None) -> str:
    return re.sub(r"[^\w\s]", "", norm(name)).strip()


async def is_cash_only(order_id: str) -> bool:
    """Zakazda kamida bitta pozitsiya bor va hammasi CASH_PRODUCTS (Только Касса / Мешок для инкассации) dan bo'lsa — True."""
    if not config.CASH_STATE or not config.CASH_PRODUCTS:
        return False
    order = await fetch_order(order_id)
    href = (order.get("positions") or {}).get("meta", {}).get("href")
    if not href:
        return False
    rows = (await api._request("GET", href, params={"expand": "assortment", "limit": 100})).get("rows", [])
    names = [_cash_key((r.get("assortment") or {}).get("name")) for r in rows if (r.get("quantity") or 0) > 0]
    cash = {_cash_key(x) for x in config.CASH_PRODUCTS}
    return bool(names) and all(n in cash for n in names)


async def set_cash_state(order_id: str) -> None:
    href = await _order_state_href(config.CASH_STATE)
    await api._request("PUT", f"/entity/customerorder/{order_id}", json_body={"state": {"meta": {"href": href, "type": "state", "mediaType": "application/json"}}})


async def shipment_summary(order_id: str, limit: int = 25) -> tuple[str, str] | None:
    """Zakazga bog'langan otgruzka mazmuni Telegram uchun: (otgruzka raqami, HTML matn). Otgruzka yo'q bo'lsa None.
    Standartga yaxlitlangan yoki ilovada o'zgartirilgan miqdorlar ham haqiqiy holatida ko'rinadi."""
    order = await fetch_order(order_id)
    demands = order.get("demands") or []
    if not demands:
        return None
    did = _id_from_href(demands[0]["meta"]["href"])
    demand = await api._request("GET", f"/entity/demand/{did}")
    rows = (await api._request("GET", f"/entity/demand/{did}/positions",
                               params={"expand": "assortment", "limit": 100})).get("rows", [])
    lines, total = [], 0.0
    for r in rows:
        qty = r.get("quantity") or 0
        if qty <= 0:
            continue
        price = (r.get("price") or 0) / 100
        total += qty * price * (1 - (r.get("discount") or 0) / 100)
        lines.append(f"• {html.escape((r.get('assortment') or {}).get('name', '?'))} — <b>{qty:g}</b> × {price:,.0f}".replace(",", " "))
    more = f"\n… yana {len(lines) - limit} ta" if len(lines) > limit else ""
    text = "\n".join(lines[:limit]) + more + f"\n<b>Jami: {total:,.0f} so'm</b>".replace(",", " ")
    return demand.get("name", "?"), text


_last_deliver = 0.0


async def collected_without_demand(days: float = 2, limit: int = 100) -> list[dict]:
    """So'nggi `days` kunda yaratilgan, «Собран» holatida turgan, lekin otgruzkasi yo'q zakazlar (eng yangisi birinchi).
    Qaytaradi: [{id, name, agent, moment, sum}] — /otgruzka_qayta ro'yxati uchun (sum so'mda)."""
    src = await _order_state_href(config.SHIP_TRIGGER_STATE)
    since_msk = (datetime.utcnow() + timedelta(hours=3) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    data = await api._request("GET", "/entity/customerorder",
                              params={"filter": f"state={src};moment>={since_msk}", "limit": limit,
                                      "order": "moment,desc", "expand": "agent"})
    out = []
    for o in data.get("rows", []):
        if o.get("demands"):
            continue
        out.append({"id": o.get("id") or _id_from_href(o["meta"]["href"]), "name": str(o.get("name", "")),
                    "agent": str((o.get("agent") or {}).get("name", "")), "moment": str(o.get("moment", ""))[:16],
                    "sum": (o.get("sum") or 0) / 100})
    return out


async def deliver_due(now: float | None = None, force: bool = False) -> int:
    """Kuniga DELIVER_HOUR (Toshkent, 18:00) dan keyin: otgruzka qilingan, lekin hali «Собран» turgan zakazlarni «Доставлен» ga o'tkazadi.
    «Собран» holati kun davomida boshqa jarayonlar uchun kerak, shuning uchun darrov o'zgartirilmaydi.
    Qaytaradi: o'tkazilgan zakazlar soni. 5 daqiqada bir martadan ko'p so'rov yubormaydi."""
    global _last_deliver
    if not config.ORDER_DONE_STATE:
        return 0
    now = now if now is not None else time.time()
    tash = datetime.utcfromtimestamp(now) + timedelta(hours=5)
    if tash.hour < config.DELIVER_HOUR:
        return 0
    # Biznes-kun chegarasi: bugungi SHIP_CUTOFF_HOUR (19:00) dan KEYIN tushgan zakazlar ertangi kunniki — ular ertangi 18:00 gacha «Собран» da turadi
    cutoff_msk = tash.replace(hour=config.SHIP_CUTOFF_HOUR, minute=0, second=0, microsecond=0) - timedelta(hours=2)
    if not force and now - _last_deliver < 300:
        return 0
    _last_deliver = now
    src = await _order_state_href(config.SHIP_TRIGGER_STATE)
    data = await api._request("GET", "/entity/customerorder", params={"filter": f"state={src}", "limit": 100})
    n = 0
    for o in data.get("rows", []):
        if not o.get("demands"):
            continue                                  # otgruzka qilinmagan — tegmaymiz
        try:
            if datetime.strptime((o.get("moment") or "")[:19], "%Y-%m-%d %H:%M:%S") >= cutoff_msk:
                continue                              # keyingi biznes-kun zakazi
        except ValueError:
            pass
        oid = o.get("id") or _id_from_href(o["meta"]["href"])
        if await mark_order_done(oid):
            n += 1
    if n:
        logger.info("%d ta zakaz «%s» ga o'tkazildi", n, config.ORDER_DONE_STATE)
    return n
