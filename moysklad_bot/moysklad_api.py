"""
moysklad_api.py — MoySklad JSON API 1.2 bilan ishlovchi asosiy modul.

Qo'llab-quvvatlanadigan amallar:
  - Tashkilot / ombor ro'yxati
  - Maxsus maydonlar (masalan "Тип оплаты") va ularning variantlari
  - Mahsulot qidirish (nom / artikul / shtrix-kod)
  - Kontragent qidirish va yaratish
  - Ombor qoldig'i (stock)
  - Hujjat yaratish: Приёмка (supply), Отгрузка (demand), Списание (loss)
"""
import asyncio
import collections
import json
import time
import re
import logging

import aiohttp
from urllib.parse import urljoin

from config import MOYSKLAD_TOKEN, MOYSKLAD_BASE_URL

logger = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=30)


class MoySkladError(Exception):
    """MoySklad API xatoligi uchun maxsus istisno."""


class MoySkladNotFound(MoySkladError):
    """404: so'ralgan obyekt (yoki spravochnik) MoySklad'da yo'q."""


class MoySkladRateLimit(MoySkladError):
    """429: so'rovlar limiti — qayta urinishlardan keyin ham. Biroz kutib yana urinsa bo'ladi."""


def _headers() -> dict:
    # Accept-Encoding qo'shilmaydi: aiohttp o'zi gzip'ni boshqaradi.
    return {
        "Authorization": f"Bearer {MOYSKLAD_TOKEN}",
        "Content-Type": "application/json;charset=utf-8",
        "Accept": "application/json;charset=utf-8",
    }


def _last_segment(href: str) -> str:
    return href.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]


def entity_id(row: dict) -> str:
    """MoySklad obyektining ID sini meta.href dan ajratib oladi."""
    return _last_segment(row["meta"]["href"])


def _api_message(text: str) -> str:
    """MoySklad xato javobidan o'qiladigan xabarni ajratadi (bo'lsa)."""
    try:
        errors = json.loads(text).get("errors") or []
        return "; ".join(e.get("error", "") for e in errors if e.get("error"))
    except (ValueError, AttributeError):
        return ""


_STATUS_MESSAGES = {
    401: "MoySklad token noto'g'ri yoki muddati o'tgan (401).",
    403: "Bu amal uchun ruxsat yo'q (403).",
    404: "So'ralgan obyekt topilmadi (404).",
    429: "So'rovlar limiti oshib ketdi, biroz kuting (429).",
}


# Bitta umumiy sessiya: ulanishlar qayta ishlatiladi. Har so'rovda yangi xavfsiz aloqa (TLS)
# o'rnatilmaydi — bu uzoq serverga (Rossiya) ulanishda eng katta vaqt yo'qotish edi.
_session: aiohttp.ClientSession | None = None
_session_loop: asyncio.AbstractEventLoop | None = None


def _get_session() -> aiohttp.ClientSession:
    global _session, _session_loop
    loop = asyncio.get_running_loop()
    if _session is None or getattr(_session, "closed", False) or _session_loop is not loop:
        _session = aiohttp.ClientSession(
            timeout=_TIMEOUT,
            # keepalive_timeout qisqa: MoySklad yopib qo'ygan eski ulanishga tushib qolmaslik uchun
            connector=aiohttp.TCPConnector(limit=20, ttl_dns_cache=300, keepalive_timeout=15),
        )
        _session_loop = loop
    return _session


async def close_session() -> None:
    """Umumiy sessiyani yopadi (bot to'xtaganda chaqiriladi)."""
    global _session
    session, _session = _session, None
    if session is not None and not getattr(session, "closed", False) \
            and _session_loop is asyncio.get_running_loop():
        await session.close()


