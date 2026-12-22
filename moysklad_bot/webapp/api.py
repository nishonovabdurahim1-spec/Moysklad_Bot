"""
webapp/api.py — Mini App uchun aiohttp server: statik sahifa va JSON API.

Barcha /api/* so'rovlari `Authorization: tma <initData>` sarlavhasi bilan keladi;
imzo tekshiriladi va foydalanuvchi ADMIN_IDS da bo'lishi shart (botdagi qoida bilan bir xil).
"""
import asyncio
import contextlib
import hashlib
import logging
import re
import time
from pathlib import Path

from aiohttp import web

import config
import counting
import waybill
from appdata import set_order_state
from autoship import ShippingError, ShippingSkip, org_rule
from database import count_log_list, get_user_settings, list_documents, log, save_document
from draft_store import (
    get_catalog, get_payment_options, initial_choice, select_option, to_quantity, warm_catalogs,
)
from moysklad_api import (
    MoySkladError, create_counterparty, create_document, tashkent_to_moysklad, entity_id, get_product_price,
    search_counterparty, search_products,
    fetch_product_image,
)
from moysklad_api import list_documents as ms_list_documents
import services
import sklad
from services import stock_matrix, stock_report, stock_table
from .auth import AuthError, validate_init_data

logger = logging.getLogger(__name__)

# aiohttp 3.9+ da AppKey; RequestKey faqat yangiroq versiyalarda (eskilarida oddiy kalit ishlaydi)
BOT_TOKEN = web.AppKey("bot_token", str)
ADMIN_IDS = web.AppKey("admin_ids", set)
WORKER_IDS = web.AppKey("worker_ids", set)
DONE = web.AppKey("done", dict)
INFLIGHT = web.AppKey("inflight", set)
WARMER = web.AppKey("warmer", asyncio.Task)
BOT = web.AppKey("bot", object)
ROLE = web.RequestKey("role", str) if hasattr(web, "RequestKey") else "role"
USER_ID = web.RequestKey("user_id", int) if hasattr(web, "RequestKey") else "user_id"
USER_NAME = web.RequestKey("user_name", str) if hasattr(web, "RequestKey") else "user_name"

STATIC_DIR = Path(__file__).parent / "static"
DOC_TYPES = ("supply", "demand", "loss")
ORDER_TYPE = "customerorder"      # «Zakaz» (zakaz pokupatelya) — hujjat yaratishda 4-yo'nalish
MAX_ITEMS = 200
_DEDUPE_TTL = 600  # soniya: bir xil request_id shu vaqt ichida qayta bajarilmaydi
HISTORY_PAGE = 30
WARM_INTERVAL = 600  # soniya: kesh shuncha vaqtda bir yangilanadi (TTL dan qisqaroq bo'lishi shart)


