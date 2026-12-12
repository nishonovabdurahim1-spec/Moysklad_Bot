"""
draft_store.py — hujjat qoralamalarini vaqtincha saqlash va parserdan kelgan
ma'lumotni MoySklad obyektlariga moslashtirish.

Bu router emas — faqat yordamchi mantiq. zakaz.py, manual.py va chooser.py ishlatadi.
"""
import asyncio
import logging
import time
import uuid

from config import DEFAULT_ORGANIZATION_ID, DEFAULT_STORE_ID, PAYMENT_ATTR_NAME
from database import get_user_settings, set_user_setting
from moysklad_api import (
    MoySkladError, MoySkladNotFound, entity_id, get_product_price,
    list_attributes, list_custom_entity_values, list_organizations, list_stores,
    search_counterparty, search_products,
)

logger = logging.getLogger(__name__)

# Qoralamalar xotirada saqlanadi: {draft_id: draft_dict}
# (oddiy bot uchun yetarli; ko'p instansli bo'lsa Redis/DB ga ko'chiriladi)
_drafts: dict[str, dict] = {}
_DRAFT_TTL = 6 * 3600      # eski qoralamalar 6 soatdan keyin tozalanadi
_CATALOG_TTL = 900         # tashkilot/ombor/to'lov turlari keshi, soniya (kamdan-kam o'zgaradi)
_NEGATIVE_TTL = 120        # spravochnik topilmasa, shuncha soniya qayta so'ralmaydi


# ----------------------------------------------------------------------
# Qoralamalar
# ----------------------------------------------------------------------
def _purge_old() -> None:
    cutoff = time.time() - _DRAFT_TTL
    for did in [k for k, d in _drafts.items() if d["created"] < cutoff]:
        del _drafts[did]


def create_draft(direction: str) -> tuple[str, dict]:
    """Yangi bo'sh qoralama yaratadi va uning ID sini qaytaradi."""
    _purge_old()
    draft_id = uuid.uuid4().hex[:8]
    draft = {
        "id": draft_id,
        "created": time.time(),
        "busy": False,                 # hujjat yaratilayotganda True (ikki marta bosishdan himoya)
        "direction": direction,        # supply | demand | loss
        "counterparty_name": None,
        "counterparty_id": None,
        "organization_id": None,
        "organization_name": None,
        "store_id": None,
        "store_name": None,
        "user_id": None,
        "payment_attr": None,          # "Тип оплаты" maydonining meta si (bo'lsa)
        "payment_required": False,
        "payment_id": None,
        "payment_name": None,
        "payment_meta": None,
        "items": [],                   # [{name, quantity, unit, price, product_id, matched}]
        "comment": "",
        "unresolved": [],              # aniqlanmagan mahsulotlar ro'yxati
    }
    _drafts[draft_id] = draft
    return draft_id, draft


def get_draft(draft_id: str) -> dict | None:
    return _drafts.get(draft_id)


def delete_draft(draft_id: str) -> None:
    _drafts.pop(draft_id, None)


# ----------------------------------------------------------------------
# Tashkilot / ombor katalogi (qisqa muddatli kesh) va tanlash
# ----------------------------------------------------------------------
_catalog: dict[str, tuple[float, list[dict]]] = {}
_pay_cache: dict[str, tuple[float, dict | None]] = {}
_inflight: dict[tuple, asyncio.Future] = {}


def clear_caches() -> None:
    _catalog.clear()
    _pay_cache.clear()
    _inflight.clear()


async def _once(key: tuple, factory):
    """Bir xil ma'lumotni bir vaqtda so'rayotganlar bitta MoySklad so'rovidan foydalanadi
    (masalan, ilova ochilishi bilan kesh isitish bir paytda kelsa, ikki marta so'ralmaydi)."""
    fut = _inflight.get(key)
    if fut is None or fut.get_loop() is not asyncio.get_running_loop():
        fut = asyncio.ensure_future(factory())
        _inflight[key] = fut
        fut.add_done_callback(lambda f, k=key: _inflight.pop(k, None) if _inflight.get(k) is f else None)
    return await asyncio.shield(fut)


def _simplify(rows: list[dict]) -> list[dict]:
    return [{"id": entity_id(r), "name": r.get("name", "?")}
            for r in rows if not r.get("archived")]


async def get_catalog(kind: str, refresh: bool = False) -> list[dict]:
    """kind: 'org' | 'store'. [{id, name}, ...] qaytaradi (MoySklad xatosi bo'lsa — raise)."""
    cached = _catalog.get(kind)
    if cached and not refresh and time.time() - cached[0] < _CATALOG_TTL:
        return cached[1]
    try:
        return await _once(("catalog", kind), lambda: _load_catalog(kind))
    except MoySkladError as e:
        if cached:      # MoySklad vaqtincha ishlamayapti — eski (muddati o'tgan) ma'lumot yo'qdan yaxshi
            logger.warning("Katalog (%s) yangilanmadi, eski kesh ishlatiladi: %s", kind, e)
            return cached[1]
        raise