# Vaqtinchalik xatolar: MoySklad "Service Unavailable" va shunga o'xshash holatlar o'zi tuzaladi.
# Faqat GET (o'qish) qayta uriniladi — POST/PUT ni takrorlash hujjatni ikki marta yaratib qo'yishi mumkin.
_RETRY_STATUSES = {429, 502, 503, 504}
_RETRY_DELAYS = (0.5, 1.5, 3.0)      # soniya; har bir qayta urinishdan oldin kutish
# 429 (so'rovlar limiti): so'rov MoySklad tomonidan umuman bajarilmaydi, shuning uchun POST/PUT ni ham xavfsiz takrorlash mumkin.
_RATE_LIMIT_DELAYS = (2.0, 5.0, 10.0)
_MAX_PARALLEL = 3                     # MoySklad bir vaqtda 5 tadan ortiq so'rovga ruxsat bermaydi (45 ta / 3 soniya)
_sems: dict[int, asyncio.Semaphore] = {}


def _sem() -> asyncio.Semaphore:
    """Hamma MoySklad so'rovlari uchun umumiy navbat (event loop'ga bog'langan)."""
    loop = id(asyncio.get_running_loop())
    if loop not in _sems:
        _sems.clear()
        _sems[loop] = asyncio.Semaphore(_MAX_PARALLEL)
    return _sems[loop]


# Tezlik cheklovi: MoySklad 3 soniyada 45 ta so'rovdan ko'pini 429 bilan qaytaradi. Biz 3 soniyada 36 tadan
# oshirmaymiz; 429 kelsa hamma so'rovlar birga (bittasi emas) Retry-After tugaguncha kutadi.
RATE_WINDOW, RATE_MAX = 3.0, 15          # ≤5 so'rov/soniya: MoySklad limiti (45/3 s) butun hisobga umumiy
_stamps: dict[int, list[float]] = {}
_pause_until = {"t": 0.0}


_log: "collections.deque[tuple[float, str, int]]" = collections.deque(maxlen=5000)   # (vaqt, yo'l, holat)


def _path_key(url: str) -> str:
    path = url.split("/api/remap/1.2", 1)[-1].split("?", 1)[0]
    parts = [p for p in path.split("/") if p]
    keep = [p for p in parts[:3] if not (len(p) >= 30 and "-" in p)]   # id larsiz: /entity/customerorder
    return "/" + "/".join(keep[:2] if len(keep) > 1 else keep)


last_429: dict = {}       # oxirgi 429: qaysi limit (MoySklad xato kodi), qayerda, qachon — /oqish uchun


def _note_429(path: str, text: str, headers) -> None:
    code, msg = None, ""
    try:
        err = (json.loads(text or "{}").get("errors") or [{}])[0]
        code, msg = err.get("code"), str(err.get("error") or "")
    except (ValueError, AttributeError, IndexError):
        pass
    last_429.clear()
    last_429.update({"t": time.time(), "path": _path_key(path), "code": code, "msg": msg[:160],
                     "interval": headers.get("X-Lognex-Retry-TimeInterval"),
                     "remaining": headers.get("X-RateLimit-Remaining")})


def stats(minutes: float = 10) -> dict:
    """So'nggi daqiqalardagi MoySklad so'rovlari: jami, 429 soni, eng ko'p chaqirilgan yo'llar (/oqish uchun)."""
    since = time.time() - minutes * 60
    rows = [r for r in _log if r[0] >= since]
    by: dict[str, int] = {}
    for _, k, _st in rows:
        by[k] = by.get(k, 0) + 1
    top = sorted(by.items(), key=lambda x: -x[1])[:4]
    return {"total": len(rows), "r429": sum(1 for r in rows if r[2] == 429), "top": top, "minutes": minutes,
            "last_429": dict(last_429)}


async def _throttle() -> None:
    loop = asyncio.get_running_loop()
    st = _stamps.setdefault(id(loop), [])
    while True:
        now = loop.time()
        if _pause_until["t"] > now:
            await asyncio.sleep(_pause_until["t"] - now)
            continue
        while st and now - st[0] > RATE_WINDOW:
            st.pop(0)
        if len(st) < RATE_MAX:
            st.append(now)
            return
        await asyncio.sleep(max(0.01, RATE_WINDOW - (now - st[0])))