def _err(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


# ----------------------------------------------------------------------
# Middleware
# ----------------------------------------------------------------------
@web.middleware
async def error_middleware(request: web.Request, handler):
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except MoySkladError as e:
        return _err(502, str(e))
    except ShippingSkip as skip:          # otgruzka: bu buyurtma bilan hozir hech narsa qilish shart emas
        return _err(409, "Bu buyurtmaga allaqachon otgruzka bog'langan." if skip.reason == "has_demand"
                    else f"Buyurtma endi «{config.SHIP_TRIGGER_STATE}» holatida emas.")
    except ShippingError as e:            # otgruzka: tayyorlab bo'lmaydigan holat (matn foydalanuvchiga)
        return _err(400, str(e))
    except Exception:
        logger.exception("Mini App API xatosi: %s", request.path)
        return _err(500, "Ichki xatolik yuz berdi.")


def _display_name(user: dict) -> str:
    """Telegram foydalanuvchisining ko'rinadigan nomi: ism familiya, bo'lmasa @username, bo'lmasa ID."""
    name = " ".join(str(user.get(k) or "").strip() for k in ("first_name", "last_name")).strip()
    if name:
        return name[:100]
    if user.get("username"):
        return "@" + str(user["username"])[:50]
    return str(user["id"])


# Ishchi (WORKER_IDS) uchun ruxsat etilgan yo'llar. Qolgani (zakazni o'zgartirish, otgruzka, standartlar, sozlamalar...) — 403.
_WORKER_GET = re.compile(r"^/api/(bootstrap|products|counterparties|orders|ship-orders|demands|abarot|viloyat|product-image/[^/]+|orders/[^/]+|docs/[^/]+/[^/]+|vanna|vanna/cafes/\d+)$")
_WORKER_POST = {"/api/viloyat/parse", "/api/viloyat/read", "/api/documents", "/api/vanna/cafes"}
_WORKER_POST_RE = re.compile(r"^/api/vanna/cafes/\d+/events$")     # vanna: qaytgan / sanab chiqilgan son


def worker_allowed(method: str, path: str) -> bool:
    if method == "GET":
        return bool(_WORKER_GET.match(path))
    return method == "POST" and (path in _WORKER_POST or bool(_WORKER_POST_RE.match(path)))


# Skladchi (sklad.py): faqat «Sanash» (o'z ombori, o'z guruhi) va «Abarot». Narx, zakaz, hujjat, sozlamalar — 403.
_SKLAD_GET = re.compile(r"^/api/(bootstrap|stock|sklad/list|abarot|count/history|product-image/[^/]+)$")
_SKLAD_POST = {"/api/count/preview", "/api/count/apply"}


def sklad_allowed(method: str, path: str) -> bool:
    if method == "GET":
        return bool(_SKLAD_GET.match(path))
    return method == "POST" and path in _SKLAD_POST


@web.middleware
async def auth_middleware(request: web.Request, handler):
    if request.path.startswith("/api/"):
        header = request.headers.get("Authorization", "")
        if not header.startswith("tma "):
            return _err(401, "Avtorizatsiya kerak.")
        try:
            user = validate_init_data(header[4:], request.app[BOT_TOKEN])
        except AuthError as e:
            return _err(401, str(e))
        if user["id"] in request.app[ADMIN_IDS]:
            request[ROLE] = "admin"
        elif user["id"] in request.app[WORKER_IDS]:
            request[ROLE] = "worker"
            if not worker_allowed(request.method, request.path):       # ishchi: faqat ko'rish + Viloyat nakladnoyi
                return _err(403, "Bu amal faqat admin uchun.")
        elif user["id"] in sklad.ids():
            request[ROLE] = "sklad"
            if not sklad_allowed(request.method, request.path):        # skladchi: faqat sanash va abarot
                return _err(403, "Bu amal faqat admin uchun.")
        else:
            return _err(403, "Sizda ruxsat yo'q.")
        request[USER_ID] = user["id"]
        request[USER_NAME] = _display_name(user)
    resp = await handler(request)
    if request.method != "GET" and request.path.startswith("/api/") and getattr(resp, "status", 500) < 400:
        services.clear_stock_cache()          # hujjat/sanash/ko'chirish/otgruzkadan keyin qoldiq darrov yangilansin
    return resp


async def _json(request: web.Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='{"error": "JSON noto\'g\'ri"}',
                                 content_type="application/json") from None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text='{"error": "JSON obyekt kutilgan"}',
                                 content_type="application/json")
    return data


# ----------------------------------------------------------------------
# Sahifa
# ----------------------------------------------------------------------
# Ilova fayllari: index.html + app.css + js/*.js (bir nechta oddiy <script>, tartib bilan yuklanadi).
_ASSET_TYPES = {".css": "text/css", ".js": "application/javascript"}
_ASSET_NAME = re.compile(r"^(app\.css|js/[0-9a-z-]+\.js)$")
_ASSETS: dict[str, tuple[bytes, str]] = {}      # nom -> (mazmun, etag); bot yonganda bir marta o'qiladi


def _assets() -> dict[str, tuple[bytes, str]]:
    if not _ASSETS:
        for f in sorted([STATIC_DIR / "app.css", *(STATIC_DIR / "js").glob("*.js")]):
            if f.is_file():
                body = f.read_bytes()
                _ASSETS[f.relative_to(STATIC_DIR).as_posix()] = (body, hashlib.sha1(body).hexdigest()[:12])
    return _ASSETS


def assets_version() -> str:
    """Hamma fayllar mazmunidan qisqa belgi: yangi deploy'da o'zgaradi, Telegram eski nusxani keshdan olmaydi."""
    return hashlib.sha1("".join(e for _, e in _assets().values()).encode()).hexdigest()[:10]


async def index(request: web.Request) -> web.Response:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8").replace("__V__", assets_version())
    resp = web.Response(text=html, content_type="text/html", charset="utf-8", headers={"Cache-Control": "no-store"})
    resp.enable_compression()
    return resp


async def static_asset(request: web.Request) -> web.Response:
    """/static/app.css va /static/js/*.js — faqat ro'yxatdagi fayllar (boshqa yo'l 404)."""
    name = request.match_info["name"]
    hit = _assets().get(name) if _ASSET_NAME.match(name) else None
    if hit is None:
        raise web.HTTPNotFound()
    body, etag = hit
    headers = {"Cache-Control": "public, max-age=31536000, immutable" if request.query.get("v") else "no-cache", "ETag": f'"{etag}"'}
    if request.headers.get("If-None-Match") == f'"{etag}"':
        return web.Response(status=304, headers=headers)
    resp = web.Response(body=body, content_type=_ASSET_TYPES[Path(name).suffix], charset="utf-8", headers=headers)
    resp.enable_compression()        # ~180 KB kod ~45 KB bo'lib yuklanadi (sekin tarmoqda sezilarli)
    return resp