async def _load_catalog(kind: str) -> list[dict]:
    rows = await (list_organizations() if kind == "org" else list_stores())
    items = _simplify(rows)
    _catalog[kind] = (time.time(), items)
    return items


async def initial_choice(kind: str, saved_id: str | None, env_id: str) -> dict | None:
    """Foydalanuvchi saqlagan -> .env dagi -> yagona variant tartibida tanlaydi."""
    try:
        items = await get_catalog(kind)
    except MoySkladError as e:
        logger.warning("Katalog (%s) olinmadi: %s", kind, e)
        return None
    by_id = {i["id"]: i for i in items}
    for cid in (saved_id, env_id):
        if cid and cid in by_id:
            return by_id[cid]
    return items[0] if len(items) == 1 else None


async def select_option(kind: str, option_id: str, draft: dict | None, user_id: int) -> bool:
    """Tanlangan tashkilot/omborni qoralamaga yozadi va foydalanuvchi uchun eslab qoladi."""
    try:
        items = await get_catalog(kind)
    except MoySkladError:
        return False
    opt = next((i for i in items if i["id"] == option_id), None)
    if not opt:
        return False
    field = "organization" if kind == "org" else "store"
    if draft is not None:
        draft[f"{field}_id"], draft[f"{field}_name"] = opt["id"], opt["name"]
    set_user_setting(user_id, "org_id" if kind == "org" else "store_id", opt["id"])
    return True


# ----------------------------------------------------------------------
# To'lov turi ("Тип оплаты")
# ----------------------------------------------------------------------
async def get_payment_options(doc_type: str, refresh: bool = False) -> dict | None:
    """Hujjat turi uchun "Тип оплаты" maydoni va uning variantlari.
    {"attr_meta", "required", "options": [{id, name, meta}]} yoki None (maydon yo'q)."""
    cached = _pay_cache.get(doc_type)
    if cached and not refresh and time.time() - cached[0] < _CATALOG_TTL:
        return cached[1]
    try:
        return await _once(("payment", doc_type), lambda: _load_payment_options(doc_type))
    except MoySkladError as e:
        if cached:
            logger.warning("To'lov turlari (%s) yangilanmadi, eski kesh ishlatiladi: %s", doc_type, e)
            return cached[1]
        raise


async def _load_payment_options(doc_type: str) -> dict | None:
    attrs = await list_attributes(doc_type)
    attr = next((a for a in attrs
                 if (a.get("name") or "").strip().lower() == PAYMENT_ATTR_NAME.lower()), None)
    result = None
    if attr and attr.get("type") == "customentity" and attr.get("customEntityMeta"):
        try:
            rows = await list_custom_entity_values(attr["customEntityMeta"]["href"])
        except MoySkladNotFound as e:
            # Maydon bor, lekin uning spravochnigi MoySklad'da yo'q/o'chirilgan: bu doimiy holat.
            # Butun ilovani yiqitmaymiz — shu hujjat turida to'lov turi tanlanmaydi (qisqa muddat eslab qolinadi).
            logger.error("'%s' maydonining spravochnigi (%s hujjati) topilmadi: %s. "
                         "MoySklad'da maydon sozlamasini tekshiring.", PAYMENT_ATTR_NAME, doc_type, e)
            _pay_cache[doc_type] = (time.time() - _CATALOG_TTL + _NEGATIVE_TTL, None)
            return None
        result = {
            "attr_meta": attr["meta"],
            "required": bool(attr.get("required")),
            "options": [{"id": r["id"], "name": r.get("name", "?"), "meta": r["meta"]}
                        for r in rows],
        }
    elif attr:
        logger.warning("'%s' maydoni customentity emas (%s) — qo'llab-quvvatlanmaydi",
                       PAYMENT_ATTR_NAME, attr.get("type"))
    _pay_cache[doc_type] = (time.time(), result)
    return result


async def warm_catalogs(doc_types: tuple[str, ...]) -> None:
    """Tashkilot, ombor va to'lov turlarini PARALLEL yuklab, keshni isitadi.
    Foydalanuvchi ilovani ochganda ma'lumot tayyor turadi. Xatolar yutiladi (eski kesh qoladi)."""
    jobs = [get_catalog("org", refresh=True), get_catalog("store", refresh=True),
            *(get_payment_options(t, refresh=True) for t in doc_types)]
    results = await asyncio.gather(*jobs, return_exceptions=True)
    failed = [r for r in results if isinstance(r, Exception)]
    if failed:
        logger.warning("Keshni isitishda %s ta xato: %s", len(failed), failed[0])


async def select_payment(draft: dict, option_id: str) -> bool:
    try:
        pay = await get_payment_options(draft["direction"])
    except MoySkladError:
        return False
    opt = next((o for o in (pay or {}).get("options", []) if o["id"] == option_id), None)
    if not opt:
        return False
    draft["payment_id"], draft["payment_name"], draft["payment_meta"] = (
        opt["id"], opt["name"], opt["meta"])
    return True