def _retry_after(resp) -> float | None:
    """MoySklad 429 da kutish vaqtini millisekundda beradi (X-Lognex-Retry-After); bo'lmasa None."""
    for h in ("X-Lognex-Retry-After", "Retry-After"):
        v = (getattr(resp, "headers", None) or {}).get(h)
        try:
            if v is not None:
                secs = float(v) / (1000 if h.startswith("X-Lognex") else 1)
                return min(max(secs, 0.0), 15.0)
        except ValueError:
            pass
    return None


async def _request(method: str, path: str, *, params: dict | None = None,
                   json_body: dict | None = None, retry_429: bool = True) -> dict:
    """MoySklad API'ga umumiy so'rov. Xatoliklarni MoySkladError ga aylantiradi.
    O'qish (GET) so'rovlari vaqtinchalik xatoda (503, 502, 504, 429, tarmoq) bir necha marta qayta uriniladi."""
    url = path if path.startswith("http") else f"{MOYSKLAD_BASE_URL}{path}"
    retries = _RETRY_DELAYS if method.upper() == "GET" else ()
    attempt = rl_attempt = 0
    while True:
        wait_429 = None
        try:
            await _throttle()
            async with _sem(), _get_session().request(
                method, url, headers=_headers(), params=params, json=json_body
            ) as resp:
                text = await resp.text()
                status = resp.status
                _log.append((time.time(), _path_key(url), status))
                if status == 429:
                    wait_429 = _retry_after(resp)
                    _note_429(path, text, getattr(resp, "headers", None) or {})
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            if attempt < len(retries):
                logger.warning("MoySklad aloqa xatosi (%s), qayta urinish %s/%s: %s",
                               path, attempt + 1, len(retries), e)
                await asyncio.sleep(retries[attempt])
                attempt += 1
                continue
            logger.error("MoySklad bilan aloqa xatosi: %s", e)
            raise MoySkladError("MoySklad bilan aloqa o'rnatib bo'lmadi, keyinroq urinib ko'ring.") from e

        if status == 429 and not retry_429:
            if wait_429:
                loop_t = asyncio.get_running_loop().time()
                _pause_until["t"] = max(_pause_until["t"], loop_t + wait_429)
            break
        if status == 429 and rl_attempt < len(_RATE_LIMIT_DELAYS):
            delay = max(wait_429 or 0.0, _RATE_LIMIT_DELAYS[rl_attempt])
            if _RATE_LIMIT_DELAYS[rl_attempt] == 0:             # testlar uchun: kutmasdan
                delay = 0
            logger.warning("MoySklad 429 (%s), %.1f s kutilmoqda (%s/%s)", path, delay, rl_attempt + 1, len(_RATE_LIMIT_DELAYS))
            if delay:
                loop_t = asyncio.get_running_loop().time()
                _pause_until["t"] = max(_pause_until["t"], loop_t + delay)   # boshqa so'rovlar ham kutadi
            await asyncio.sleep(delay)
            rl_attempt += 1
            continue
        if status in _RETRY_STATUSES and status != 429 and attempt < len(retries):
            # 1-urinish odatda yordam beradi: ogohlantirish emas, oddiy INFO; 2-urinishdan boshlab WARNING
            logger.log(logging.INFO if attempt == 0 else logging.WARNING,
                       "MoySklad %s (%s), qayta urinish %s/%s", status, path, attempt + 1, len(retries))
            await asyncio.sleep(retries[attempt])
            attempt += 1
            continue
        break

    if status >= 400:
        logger.error("MoySklad xato %s (%s): %s", status, path, text[:500])
        if status == 404:
            raise MoySkladNotFound(_STATUS_MESSAGES[404])
        if status == 429:
            raise MoySkladRateLimit(_STATUS_MESSAGES[429])
        if status in _STATUS_MESSAGES:
            raise MoySkladError(_STATUS_MESSAGES[status])
        if status in (502, 503, 504):
            raise MoySkladError(f"MoySklad hozir vaqtincha ishlamayapti ({status}), birozdan keyin urinib ko'ring.")
        detail = _api_message(text)
        raise MoySkladError(f"MoySklad xatosi ({status})" + (f": {detail}" if detail else "."))
    if not text:
        return {}
    try:
        return json.loads(text)
    except ValueError as e:
        raise MoySkladError("MoySklad kutilmagan javob qaytardi.") from e