async def health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------
async def bootstrap(request: web.Request) -> web.Response:
    """Ilova ochilganda kerak bo'ladigan hamma narsa: tashkilot, ombor, standart tanlov, to'lov turlari."""
    uid = request[USER_ID]
    refresh = request.query.get("refresh") == "1"   # odatda kesh ishlatiladi; ?refresh=1 majburan yangilaydi
    # Hammasi bir vaqtda so'raladi (oldin ketma-ket 8 tagacha so'rov edi)
    # To'lov turlari ixtiyoriy: bittasi xato bersa (masalan 404/503), ilova baribir ochiladi.
    orgs, stores, *pays = await asyncio.gather(
        get_catalog("org", refresh=refresh), get_catalog("store", refresh=refresh),
        *(get_payment_options(t, refresh=refresh) for t in DOC_TYPES),
        return_exceptions=True,
    )
    for r in (orgs, stores):          # tashkilot va ombor majburiy — ularsiz ilova ishlamaydi
        if isinstance(r, BaseException):
            raise r
    warnings = []
    for doc_type, pay in zip(DOC_TYPES, pays, strict=True):
        if isinstance(pay, BaseException):
            if not isinstance(pay, MoySkladError):
                raise pay
            logger.warning("Bootstrap: '%s' uchun to'lov turlari olinmadi: %s", doc_type, pay)
            warnings.append(f"payments:{doc_type}")
    pays = [None if isinstance(p, BaseException) else p for p in pays]
    saved = get_user_settings(uid)
    org = await initial_choice("org", saved.get("org_id"), config.DEFAULT_ORGANIZATION_ID)
    store = await initial_choice("store", saved.get("store_id"), config.DEFAULT_STORE_ID)
    extra = {}
    if request.get(ROLE) == "sklad":           # skladchi faqat o'z omborini ko'radi
        stores = sklad.allowed_stores(stores)
        if not store or store["id"] not in {s["id"] for s in stores}:
            store = stores[0] if len(stores) == 1 else None
        extra["sklad"] = {"groups": sklad.groups()}

    payments = {}
    for doc_type, pay in zip(DOC_TYPES, pays, strict=True):
        if pay and pay["options"]:
            default = next((o["id"] for o in pay["options"]
                            if o["name"].strip().lower() == "без оплаты"), None)
            payments[doc_type] = {
                "required": pay["required"],
                "default": default,
                "options": [{"id": o["id"], "name": o["name"]} for o in pay["options"]],
            }
    return web.json_response({
        "organizations": orgs,
        "stores": stores,
        "organization_id": org["id"] if org else None,
        "store_id": store["id"] if store else None,
        "payments": payments,
        "warnings": warnings,             # qaysi qismlar yuklanmadi (ilova ishlashda davom etadi)
        "role": request.get(ROLE, "admin"),
        "order_rule": org_rule(orgs),     # zakaz uchun tashkilot qoidasi (aeroport -> HASANOV GOODS, qolgani -> UNIGEL)
        **extra,
    })


async def save_settings(request: web.Request) -> web.Response:
    """Tanlangan standart tashkilot/ombor — chat bilan umumiy saqlanadi."""
    body = await _json(request)
    for kind, key in (("org", "organization_id"), ("store", "store_id")):
        if body.get(key):
            if not await select_option(kind, str(body[key]), None, request[USER_ID]):
                return _err(400, "Noma'lum tashkilot yoki ombor.")
    return web.json_response({"ok": True})


async def products(request: web.Request) -> web.Response:
    q = request.query.get("q", "").strip()
    if len(q) < 2:
        return web.json_response([])
    rows = await search_products(q, limit=20)
    return web.json_response([
        {"id": entity_id(p), "name": p.get("name", "?"), "article": p.get("article", ""),
         "price": get_product_price(p), "image": has_image(p)} for p in rows
    ])


def has_image(row: dict) -> bool:
    """Mahsulotda (yoki buyurtma pozitsiyasidagi assortimentda) rasm bormi — MoySklad `images.meta.size` beradi."""
    return bool(((row.get("images") or {}).get("meta") or {}).get("size"))


_IMG_CACHE: dict[str, tuple[bytes, str] | None] = {}     # mahsulot ID -> (bayt, tur) yoki None (rasm yo'q)
_IMG_CACHE_MAX = 400
_IMG_SEM = asyncio.Semaphore(4)                           # MoySklad'ga bir vaqtda ko'pi bilan 4 ta rasm so'rovi
_ID_RE = re.compile(r"[0-9A-Za-z-]{4,64}")


