"""salesdoc_api.py — Sales Doctor (SalesDoc) API v2 bilan ishlash. aiogram'siz (testlanadi).

API: bitta manzil  POST https://<server>/api/v2 , JSON, amal nomi tanadagi «method» maydonida.
Kirish: «login» amali login+parol bilan userId va token qaytaradi; keyingi so'rovlar «auth» blokini olib yuradi.
Diqqat: SalesDoc'da token har qurilma uchun bitta — shu login bilan boshqa joydan kirilsa eski token o'ladi.
Shuning uchun bot uchun ALOHIDA API foydalanuvchisi ochish kerak (agentlar yoki adminning o'z logini emas).

Sozlamalar (Render → Environment): SALESDOC_URL, SALESDOC_LOGIN, SALESDOC_PASSWORD.
Parol hech qayerga yozilmaydi va logga chiqmaydi.
"""
from __future__ import annotations

import asyncio
import json
import logging

import aiohttp

import config

logger = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=60)
SET_BATCH = 250          # SET so'rovidagi bir guruhga eng ko'p qator (hujjatdagi standart)
SET_PAUSE = 1.1          # setStock: 5 soniyada 5 tadan ko'p so'rov bo'lmasin
PAGE = 1000

_auth: dict | None = None        # {"userId": ..., "token": ...}
_lock: asyncio.Lock | None = None


class SalesDocError(Exception):
    """SalesDoc xatosi (status != true yoki HTTP xato). code — HTTP kod (bo'lsa)."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def configured() -> bool:
    return bool(config.SALESDOC_URL and config.SALESDOC_LOGIN and config.SALESDOC_PASSWORD)


def endpoint() -> str:
    base = config.SALESDOC_URL.strip().rstrip("/")
    if base and not base.startswith("http"):
        base = "https://" + base
    if base.endswith("/api/v2"):
        return base
    return base + "/api/v2"


async def _post(body: dict) -> dict:
    """Bitta so'rov. Javob {"status": true, "result": ...} bo'lmasa SalesDocError."""
    async with aiohttp.ClientSession(timeout=_TIMEOUT) as s:
        async with s.post(endpoint(), json=body) as r:
            raw = await r.text()
            try:
                data = json.loads(raw)
            except ValueError:
                data = None
            if r.status >= 400 or not isinstance(data, dict):
                logger.warning("SalesDoc %s: HTTP %s, javob: %s", body.get("method"), r.status, raw[:200].replace("\n", " "))
                msg = ""
                if isinstance(data, dict):
                    msg = str(data.get("error") or data.get("message") or data.get("result") or "")
                raise SalesDocError(msg or f"HTTP {r.status}", r.status)
    if data.get("status") is not True:
        err = data.get("error") or data.get("message") or data.get("result") or "status=false"
        code = data.get("code") if isinstance(data.get("code"), int) else None
        raise SalesDocError(str(err)[:300], code)
    return data


def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


async def login(force: bool = False) -> dict:
    global _auth
    async with _get_lock():
        if _auth and not force:
            return _auth
        if not configured():
            raise SalesDocError("SALESDOC_URL / SALESDOC_LOGIN / SALESDOC_PASSWORD berilmagan")
        data = await _post({"method": "login",
                            "auth": {"login": config.SALESDOC_LOGIN, "password": config.SALESDOC_PASSWORD}})
        res = data.get("result") or {}
        if not res.get("userId") or not res.get("token"):
            raise SalesDocError("login javobida userId/token yo'q")
        _auth = {"userId": res["userId"], "token": res["token"]}
        logger.info("SalesDoc: kirildi (userId=%s)", res["userId"])
        return _auth


def forget_token() -> None:
    global _auth
    _auth = None


async def call(method: str, params: dict | None = None, data=None) -> dict:
    """Token bilan so'rov; 401 bo'lsa bir marta qayta kiradi."""
    for attempt in (1, 2):
        auth = await login(force=attempt == 2)
        body: dict = {"method": method, "auth": auth}
        if params:
            body["params"] = params
        if data is not None:
            body["data"] = data
        try:
            return await _post(body)
        except SalesDocError as e:
            if e.code == 401 and attempt == 1:
                forget_token()
                continue
            if e.code == 429:
                await asyncio.sleep(5)
                if attempt == 1:
                    continue
            raise
    raise SalesDocError("so'rov bajarilmadi")   # pragma: no cover


async def get_warehouses() -> list[dict]:
    data = await call("getWarehouse")
    return list((data.get("result") or {}).get("warehouse") or [])


async def get_stock() -> list[dict]:
    """Barcha omborlar qoldig'i: [{SD_id, code_1C, name, active, products: [{SD_id, code_1C, name, quantity}]}].
    Sahifalar birlashtiriladi (bir ombor bir necha sahifada kelsa ham)."""
    merged: dict[str, dict] = {}
    page = 1
    while True:
        data = await call("getStock", params={"limit": PAGE, "page": page})
        whs = (data.get("result") or {}).get("warehouse") or []
        rows = 0
        for w in whs:
            key = str(w.get("SD_id") or w.get("CS_id") or w.get("name"))
            m = merged.setdefault(key, {**{k: v for k, v in w.items() if k != "products"}, "products": []})
            prods = w.get("products") or []
            m["products"] += prods
            rows += len(prods)
        pg = data.get("pagination") or {}
        total = int(pg.get("total") or 0)
        limit = int(pg.get("limit") or PAGE)
        if not whs or not total or page * limit >= total or page >= 50:
            break
        page += 1
    return list(merged.values())


async def set_stock(warehouse_sd_id: str, products: list[dict]) -> int:
    """Omborga qoldiq yozadi (inventarizatsiya). Faqat berilgan mahsulotlar o'zgaradi: dont_zero_others=true.
    products: [{"SD_id": ..., "quantity": float ≥ 0}]. Qaytaradi: yuborilgan qatorlar soni."""
    sent = 0
    for i in range(0, len(products), SET_BATCH):
        part = products[i:i + SET_BATCH]
        await call("setStock", data={"warehouse": [{
            "SD_id": warehouse_sd_id, "dont_zero_others": True,
            "products": [{"SD_id": p["SD_id"], "quantity": max(0.0, float(p["quantity"]))} for p in part]}]})
        sent += len(part)
        if i + SET_BATCH < len(products):
            await asyncio.sleep(SET_PAUSE)
    return sent


async def get_orders(date_from: str, date_to: str, statuses: list[int]) -> list[dict]:
    """Buyurtmalar (getOrder): buyurtma sanasi [date_from, date_to] (YYYY-MM-DD), berilgan holatlar, hamma agentlar.
    Sahifalar birlashtiriladi."""
    out: list[dict] = []
    page = 1
    while True:
        data = await call("getOrder", params={"limit": 200, "page": page, "filter": {
            "agent": "all", "include": "all", "status": list(statuses),
            "period": {"date": {"from": date_from, "to": date_to}}}})
        rows = (data.get("result") or {}).get("order") or []
        out += rows
        pg = data.get("pagination") or {}
        total = int(pg.get("total") or 0)
        limit = int(pg.get("limit") or 200)
        if not rows or not total or page * limit >= total or page >= 100:
            break
        page += 1
    return out