# ----------------------------------------------------------------------
# META yordamchisi — MoySklad'da obyektlar bir-biriga "meta" orqali bog'lanadi
# ----------------------------------------------------------------------
# Ro'yxatni sahifalab o'qish: har sahifa o'qilgach darrov qaytariladi, butun ro'yxat xotirada yig'ilmaydi.
# 1000 talik sahifa (bir necha MB JSON) Render'ning 512 MB xotirasida bir necha marta OOM'ga olib kelgan.
PAGE_SIZE = 200


async def iter_rows(path: str, params: dict | None = None, page_size: int | None = None):
    """GET ro'yxatni sahifama-sahifa beradi (async generator): `async for page in iter_rows(...)`.
    Chaqiruvchi har sahifani kerakli kichik maydonlarga qisqartirib oladi, xom qatorlar saqlanmaydi."""
    size = page_size or PAGE_SIZE
    off = 0
    while True:
        rows = (await _request("GET", path, params={**(params or {}), "limit": size, "offset": off})).get("rows") or []
        if rows:
            yield rows
        if len(rows) < size:
            return
        off += size


def make_meta(entity_type: str, obj_id: str) -> dict:
    """Berilgan obyekt uchun MoySklad 'meta' havolasini quradi."""
    return {
        "meta": {
            "href": f"{MOYSKLAD_BASE_URL}/entity/{entity_type}/{obj_id}",
            "type": entity_type,
            "mediaType": "application/json",
        }
    }


# ----------------------------------------------------------------------
# Tashkilot, ombor va maxsus maydonlar
# ----------------------------------------------------------------------
async def list_organizations() -> list[dict]:
    data = await _request("GET", "/entity/organization", params={"limit": 100})
    return data.get("rows", [])


async def list_stores() -> list[dict]:
    data = await _request("GET", "/entity/store", params={"limit": 100})
    return data.get("rows", [])


async def list_attributes(doc_type: str) -> list[dict]:
    """Hujjat turining maxsus maydonlari (supply | demand | loss)."""
    data = await _request("GET", f"/entity/{doc_type}/metadata/attributes",
                          params={"limit": 100})
    return data.get("rows", [])


def custom_entity_id(href: str) -> str | None:
    """Spravochnik (customentity) ID sini meta href dan ajratadi.
    Mumkin bo'lgan ko'rinishlar:
      .../context/companysettings/metadata/customEntities/{id}
      .../entity/customentity/{id}
      .../entity/customentity/{id}/metadata      <- oxirgi bo'lak "metadata" bo'lishi mumkin!
    ID topilmasa None qaytaradi."""
    parts = [p for p in href.split("?", 1)[0].split("/") if p]
    while parts and parts[-1].lower() == "metadata":
        parts.pop()
    if not parts or parts[-1].lower() in ("customentity", "customentities", "entity", "companysettings"):
        return None
    return parts[-1]