async def product_image(request: web.Request) -> web.Response:
    """Mahsulot rasmi (MoySklad tokeni serverda qoladi, brauzerga faqat rasm boradi)."""
    pid = request.match_info["id"]
    if not _ID_RE.fullmatch(pid):
        return _err(400, "Noto'g'ri ID.")
    if pid not in _IMG_CACHE:
        async with _IMG_SEM:
            if pid not in _IMG_CACHE:
                try:
                    img = await fetch_product_image(pid)
                except MoySkladError:
                    # vaqtincha xato (429/503/tarmoq): eslab QOLMAYMIZ — keyingi safar qayta uriniladi
                    return web.Response(status=503, headers={"Cache-Control": "no-store"})
                if len(_IMG_CACHE) >= _IMG_CACHE_MAX:
                    _IMG_CACHE.pop(next(iter(_IMG_CACHE)))       # eng eskisini chiqaramiz
                _IMG_CACHE[pid] = img
    img = _IMG_CACHE[pid]
    if img is None:
        return web.Response(status=404, headers={"Cache-Control": "private, max-age=600"})
    return web.Response(body=img[0], content_type=img[1], headers={"Cache-Control": "private, max-age=86400"})


async def counterparties(request: web.Request) -> web.Response:
    q = request.query.get("q", "").strip()
    if len(q) < 2:
        return web.json_response([])
    rows = await search_counterparty(q, limit=10)
    return web.json_response([{"id": entity_id(c), "name": c.get("name", "?")} for c in rows])


async def new_counterparty(request: web.Request) -> web.Response:
    name = str((await _json(request)).get("name") or "").strip()
    if not name or len(name) > 255:
        return _err(400, "Kontragent nomi noto'g'ri.")
    cp = await create_counterparty(name)
    return web.json_response({"id": entity_id(cp), "name": cp.get("name", name)})


async def stock(request: web.Request) -> web.Response:
    q = request.query.get("q", "").strip()
    if len(q) < 2:
        return web.json_response([])
    store_id = request.query.get("store_id") or None
    if request.get(ROLE) == "sklad":
        if not store_id or not await _sklad_store_ok(store_id):
            return _err(403, "Bu ombor sizga ochilmagan.")
        return web.json_response(await sklad.search(q, store_id))
    return web.json_response(await stock_report(q, store_id, limit=10))


async def _sklad_store_ok(store_id: str) -> bool:
    return store_id in {s["id"] for s in sklad.allowed_stores(await get_catalog("store"))}


async def sklad_list(request: web.Request) -> web.Response:
    """Skladchi: ombordagi qoldig'i bor barcha guruh mahsulotlari (tugaganini «Tugadi» bilan 0 qilish uchun)."""
    store_id = request.query.get("store_id") or ""
    if not store_id:
        return _err(400, "Ombor tanlanmagan.")
    if request.get(ROLE) == "sklad" and not await _sklad_store_ok(store_id):
        return _err(403, "Bu ombor sizga ochilmagan.")
    if not sklad.groups():
        return _err(400, "Skladchi guruhi sozlanmagan. Admin botda /skladchi guruh <nom> yozsin.")
    return web.json_response(await sklad.group_stock(store_id))


async def _sklad_guard(request: web.Request, store_id: str, items: list) -> web.Response | None:
    """Skladchi uchun: ombor va mahsulot guruhi ruxsat etilganmi. Boshqa skladdan Перемещение — yo'q."""
    if request.get(ROLE) != "sklad":
        return None
    if not await _sklad_store_ok(store_id):
        return _err(403, "Bu ombor sizga ochilmagan.")
    for it in items:
        if isinstance(it, dict):
            it.pop("from_store", None)
    pids = [str(it.get("product_id") or "") for it in items if isinstance(it, dict) and it.get("product_id")]
    bad = await sklad.foreign_products(pids)
    if bad:
        names = [str(it.get("name") or it.get("product_id")) for it in items if isinstance(it, dict) and it.get("product_id") in bad]
        return _err(403, "Bu mahsulot sizning guruhingizda emas: " + ", ".join(names[:3]))
    return None


async def viloyat_read(request: web.Request) -> web.Response:
    """Yuk xat (ЙУК ХАТИ) rasmini o'qiydi: filial, sana, «nom + son» qatorlari. Hech narsa yaratmaydi."""
    body = await _json(request)
    img, mt = str(body.get("image") or ""), str(body.get("media_type") or "image/jpeg")
    if not img or mt not in ("image/jpeg", "image/png", "image/webp"):
        return _err(400, "Rasm yuborilmadi yoki format noto'g'ri.")
    try:
        return web.json_response(await waybill.read(img, mt))
    except waybill.WaybillError as e:
        return _err(422, str(e))


