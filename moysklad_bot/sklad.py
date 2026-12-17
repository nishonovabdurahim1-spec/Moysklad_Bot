"""sklad.py — skladchi roli: xoztovarlar qoldig'ini to'g'rilab yuritadigan ishchi.

Skladchi Mini App'da faqat ikkita bo'limni ko'radi:
  - «Sanash»: o'z omborida, faqat ruxsat etilgan guruh(lar)dagi mahsulotlar; haqiqiy sonni yozadi yoki
    «Tugadi» (0) bosadi — bot farqni Списание / Оприходование qiladi (counting.py);
  - «Abarot»: filiallar kun bo'yicha nima olgani (narxsiz, zakazni ochmaydi).
Narx, qarz, zakaz, hujjat va admin buyruqlari unga yopiq (server 403 qaytaradi).

Sozlamalar (admin botda /skladchi bilan o'zgartiradi, .env dagi qiymat boshlang'ich bo'ladi):
  SKLADCHI_IDS — skladchilarning Telegram ID'lari;
  SKLAD_GURUH  — MoySklad mahsulot guruhi(lar)i nomi, vergul bilan (bo'sh = barcha mahsulotlar);
  SKLAD_OMBOR  — ombor nomi (qismi) yoki ID, vergul bilan (bo'sh = barcha omborlar).
"""
import asyncio
import time

import config
import database
import moysklad_api as api

_K_IDS, _K_GROUPS, _K_STORES = "sklad_ids", "sklad_groups", "sklad_stores"


def _split(raw: str | None) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def _db(key: str) -> str | None:
    try:
        return database.vil_meta_get(key)
    except Exception:          # baza hali yaratilmagan (testlar, birinchi ishga tushish)
        return None


# ---------------- sozlamalar ----------------
def ids() -> set[int]:
    """Skladchilar: .env (SKLADCHI_IDS) + botda qo'shilganlar. Admin va Viloyat ishchilari bu rolga kirmaydi."""
    raw = _db(_K_IDS)
    extra = {int(x) for x in _split(raw) if x.lstrip("-").isdigit()} if raw is not None else set()
    removed = {int(x) for x in _split(_db(_K_IDS + "_off")) if x.lstrip("-").isdigit()}
    return ((config.SKLADCHI_IDS | extra) - removed) - config.ADMIN_IDS - config.WORKER_IDS


def add_id(uid: int) -> None:
    cur = {int(x) for x in _split(_db(_K_IDS)) if x.lstrip("-").isdigit()} | {uid}
    database.vil_meta_set(_K_IDS, ",".join(str(x) for x in sorted(cur)))
    off = {int(x) for x in _split(_db(_K_IDS + "_off")) if x.lstrip("-").isdigit()} - {uid}
    database.vil_meta_set(_K_IDS + "_off", ",".join(str(x) for x in sorted(off)))


def remove_id(uid: int) -> None:
    cur = {int(x) for x in _split(_db(_K_IDS)) if x.lstrip("-").isdigit()} - {uid}
    database.vil_meta_set(_K_IDS, ",".join(str(x) for x in sorted(cur)))
    if uid in config.SKLADCHI_IDS:           # .env dagisini ham o'chiq deb belgilaymiz
        off = {int(x) for x in _split(_db(_K_IDS + "_off")) if x.lstrip("-").isdigit()} | {uid}
        database.vil_meta_set(_K_IDS + "_off", ",".join(str(x) for x in sorted(off)))


def groups() -> list[str]:
    raw = _db(_K_GROUPS)
    return _split(raw) if raw is not None else list(config.SKLAD_GURUH)


def set_groups(names: list[str]) -> None:
    database.vil_meta_set(_K_GROUPS, ",".join(names))


def store_rules() -> list[str]:
    raw = _db(_K_STORES)
    return _split(raw) if raw is not None else list(config.SKLAD_OMBOR)


def set_stores(rules: list[str]) -> None:
    database.vil_meta_set(_K_STORES, ",".join(rules))


# ---------------- tekshiruvlar ----------------
def group_ok(path_name: str | None, wanted: list[str] | None = None) -> bool:
    """Mahsulot guruhi (MoySklad pathName, masalan «Хозтовары/Порошок») ruxsat etilganmi.
    Guruh ko'rsatilmagan bo'lsa — hammasi mumkin. Har bir bo'g'in bilan solishtiriladi (katta-kichik harf farqsiz)."""
    wanted = groups() if wanted is None else wanted
    if not wanted:
        return True
    parts = [p.strip().casefold() for p in (path_name or "").split("/") if p.strip()]
    return any(w.casefold() in p for w in wanted for p in parts)


def allowed_stores(stores: list[dict], rules: list[str] | None = None) -> list[dict]:
    """Katalogdagi omborlardan skladchiga ruxsat etilganlari (ID yoki nomining qismi bo'yicha)."""
    rules = store_rules() if rules is None else rules
    if not rules:
        return list(stores)
    low = [r.casefold() for r in rules]
    return [s for s in stores if s["id"] in rules or any(r in (s.get("name") or "").casefold() for r in low)]