async def list_custom_entity_values(custom_entity_href: str) -> list[dict]:
    """Справочник (customentity) qiymatlari — dropdown variantlari."""
    ce_id = custom_entity_id(custom_entity_href)
    if ce_id is None:
        # href ichida ID yo'q: spravochnik metadatasini o'qib, elementlar manzilini undan olamiz
        meta = await _request("GET", custom_entity_href)
        ce_id = custom_entity_id(((meta.get("entityMeta") or {}).get("href")) or "") or meta.get("id")
        if not ce_id:
            raise MoySkladNotFound("Spravochnik ID si aniqlanmadi.")
    data = await _request("GET", f"/entity/customentity/{ce_id}", params={"limit": 100})
    return data.get("rows", [])


# ----------------------------------------------------------------------
# Qidiruv: mahsulot va kontragent
# ----------------------------------------------------------------------
async def list_documents(doc_type: str, limit: int = 20, offset: int = 0) -> list[dict]:
    """MoySklad'dagi oxirgi hujjatlar (yangisi birinchi). supply/demand uchun kontragent nomi ham keladi."""
    params: dict = {"limit": limit, "offset": offset, "order": "moment,desc"}
    if doc_type in ("supply", "demand", "customerorder"):
        params["expand"] = "agent"
    data = await _request("GET", f"/entity/{doc_type}", params=params)
    return data.get("rows", [])


async def search_products(query: str, limit: int = 5) -> list[dict]:
    """Mahsulotni nom / artikul / shtrix-kod bo'yicha qidiradi."""
    data = await _request("GET", "/entity/product",
                          params={"search": query, "limit": limit})
    return data.get("rows", [])


_MAX_IMAGE_BYTES = 3 * 1024 * 1024
_REDIRECTS = {301, 302, 303, 307, 308}


async def fetch_product_image(product_id: str) -> tuple[bytes, str] | None:
    """Mahsulotning birinchi rasmini (kichraytirilgan ko'rinishi) yuklab oladi: (bayt, content-type).
    Rasm yo'q bo'lsa None. MoySklad rasmni token bilan beradi va vaqtinchalik (imzolangan) manzilga yo'naltiradi:
    yo'naltirishni qo'lda bajaramiz — token begona serverga ketib qolmasligi uchun."""
    data = await _request("GET", f"/entity/product/{product_id}/images", params={"limit": 1})
    rows = data.get("rows") or []
    if not rows:
        return None
    r = rows[0]
    url = ((r.get("miniature") or {}).get("href") or (r.get("tiny") or {}).get("href")
           or (r.get("meta") or {}).get("downloadHref"))
    if not url:
        return None
    session = _get_session()
    try:
        for _ in range(4):
            headers = {"Authorization": f"Bearer {MOYSKLAD_TOKEN}"} if _MS_HOST.match(url) else {}
            async with session.get(url, headers=headers, allow_redirects=False) as resp:
                if resp.status in _REDIRECTS and resp.headers.get("Location"):
                    url = urljoin(url, resp.headers["Location"])
                    continue
                if resp.status == 200:
                    img = await _read_image(resp)
                    if img is None:
                        raise MoySkladError("Rasm yaroqsiz yoki juda katta.")
                    return img
                if resp.status in (404, 403):
                    return None                    # rasm haqiqatan yo'q
                raise MoySkladError(f"Rasm yuklanmadi ({resp.status}).")
        raise MoySkladError("Rasm yuklanmadi (juda ko'p yo'naltirish).")
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.warning("Mahsulot rasmini yuklab bo'lmadi (%s): %s", product_id, e)
        raise MoySkladError("Rasm yuklanmadi.") from e


async def _read_body(resp, limit: int) -> bytes | None:
    """Javob tanasini to'liq o'qiydi (content.read(n) faqat bir bo'lakni qaytaradi — fayl kesilib qolardi)."""
    buf = bytearray()
    async for chunk in resp.content.iter_chunked(64 * 1024):
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


async def _read_image(resp) -> tuple[bytes, str] | None:
    ctype = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
    if not ctype.startswith("image/"):
        return None
    body = await _read_body(resp, _MAX_IMAGE_BYTES)
    return None if body is None else (body, ctype)