async def count_preview(request: web.Request) -> web.Response:
    """Sanash: hech narsa yozmasdan farqni ko'rsatadi."""
    body = await _json(request)
    store_id = str(body.get("store_id") or "")
    if not store_id:
        return _err(400, "Ombor tanlanmagan.")
    items = body.get("items") or []
    if not isinstance(items, list):
        return _err(400, "Mahsulotlar ro'yxati noto'g'ri.")
    if (denied := await _sklad_guard(request, store_id, items)) is not None:
        return denied
    try:
        return web.json_response(await counting.preview(store_id, items))
    except counting.CountError as e:
        return _err(400, str(e))


async def count_apply(request: web.Request) -> web.Response:
    """Sanash: farqni yangidan hisoblab, kunlik Оприходование/Списание hujjatiga yozadi."""
    body = await _json(request)
    store_id, org_id = str(body.get("store_id") or ""), str(body.get("org_id") or "")
    if not store_id or not org_id:
        return _err(400, "Ombor va tashkilot tanlanishi shart.")
    items = body.get("items") or []
    if not isinstance(items, list):
        return _err(400, "Mahsulotlar ro'yxati noto'g'ri.")
    if (denied := await _sklad_guard(request, store_id, items)) is not None:
        return denied
    stores = await get_catalog("store")
    store_name = next((x["name"] for x in stores if x["id"] == store_id), "?")
    try:
        res = await counting.apply(store_id, store_name, org_id, items, request[USER_ID],
                                   names={x["id"]: x["name"] for x in stores})
    except counting.CountError as e:
        return _err(400, str(e))
    log(request[USER_ID], "count", {"store": store_name, "changed": res["changed"]})
    return web.json_response(res)


async def move_preview(request: web.Request) -> web.Response:
    """Ko'chirish (Перемещение): hech narsa yozmasdan manba qoldig'ini ko'rsatadi."""
    body = await _json(request)
    try:
        return web.json_response(await counting.preview_move(
            str(body.get("from_store") or ""), str(body.get("to_store") or ""), body.get("items") or []))
    except counting.CountError as e:
        return _err(400, str(e))


async def move_apply(request: web.Request) -> web.Response:
    """Ko'chirish: kunlik Перемещение hujjatiga yozadi (har juft ombor uchun bitta hujjat)."""
    body = await _json(request)
    from_id, to_id, org_id = (str(body.get(k) or "") for k in ("from_store", "to_store", "org_id"))
    if not org_id:
        return _err(400, "Tashkilot tanlanishi shart.")
    stores = {x["id"]: x["name"] for x in await get_catalog("store")}
    try:
        await counting.preview_move(from_id, to_id, body.get("items") or [])        # tekshiruv
        res = await counting.apply_move(from_id, stores.get(from_id, "?"), to_id, stores.get(to_id, "?"),
                                        org_id, body.get("items") or [], request[USER_ID])
    except counting.CountError as e:
        return _err(400, str(e))
    log(request[USER_ID], "move", {"from": stores.get(from_id), "to": stores.get(to_id), "n": res["changed"]})
    return web.json_response(res)


async def count_history(request: web.Request) -> web.Response:
    if request.get(ROLE) == "sklad":           # skladchi faqat o'z omborlari tarixini ko'radi
        mine = {s["id"] for s in sklad.allowed_stores(await get_catalog("store"))}
        return web.json_response([r for r in count_log_list(200) if r.get("store_id") in mine][:30])
    return web.json_response(count_log_list(30))


async def stock_matrix_view(request: web.Request) -> web.Response:
    """Barcha omborlar qoldig'i yonma-yon (har mahsulot uchun ombor ustunlari + jami + mavjud)."""
    q = request.query.get("q", "").strip()
    if len(q) < 2:
        return web.json_response([])
    stores = await get_catalog("store")
    return web.json_response(await stock_matrix(q, stores, limit=5))


async def stock_table_view(request: web.Request) -> web.Response:
    """Qoldiq jadvali: barcha mahsulotlar × omborlar (qidiruv + filtr: all/out/low). Admin uchun."""
    flt = request.query.get("filter", "all")
    if flt not in ("all", "out", "low"):
        flt = "all"
    stores = await get_catalog("store")
    return web.json_response(await stock_table(stores[:8], request.query.get("q", "").strip()[:80], flt))


def _parse_items(raw) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("Kamida bitta mahsulot qo'shing.")
    if len(raw) > MAX_ITEMS:
        raise ValueError(f"Mahsulotlar soni {MAX_ITEMS} dan oshmasin.")
    items = []
    for it in raw:
        if not isinstance(it, dict) or not it.get("product_id"):
            raise ValueError("Mahsulot ma'lumoti noto'g'ri.")
        try:
            qty = float(it.get("quantity"))
        except (TypeError, ValueError):
            raise ValueError("Miqdor noto'g'ri.") from None
        if not qty > 0 or qty == float("inf"):
            raise ValueError("Miqdor noldan katta bo'lishi kerak.")
        price = it.get("price")
        if price is not None:
            try:
                price = float(price)
            except (TypeError, ValueError):
                raise ValueError("Narx noto'g'ri.") from None
            if price < 0 or price == float("inf") or price != price:
                raise ValueError("Narx noto'g'ri.")
        items.append({"product_id": str(it["product_id"]), "quantity": to_quantity(qty),
                      "price": price})
    return items