async def default_selection(user_id: int) -> tuple[dict | None, dict | None]:
    """Foydalanuvchi uchun standart (tashkilot, ombor) — {id, name} yoki None."""
    saved = get_user_settings(user_id)
    org = await initial_choice("org", saved.get("org_id"), DEFAULT_ORGANIZATION_ID)
    store = await initial_choice("store", saved.get("store_id"), DEFAULT_STORE_ID)
    return org, store


def default_payment_option(pay: dict | None) -> dict | None:
    """To'lov turlari ichidan neytral standartni ("Без оплаты") topadi."""
    if not pay:
        return None
    return next((o for o in pay["options"] if o["name"].strip().lower() == "без оплаты"), None)


async def apply_defaults(draft: dict, user_id: int) -> None:
    """Qoralamaga standart tashkilot, ombor va to'lov turini qo'yadi."""
    draft["user_id"] = user_id
    org, store = await default_selection(user_id)
    if org:
        draft["organization_id"], draft["organization_name"] = org["id"], org["name"]
    if store:
        draft["store_id"], draft["store_name"] = store["id"], store["name"]

    # To'lov turi: hujjatda bunday maydon bo'lsa — "Без оплаты" standart qo'yiladi
    try:
        pay = await get_payment_options(draft["direction"])
    except MoySkladError as e:
        logger.warning("To'lov turi olinmadi: %s", e)
        pay = None
    if pay and pay["options"]:
        draft["payment_attr"] = pay["attr_meta"]
        draft["payment_required"] = pay["required"]
        default = default_payment_option(pay)
        if default:
            await select_payment(draft, default["id"])


# ----------------------------------------------------------------------
# Kontragent va mahsulotlarni moslashtirish
# ----------------------------------------------------------------------
def _pick_by_name(rows: list[dict], name: str) -> dict | None:
    """Nomi aynan mos kelgan qatorni qaytaradi (katta-kichik harfsiz)."""
    wanted = name.strip().lower()
    return next((r for r in rows if (r.get("name") or "").strip().lower() == wanted), None)


def to_quantity(value) -> int | float:
    """Parser/foydalanuvchi bergan miqdorni songa aylantiradi. Noto'g'ri/<=0 bo'lsa — 1."""
    try:
        qty = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return 1
    if qty <= 0 or qty != qty or qty == float("inf"):
        return 1
    return int(qty) if qty.is_integer() else qty


async def resolve_counterparty(draft: dict, name: str) -> bool:
    """Kontragentni MoySklad'da qidirib, qoralamaga bog'laydi.
    Aniq nom mos kelsa — o'sha, aks holda eng yaqin natija. Topilmasa False."""
    draft["counterparty_name"] = name
    if not name:
        return False
    try:
        results = await search_counterparty(name, limit=5)
    except MoySkladError as e:
        logger.warning("Kontragent qidiruvda xato: %s", e)
        return False
    if not results:
        return False
    cp = _pick_by_name(results, name) or results[0]
    draft["counterparty_id"] = entity_id(cp)
    draft["counterparty_name"] = cp.get("name", name)
    return True


def _option(p: dict) -> dict:
    return {"name": p.get("name", "?"), "price": get_product_price(p),
            "product_id": entity_id(p)}


async def resolve_items(draft: dict, raw_items: list[dict]) -> None:
    """Parserdan kelgan mahsulotlarni MoySklad bazasidagilarga moslashtiradi.
    Aniq topilmaganlarni draft['unresolved'] ga qo'yadi."""
    draft["items"] = []
    draft["unresolved"] = []
    for raw in raw_items:
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        qty = to_quantity(raw.get("quantity"))
        unit = raw.get("unit") or "dona"
        try:
            matches = await search_products(name, limit=5)
        except MoySkladError as e:
            logger.warning("Mahsulot qidiruvda xato: %s", e)
            matches = []

        exact = _pick_by_name(matches, name) if len(matches) > 1 else None
        if len(matches) == 1 or exact:
            opt = _option(exact or matches[0])
            draft["items"].append({**opt, "quantity": qty, "unit": unit, "matched": True})
        else:
            # bir nechta variant yoki umuman topilmadi — foydalanuvchidan so'raladi
            draft["unresolved"].append({
                "query": name, "quantity": qty, "unit": unit,
                "options": [_option(p) for p in matches],
            })


def add_resolved_item(draft: dict, option: dict, quantity, unit: str) -> None:
    """Foydalanuvchi tanlagan variantni qoralamaga qo'shadi."""
    draft["items"].append({
        "name": option["name"],
        "quantity": quantity,
        "unit": unit,
        "price": option.get("price", 0),
        "product_id": option["product_id"],
        "matched": True,
    })