# ----------------------------------------------------------------------
# CHOP ETISH SHAKLLARI (nakladnoy) — MoySklad'ning o'z shabloni bo'yicha PDF
# ----------------------------------------------------------------------
# Token FAQAT MoySklad API manzillariga (…moysklad.ru/api/...) yuboriladi. Fayl saqlash (S3: /temp/..., prod-files...) manziliga
# yo'naltirilganda Authorization yuborilsa «Unsupported Authorization Type» (400) xatosi chiqadi — u manzil o'zi imzolangan.
_MS_HOST = re.compile(r"^https://([\w-]+\.)*moysklad\.ru/api/")
_MAX_PRINT_BYTES = 15 * 1024 * 1024


async def list_print_templates(entity: str) -> list[dict]:
    """Hujjat turi uchun chop etish shakllari: [{name, meta}] (tayyor + o'zingiz yaratgan shablonlar)."""
    out = []
    for kind in ("embeddedtemplate", "customtemplate"):
        try:
            data = await _request("GET", f"/entity/{entity}/metadata/{kind}")
        except MoySkladError:
            continue
        for r in data.get("rows", []) or []:
            if r.get("meta") and r.get("name"):
                out.append({"name": r["name"], "meta": r["meta"], "custom": kind == "customtemplate"})
    return out


async def export_print_pdf(entity: str, entity_id: str, template_meta: dict) -> bytes:
    """Hujjatni MoySklad'ning o'z shabloni bo'yicha PDF qilib oladi (saytdagi «Chop etish» bilan bir xil).
    MoySklad faylni yo'naltirish (307) orqali beradi: token faqat moysklad.ru manzillariga yuboriladi."""
    session = _get_session()
    url = f"{MOYSKLAD_BASE_URL}/entity/{entity}/{entity_id}/export/"
    body = {"template": {"meta": template_meta}, "extension": "pdf"}
    method, payload = "POST", body
    for _ in range(5):
        if not _MS_HOST.match(url):
            headers = {}
        elif method == "POST":
            headers = _headers()
        else:                                   # yuklab olish: JSON sarlavhalarisiz
            headers = {"Authorization": f"Bearer {MOYSKLAD_TOKEN}", "Accept": "application/pdf,*/*"}
        try:
            async with session.request(method, url, headers=headers, json=payload, allow_redirects=False) as resp:
                if resp.status in _REDIRECTS and resp.headers.get("Location"):
                    url = urljoin(url, str(resp.headers["Location"]))
                    method, payload = "GET", None
                    continue
                if resp.status == 200:
                    data = await _read_body(resp, _MAX_PRINT_BYTES)
                    logger.info("MoySklad PDF: %s bayt, %s", len(data or b""), resp.headers.get("Content-Type"))
                    if data and data[:4] == b"%PDF" and b"%%EOF" in data[-2048:]:
                        return data
                    logger.error("MoySklad PDF yaroqsiz: %s bayt, boshi=%r, oxiri=%r",
                                 len(data or b""), (data or b"")[:40], (data or b"")[-40:])
                    raise MoySkladError("MoySklad PDF o'rniga boshqa narsa qaytardi.")
                text = (await resp.text())[:300]
                logger.error("MoySklad chop etish xatosi %s: %s", resp.status, text)
                raise MoySkladError(f"MoySklad nakladnoyni tayyorlab bermadi ({resp.status}).")
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise MoySkladError("MoySklad bilan aloqa o'rnatib bo'lmadi, keyinroq urinib ko'ring.") from e
    raise MoySkladError("MoySklad nakladnoyni tayyorlab bermadi (juda ko'p yo'naltirish).")


async def search_counterparty(query: str, limit: int = 5) -> list[dict]:
    """Kontragentni (mijoz/postavshik) nomi bo'yicha qidiradi."""
    data = await _request("GET", "/entity/counterparty",
                          params={"search": query, "limit": limit})
    return data.get("rows", [])