async def create_doc(request: web.Request) -> web.Response:
    """Hujjat yaratadi. `request_id` orqali ikki marta yuborishdan himoyalangan."""
    body = await _json(request)
    app = request.app
    if request.get(ROLE) == "worker" and not (body.get("viloyat") and body.get("direction") == "demand"):
        return _err(403, "Ishchi faqat Viloyat nakladnoyini yoza oladi.")
    rid = str(body.get("request_id") or "")
    if not rid:
        return _err(400, "request_id kerak.")

    now = time.time()
    for k in [k for k, (ts, _) in app[DONE].items() if now - ts > _DEDUPE_TTL]:
        del app[DONE][k]
    if rid in app[DONE]:
        return web.json_response(app[DONE][rid][1])
    if rid in app[INFLIGHT]:
        return _err(409, "Hujjat yaratilmoqda, kuting...")

    # request_id'ni DARHOL band qilamiz (tekshiruv va band qilish orasida await bo'lmasin) —
    # aks holda bir vaqtda kelgan ikkita so'rov ma'lumotnomani kutib turgan paytda ikkalasi ham o'tib ketardi.
    app[INFLIGHT].add(rid)
    try:
        return await _create_doc_locked(request, body, rid)
    finally:
        app[INFLIGHT].discard(rid)