_PATH_TTL = 600
_PATH_CACHE: dict[str, tuple[float, str]] = {}


async def product_paths(pids: list[str]) -> dict[str, str]:
    """Mahsulot ID -> guruh yo'li (pathName). 10 daqiqa eslab qolinadi."""
    sem = asyncio.Semaphore(3)
    out: dict[str, str] = {}

    async def one(pid: str) -> None:
        hit = _PATH_CACHE.get(pid)
        if hit and time.monotonic() - hit[0] < _PATH_TTL:
            out[pid] = hit[1]
            return
        async with sem:
            p = await api._request("GET", f"/entity/product/{pid}")
        out[pid] = p.get("pathName") or ""
        _PATH_CACHE[pid] = (time.monotonic(), out[pid])

    await asyncio.gather(*(one(p) for p in dict.fromkeys(pids)))
    return out


async def foreign_products(pids: list[str]) -> list[str]:
    """Ruxsat etilmagan guruhdagi mahsulotlar ID'lari (bo'sh ro'yxat = hammasi joyida)."""
    wanted = groups()
    if not wanted:
        return []
    paths = await product_paths(pids)
    return [pid for pid in pids if not group_ok(paths.get(pid), wanted)]


async def search(query: str, store_id: str, limit: int = 15) -> list[dict]:
    """Qidiruv: faqat ruxsat etilgan guruhdagi mahsulotlar va shu ombordagi qoldig'i."""
    wanted = groups()
    rows = await api.search_products(query, limit=50 if wanted else limit)
    rows = [p for p in rows if group_ok(p.get("pathName"), wanted)][:limit]
    for p in rows:
        _PATH_CACHE[api.entity_id(p)] = (time.monotonic(), p.get("pathName") or "")
    sem = asyncio.Semaphore(3)

    async def one(p: dict) -> dict:
        async with sem:
            st = await api.get_stock(product_id=api.entity_id(p), store_id=store_id)
        return {"id": api.entity_id(p), "name": p.get("name", "?"), "article": p.get("article", ""),
                "stock": api.total_stock(st)}

    return list(await asyncio.gather(*(one(p) for p in rows)))


async def _folders() -> list[dict]:
    """Barcha mahsulot guruhlari (200 tadan sahifalab)."""
    out, offset = [], 0
    while True:
        data = await api._request("GET", "/entity/productfolder", params={"limit": 200, "offset": offset})
        part = data.get("rows", [])
        out += part
        if len(part) < 200:
            return out
        offset += 200


def _folder_path(f: dict) -> str:
    return "/".join(x for x in ((f.get("pathName") or ""), f.get("name") or "") if x)


async def matching_folders(wanted: list[str] | None = None) -> list[dict]:
    """Ruxsat etilgan nomlarga mos MoySklad guruhlari: [{"href", "path"}]. Ichki guruhlar ham kiradi."""
    wanted = groups() if wanted is None else wanted
    if not wanted:
        return []
    # faqat eng yuqori mos guruh: ichki guruhlar hisobotda o'zi qo'shiladi (withSubFolders standart true)
    return [{"href": f["meta"]["href"], "path": _folder_path(f)} for f in await _folders()
            if group_ok(_folder_path(f), wanted) and not group_ok(f.get("pathName") or "", wanted)]


async def top_folders() -> list[str]:
    """Eng yuqori darajadagi guruh nomlari (admin to'g'ri nomni tanlashi uchun)."""
    return sorted({f.get("name") or "" for f in await _folders() if not f.get("pathName")} - {""}, key=str.casefold)


async def group_stock(store_id: str, limit: int = 400) -> list[dict]:
    """Ombordagi qoldig'i bor (0 emas) barcha ruxsat etilgan guruh mahsulotlari — «Tugadi» bilan 0 qilish uchun."""
    folders = await matching_folders()
    if not folders:
        return []
    store = f"{config.MOYSKLAD_BASE_URL}/entity/store/{store_id}"
    seen: dict[str, dict] = {}
    for f in folders:
        offset = 0
        while len(seen) < limit:
            data = await api._request("GET", "/report/stock/all", params={
                "filter": f"store={store};productFolder={f['href']}", "stockMode": "nonEmpty",
                "limit": 200, "offset": offset})
            part = data.get("rows", [])
            for r in part:
                href = (r.get("meta") or {}).get("href", "")
                if "/entity/product/" not in href:
                    continue          # modifikatsiya/xizmat — sanash faqat oddiy mahsulot bilan
                pid = href.split("/entity/product/")[-1].split("?")[0]
                if r.get("stock") and pid not in seen:
                    seen[pid] = {"id": pid, "name": r.get("name", "?"), "article": r.get("article", "") or "",
                                 "stock": api.total_stock([r])}
            if len(part) < 200:
                break
            offset += 200
    return sorted(seen.values(), key=lambda x: x["name"].casefold())[:limit]