async def create_counterparty(name: str, extra: dict | None = None) -> dict:
    """Yangi kontragent yaratadi (qidiruvda topilmaganda). extra — qo'shimcha maydonlar (actualAddress, description, tags...)."""
    return await _request("POST", "/entity/counterparty", json_body={**(extra or {}), "name": name})


# ----------------------------------------------------------------------
# Qoldiq (stock)
# ----------------------------------------------------------------------
async def get_stock(product_id: str | None = None, store_id: str | None = None) -> list[dict]:
    """Ombor qoldig'i hisoboti. Filtr MoySklad talabiga ko'ra `filter` parametri orqali."""
    filters = []
    if product_id:
        filters.append(f"product={MOYSKLAD_BASE_URL}/entity/product/{product_id}")
    if store_id:
        filters.append(f"store={MOYSKLAD_BASE_URL}/entity/store/{store_id}")
    params = {"filter": ";".join(filters)} if filters else None
    data = await _request("GET", "/report/stock/all", params=params)
    return data.get("rows", [])


def total_stock(rows: list[dict]) -> float:
    """Hisobot qatorlaridagi qoldiqlar yig'indisi."""
    total = sum((r.get("stock") or 0) for r in rows)
    return int(total) if float(total).is_integer() else total


def _pt_key(pt: dict | None) -> str:
    return ((pt or {}).get("name") or "").strip().lower()


def prices_by_type(product: dict) -> dict[str, float]:
    """Mahsulotning barcha sotuv narxlari: {narx turi nomi (kichik harf): narx}."""
    return {_pt_key(sp.get("priceType")): (sp.get("value", 0) or 0) / 100
            for sp in product.get("salePrices") or [] if sp.get("priceType")}


def price_for_type(product: dict, price_type: str | None) -> float | None:
    """Kontragentning narx turi bo'yicha narx. Mahsulotda bunday narx turi bo'lmasa — None."""
    if not price_type:
        return None
    return prices_by_type(product).get(price_type.strip().lower())


def get_product_price(product: dict) -> float:
    """Mahsulotning birinchi sotuv narxini qaytaradi.
    MoySklad narxni eng kichik birlikda (tiyin) saqlaydi, shuning uchun 100 ga bo'lamiz."""
    sale_prices = product.get("salePrices") or []
    if sale_prices:
        return (sale_prices[0].get("value", 0) or 0) / 100
    return 0.0


# ----------------------------------------------------------------------
# HUJJAT YARATISH
# ----------------------------------------------------------------------
def _build_positions(items: list[dict]) -> list[dict]:
    """items = [{"product_id", "quantity", "price"(so'mda, ixtiyoriy)}] -> positions."""
    positions = []
    for it in items:
        pos = {
            "quantity": it["quantity"],
            "assortment": make_meta("product", it["product_id"]),
        }
        if it.get("price") is not None:
            pos["price"] = int(round(float(it["price"]) * 100))
        positions.append(pos)
    return positions


async def replace_positions(doc_type: str, doc_id: str, items: list[dict]) -> None:
    """Hujjat qatorlarini yangisiga almashtiradi (guruhdagi xabar tahrirlanganda, siz tasdiqlasangiz).
    Yangilarini qo'shib bo'lmasa eski qatorlar qaytariladi."""
    base = f"/entity/{doc_type}/{doc_id}/positions"
    old = (await _request("GET", base, params={"limit": 1000})).get("rows") or []
    if old:
        await _request("POST", base + "/delete", json_body=[{"meta": r["meta"]} for r in old])
    try:
        await _request("POST", base, json_body=_build_positions(items))
    except MoySkladError:
        if old:
            back = [{"quantity": r.get("quantity", 1), "assortment": {"meta": (r.get("assortment") or {}).get("meta")},
                     **({"price": r["price"]} if "price" in r else {})} for r in old]
            try:
                await _request("POST", base, json_body=back)
            except MoySkladError:
                logger.exception("Eski qatorlarni qaytarib bo'lmadi: %s %s", doc_type, doc_id)
        raise