async def _create_doc_locked(request: web.Request, body: dict, rid: str) -> web.Response:
    app = request.app
    direction = body.get("direction")
    if direction not in DOC_TYPES + (ORDER_TYPE,):
        return _err(400, "Hujjat turi noto'g'ri.")
    try:
        items = _parse_items(body.get("items"))
    except ValueError as e:
        return _err(400, str(e))

    org_id, store_id = str(body.get("organization_id") or ""), str(body.get("store_id") or "")
    orgs, stores = await get_catalog("org"), await get_catalog("store")
    viloyat = direction == "demand" and bool(body.get("viloyat"))      # viloyat nakladnoyi (narx — mijozdan, tayyor)
    quick = direction == "demand" and bool(body.get("state_name")) and not viloyat      # tezkor otgruzka (Feed Up)
    if quick:
        kws = [k.lower() for k in config.FEEDUP_ORG_KEYWORDS]
        hit = [o for o in orgs if any(k in (o["name"] or "").lower() for k in kws)]
        if len(hit) != 1:
            return _err(400, "Feed Up uchun tashkilot topilmadi: «%s». Mavjud: %s" % (
                "/".join(config.FEEDUP_ORG_KEYWORDS), ", ".join(o["name"] for o in orgs)))
        org_id = hit[0]["id"]
    if viloyat:     # viloyat: tashkilot va ombor sozlamadan (UNIGEL BIZNES / Green life Склад) — tanlash shart emas
        import viloyat as _vil
        for kws, cat, label in ((config.VILOYAT_ORG_KEYWORDS, orgs, "Tashkilot"), (config.VILOYAT_STORE_KEYWORDS, stores, "Ombor")):
            if not kws:
                continue
            found, err = _vil.pick_by_keywords(cat, kws, label)
            if err:
                return _err(400, "Viloyat uchun " + err[0].lower() + err[1:])
            if cat is orgs:
                org_id = found["id"]
            else:
                store_id = found["id"]
    if org_id not in {o["id"] for o in orgs}:
        return _err(400, "Tashkilotni tanlang.")
    if store_id not in {s["id"] for s in stores}:
        return _err(400, "Omborni tanlang.")
    agent_id = str(body.get("counterparty_id") or "") or None
    if direction in ("supply", "demand", ORDER_TYPE) and not agent_id:
        return _err(400, "Kontragentni tanlang.")

    attributes = None
    pay = None if direction == ORDER_TYPE else await get_payment_options(direction)
    if pay and pay["options"]:
        pid = body.get("payment_id")
        if viloyat:     # viloyat: to'lov turi sozlamadan; topilmasa va majburiy bo'lmasa — o'tkazib yuboriladi
            import viloyat as _vil
            attributes, perr = _vil.payment_attributes(pay)
            if perr:
                return _err(400, perr)
        elif quick:       # Feed Up: to'lov turi doim «Перечисление»
            want = config.FEEDUP_PAYMENT.strip().lower()
            opt = next((o for o in pay["options"] if o["name"].strip().lower() == want), None)
            if not opt:
                return _err(400, "Тип оплаты «%s» topilmadi. Mavjud: %s" % (
                    config.FEEDUP_PAYMENT, ", ".join(o["name"] for o in pay["options"])))
            attributes = [{"meta": pay["attr_meta"], "value": {"meta": opt["meta"]}}]
        elif pid:
            opt = next((o for o in pay["options"] if o["id"] == str(pid)), None)
            if not opt:
                return _err(400, "Тип оплаты noto'g'ri.")
            attributes = [{"meta": pay["attr_meta"], "value": {"meta": opt["meta"]}}]
        elif pay["required"]:
            return _err(400, "Тип оплаты ni tanlang.")

    comment = str(body.get("comment") or "").strip()[:1000]
    try:
        moment = tashkent_to_moysklad(body.get("moment"))
    except ValueError as e:
        return _err(400, str(e))
    state_meta = None
    state_name = str(body.get("state_name") or "").strip()
    if viloyat:
        import autoship
        import viloyat as _vil
        vstate = _vil.state_name(body.get("vgroup"))
        if vstate:
            try:
                state_meta = await autoship.get_demand_state_meta(vstate)
            except ShippingError as e:
                return _err(400, str(e))
        if not moment:
            from datetime import datetime, timedelta
            moment = autoship.business_moment((datetime.utcnow() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"))
    elif direction == "demand" and state_name:
        import autoship
        try:       # tezkor otgruzka (Feed Up): holat va to'lov turi avtomatik, sana — zakaz kuni qoidasi bo'yicha
            state_meta = await autoship.get_demand_state_meta(state_name)
        except ShippingError as e:
            return _err(400, str(e))
        try:       # narx: kontragentning O'Z narx turi bo'yicha (har bir mijozda alohida), «Цена продажи» emas
            import feedup
            import moysklad_api as _ms
            from moysklad_api import price_for_type
            ptype = await feedup.agent_price_type(agent_id)
            for it in items:
                prod = await _ms._request("GET", f"/entity/product/{it['product_id']}")
                price = price_for_type(prod, ptype)
                if price is None:
                    return _err(400, f"«{prod.get('name', '?')}» uchun «{ptype or 'narx turi belgilanmagan'}» narxi topilmadi.")
                it["price"] = price
        except MoySkladError as e:
            return _err(502, f"Narxni olib bo'lmadi: {e}")
        if not moment:
            from datetime import datetime, timedelta
            moment = autoship.business_moment((datetime.utcnow() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"))
    result = await create_document(
        doc_type=direction, organization_id=org_id, store_id=store_id, items=items,
        agent_id=agent_id, description=comment, attributes=attributes, moment=moment, state_meta=state_meta,
    )

    out = {"id": result.get("id", ""), "name": result.get("name", "?"), "direction": direction}
    if direction == ORDER_TYPE and body.get("sobran") and out["id"]:
        try:      # «Darhol Собран» belgisi: zakaz otgruzkaga tayyor holatga o'tkaziladi
            await set_order_state(out["id"], config.SHIP_TRIGGER_STATE)
            out["sobran"] = True
        except Exception as e:
            logger.warning("Zakazni «%s» qilib bo'lmadi: %s", config.SHIP_TRIGGER_STATE, e)
            out["warning"] = f"Zakaz yaratildi, lekin «{config.SHIP_TRIGGER_STATE}» holatiga o'tkazib bo'lmadi: {e}"
    try:  # hujjat MoySklad'da yaratilgan — tarixga yozishdagi xato foydalanuvchiga xato bo'lib chiqmasin
        save_document(
            request[USER_ID], direction, out["id"], out["name"],
            user_name=request[USER_NAME], source="app",
            counterparty=str(body.get("counterparty_name") or "").strip(),
            total=sum(i["quantity"] * (i["price"] or 0) for i in items),
            org_name=next((o["name"] for o in orgs if o["id"] == org_id), ""),
            store_name=next((s["name"] for s in stores if s["id"] == store_id), ""),
        )
        log(request[USER_ID], "doc_created", {"type": direction, "name": out["name"], "via": "webapp"})
    except Exception:
        logger.exception("Tarixga yozib bo'lmadi (hujjat MoySklad'da yaratilgan: %s)", out["name"])
    app[DONE][rid] = (time.time(), out)
    return web.json_response(out)


# ----------------------------------------------------------------------
# Tarix
# ----------------------------------------------------------------------
def _clamp(raw, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(raw)))
    except (TypeError, ValueError):
        return default


async def history_own(request: web.Request) -> web.Response:
    """Bot va ilova orqali yaratilgan hujjatlar (kim, qachon, qayerdan).
    ?type=supply|demand|loss  ?mine=1 (faqat o'zimniki)  ?offset=N"""
    q = request.query
    doc_type = q.get("type") or None
    if doc_type and doc_type not in DOC_TYPES + (ORDER_TYPE,):
        return _err(400, "Hujjat turi noto'g'ri.")
    offset = _clamp(q.get("offset"), 0, 0, 100000)
    rows = list_documents(
        limit=HISTORY_PAGE + 1, offset=offset, doc_type=doc_type,
        user_id=request[USER_ID] if q.get("mine") == "1" else None,
    )
    return web.json_response({"rows": rows[:HISTORY_PAGE], "more": len(rows) > HISTORY_PAGE})


def _ms_history_row(doc_type: str, row: dict) -> dict:
    return {
        "id": entity_id(row), "type": doc_type, "name": row.get("name") or "—",
        "moment": (row.get("moment") or "")[:19],
        "sum": (row.get("sum") or 0) / 100,                  # MoySklad summani tiyinda beradi
        "agent": (row.get("agent") or {}).get("name", ""),
        "draft": row.get("applicable") is False,             # o'tkazilmagan (qoralama)
    }


async def history_moysklad(request: web.Request) -> web.Response:
    """MoySklad'dagi oxirgi hujjatlar (kirim, chiqim, списание birga, sana bo'yicha).
    ?type=all|supply|demand|loss  ?limit=20..100"""
    q = request.query
    kind = q.get("type") or "all"
    if kind != "all" and kind not in DOC_TYPES + (ORDER_TYPE,):
        return _err(400, "Hujjat turi noto'g'ri.")
    n = _clamp(q.get("limit"), 20, 1, 100)
    types = DOC_TYPES if kind == "all" else (kind,)
    results = await asyncio.gather(*(ms_list_documents(t, limit=n) for t in types))
    merged = [_ms_history_row(t, r) for t, rows in zip(types, results, strict=True) for r in rows]
    merged.sort(key=lambda r: r["moment"], reverse=True)
    more = len(merged) > n or any(len(rows) >= n for rows in results)
    return web.json_response({"rows": merged[:n], "more": more})


# ----------------------------------------------------------------------
async def _warm_loop() -> None:
    """Kesh doim yangi turishi uchun vaqti-vaqti bilan MoySklad ma'lumotnomalarini yangilaydi."""
    while True:
        try:
            await warm_catalogs(DOC_TYPES)
        except Exception:
            logger.exception("Keshni isitishda kutilmagan xato")
        await asyncio.sleep(WARM_INTERVAL)


async def _start_warmer(app: web.Application) -> None:
    app[WARMER] = asyncio.create_task(_warm_loop())


async def _stop_warmer(app: web.Application) -> None:
    task = app.get(WARMER)
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def create_app(bot_token: str | None = None, admin_ids: set[int] | None = None, worker_ids: set[int] | None = None,
               warm_cache: bool = False, bot=None) -> web.Application:
    """warm_cache=True bo'lsa, server yonganda va keyin har WARM_INTERVAL soniyada kesh isitiladi."""
    app = web.Application(client_max_size=8 * 1024 * 1024, middlewares=[error_middleware, auth_middleware])
    if bot is not None:
        app[BOT] = bot            # webhook xabarlarini adminlarga yuborish uchun
    if warm_cache:
        app.on_startup.append(_start_warmer)
        app.on_cleanup.append(_stop_warmer)
    app[BOT_TOKEN] = bot_token if bot_token is not None else config.TELEGRAM_BOT_TOKEN
    app[ADMIN_IDS] = admin_ids if admin_ids is not None else config.ADMIN_IDS
    app[WORKER_IDS] = worker_ids if worker_ids is not None else config.WORKER_IDS
    app[DONE] = {}        # request_id -> (vaqt, natija)
    app[INFLIGHT] = set()
    app.add_routes([
        web.get("/", index),
        web.get("/static/{name:.+}", static_asset),
        web.get("/health", health),
        web.get("/api/bootstrap", bootstrap),
        web.post("/api/settings", save_settings),
        web.get("/api/products", products),
        web.get("/api/product-image/{id}", product_image),
        web.get("/api/counterparties", counterparties),
        web.post("/api/counterparties", new_counterparty),
        web.get("/api/stock", stock),
        web.get("/api/stock-matrix", stock_matrix_view),
        web.get("/api/stock-table", stock_table_view),
        web.post("/api/viloyat/read", viloyat_read),
        web.post("/api/count/preview", count_preview),
        web.post("/api/count/apply", count_apply),
        web.get("/api/count/history", count_history),
        web.get("/api/sklad/list", sklad_list),
        web.post("/api/move/preview", move_preview),
        web.post("/api/move/apply", move_apply),
        web.post("/api/documents", create_doc),
        web.get("/api/history/own", history_own),
        web.get("/api/history/moysklad", history_moysklad),
    ])
    from .ship_api import register as register_ship   # aylanma import bo'lmasligi uchun shu yerda
    register_ship(app)
    from .vanna_api import register as register_vanna
    register_vanna(app)
    from .makro_api import register as register_makro
    register_makro(app)
    return app