def payment_attribute(attr_meta: dict, value_meta: dict) -> dict:
    """Hujjatning "Тип оплаты" (справочник) maydoni uchun attributes elementi."""
    return {"meta": attr_meta, "value": {"meta": value_meta}}


async def create_document(doc_type: str, organization_id: str, store_id: str,
                          items: list[dict], agent_id: str | None = None,
                          description: str = "",
                          attributes: list[dict] | None = None,
                          moment: str | None = None,
                          state_meta: dict | None = None,
                          extra: dict | None = None) -> dict:
    """
    Universal hujjat yaratuvchi. moment — hujjat sanasi/soati (MoySklad vaqti, "YYYY-MM-DD HH:MM:SS"); bo'sh = hozir.
      doc_type: "supply" (kirim) | "demand" (chiqim) | "loss" (списание) | "enter" (оприходование) | "customerorder" (zakaz pokupatelya)
      agent_id: kontragent (supply/demand/customerorder uchun majburiy, loss uchun shart emas)
      attributes: maxsus maydonlar [{"meta": attr_meta, "value": {"meta": value_meta}}]
      extra: hujjatga qo'shimcha maydonlar (masalan {"deliveryPlannedMoment": "2026-12-14 12:00:00"})
    """
    if doc_type not in ("supply", "demand", "loss", "enter", "customerorder"):
        raise MoySkladError(f"Noma'lum hujjat turi: {doc_type}")
    body: dict = {
        "organization": make_meta("organization", organization_id),
        "store": make_meta("store", store_id),
        "positions": _build_positions(items),
    }
    if description:
        body["description"] = description
    if moment:
        body["moment"] = moment
    if attributes:
        body["attributes"] = attributes
    if state_meta:
        body["state"] = {"meta": state_meta}
    if extra:
        body.update(extra)
    if doc_type in ("supply", "demand", "customerorder"):
        if not agent_id:
            raise MoySkladError("Ushbu hujjat uchun kontragent (agent) ko'rsatilishi shart.")
        body["agent"] = make_meta("counterparty", agent_id)

    logger.info("Hujjat yaratilmoqda: %s", doc_type)
    return await _request("POST", f"/entity/{doc_type}", json_body=body)


_TASH_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})")


def tashkent_to_moysklad(value: str | None) -> str | None:
    """Toshkent vaqti ("2026-11-25T18:30") -> MoySklad vaqti (Moskva, UTC+3, 2 soat orqada). Noto'g'ri qiymat — ValueError."""
    if not value:
        return None
    m = _TASH_RE.match(str(value).strip())
    if not m:
        raise ValueError("Sana/soat formati noto'g'ri.")
    y, mo, d, h, mi = map(int, m.groups())
    from datetime import datetime, timedelta
    try:
        t = datetime(y, mo, d, h, mi) - timedelta(hours=2)
    except ValueError:
        raise ValueError("Sana/soat noto'g'ri.") from None
    if not (2000 <= t.year <= 2100):
        raise ValueError("Sana noto'g'ri.")
    return t.strftime("%Y-%m-%d %H:%M:00")


# ----------------------------------------------------------------------
# Webhook'lar (avto-otgruzka uchun)
# ----------------------------------------------------------------------
async def list_webhooks() -> list[dict]:
    data = await _request("GET", "/entity/webhook", params={"limit": 100})
    return data.get("rows", [])


async def create_webhook(url: str, action: str, entity_type: str) -> dict:
    return await _request(
        "POST", "/entity/webhook",
        json_body={"url": url, "action": action, "entityType": entity_type},
    )


async def delete_webhook(webhook_id: str) -> None:
    await _request("DELETE", f"/entity/webhook/{webhook_id}")
