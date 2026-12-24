"""
group_learn.py — guruh zakazlarida mahsulot va tochka nomlarini o'rganish (handlers/guruh.py, group_orders.py).

1. Lug'at: guruhda «plombir shok» deb yozilgan mahsulotni siz bir marta tanlasangiz (tugma bilan), bot buni
   eslab qoladi va keyingi safar so'ramasdan o'sha mahsulotni qo'yadi. Bazada: vil_meta «grp_alias:<kalit>».
2. Katalog: AI'ga MoySklad'dagi mahsulot (va kichik bo'lsa kontragent) nomlari beriladi, u nomni to'g'ridan-to'g'ri
   katalogdagi nomga moslaydi. Katalog 10 daqiqa keshda (makro_orders.catalog).
3. O'xshashlar: MoySklad qidiruvi hech narsa topmasa, katalogdan o'xshash nomlar tugma sifatida taklif qilinadi.
"""
import json
import logging
import time

import database
import viloyat

logger = logging.getLogger(__name__)

ALIAS_PREFIX = "grp_alias:"
CP_ALIAS_PREFIX = "grp_cp:"
_PROMPT_MAX_CHARS = 14000          # AI'ga beriladigan katalog hajmi (taxminan 4-5 ming token)
_CP_MAX = 600                      # kontragentlar shundan ko'p bo'lsa AI'ga berilmaydi (MoySklad qidiruvi ishlatiladi)
_CP_TTL = 1800
_cp_cache: tuple[float, list[str]] | None = None


def akey(name: str) -> str:
    return viloyat.key(name or "")


# ----------------------------------------------------------------------
# Lug'at
# ----------------------------------------------------------------------
def learn(query: str, product_id: str, product_name: str) -> None:
    """Guruhdagi nom -> MoySklad mahsuloti (siz tanlaganingizda)."""
    k = akey(query)
    if not k or not product_id:
        return
    database.vil_meta_set(ALIAS_PREFIX + k, json.dumps({"id": product_id, "name": product_name, "q": query,
                                                        "t": int(time.time())}, ensure_ascii=False))


def lookup(query: str) -> dict | None:
    v = database.vil_meta_get(ALIAS_PREFIX + akey(query))
    if not v:
        return None
    try:
        d = json.loads(v)
    except ValueError:
        return None
    return d if d.get("id") and d.get("name") else None


def learn_counterparty(text: str, agent_id: str, agent_name: str) -> None:
    k = akey(text)
    if k and agent_id:
        database.vil_meta_set(CP_ALIAS_PREFIX + k, json.dumps({"id": agent_id, "name": agent_name, "q": text},
                                                              ensure_ascii=False))


def lookup_counterparty(text: str) -> dict | None:
    v = database.vil_meta_get(CP_ALIAS_PREFIX + akey(text))
    try:
        d = json.loads(v) if v else None
    except ValueError:
        return None
    return d if d and d.get("id") else None


def aliases() -> list[dict]:
    out = []
    for k, v in database.vil_meta_prefixed(ALIAS_PREFIX).items():
        try:
            d = json.loads(v)
        except ValueError:
            continue
        out.append({"key": k[len(ALIAS_PREFIX):], "query": d.get("q") or k[len(ALIAS_PREFIX):], "name": d.get("name", "?")})
    return sorted(out, key=lambda x: x["query"].lower())


def forget(query: str) -> bool:
    """Lug'atdan o'chiradi (nom yoki kalit bo'yicha)."""
    k = akey(query)
    with database._conn() as conn:
        cur = conn.execute("DELETE FROM vil_meta WHERE k IN (?, ?)", (ALIAS_PREFIX + k, ALIAS_PREFIX + query.strip()))
        return cur.rowcount > 0


# ----------------------------------------------------------------------
# Katalog (AI uchun) va o'xshashlar
# ----------------------------------------------------------------------
async def product_names() -> list[str]:
    import makro_orders
    try:
        cat = await makro_orders.catalog()
    except Exception as e:
        logger.warning("Mahsulot katalogini o'qib bo'lmadi: %s", e)
        return []
    return sorted({p["name"] for p in cat if p.get("name")})


async def counterparty_names() -> list[str]:
    """Kontragentlar soni _CP_MAX dan kam bo'lsa ularning nomlari, aks holda bo'sh (AI'ga katta ro'yxat berilmaydi)."""
    global _cp_cache
    if _cp_cache and time.time() - _cp_cache[0] < _CP_TTL:
        return _cp_cache[1]
    import moysklad_api as api
    names: list[str] = []
    try:
        async for page in api.iter_rows("/entity/counterparty"):
            names += [r.get("name") or "" for r in page if not r.get("archived")]
            if len(names) > _CP_MAX:
                names = []
                break
    except Exception as e:
        logger.warning("Kontragentlar ro'yxatini o'qib bo'lmadi: %s", e)
        return []
    _cp_cache = (time.time(), sorted({n for n in names if n}))
    return _cp_cache[1]


def _clip(names: list[str], budget: int) -> list[str]:
    out, used = [], 0
    for n in names:
        used += len(n) + 1
        if used > budget:
            break
        out.append(n)
    return out


async def catalog_prompt() -> str:
    """AI ko'rsatmasiga qo'shiladigan katalog bloki (bo'sh bo'lishi mumkin)."""
    prods = await product_names()
    cps = await counterparty_names()
    if not prods and not cps:
        return ""
    parts = ["\n\nMoySklad KATALOGI (nomlarni shu ro'yxatga moslashtir):"]
    if prods:
        shown = _clip(prods, _PROMPT_MAX_CHARS * 2 // 3)
        parts.append("Mahsulotlar:\n" + "\n".join(shown))
    if cps:
        shown = _clip(cps, _PROMPT_MAX_CHARS // 3)
        parts.append("Kontragentlar (do'konlar):\n" + "\n".join(shown))
    parts.append(
        "Har bir item uchun \"ms_name\" — yuqoridagi Mahsulotlar ro'yxatidagi AYNAN shu nom (harfma-harf ko'chir), "
        "agar xabardagi mahsulot aniq o'sha ekaniga ishonsang; ishonmasang bo'sh satr. Ta'm, hajm (ml, gr) va "
        "qadoq mos kelishi shart. \"counterparty_ms\" — Kontragentlar ro'yxatidan aynan nom yoki bo'sh satr.")
    return "\n\n".join(parts)


async def suggestions(query: str, limit: int = 5) -> list[dict]:
    """Katalogdan o'xshash mahsulotlar [{id, name, score}] (MoySklad qidiruvi topmaganda tugma uchun)."""
    import makro_orders
    try:
        cat = await makro_orders.catalog()
    except Exception:
        return []
    out = []
    for p in cat:
        sc = makro_orders.similarity(query, p["name"])
        if sc >= 0.4:
            out.append({"id": p["id"], "name": p["name"], "score": sc})
    out.sort(key=lambda x: (-x["score"], x["name"]))
    return out[:limit]


async def in_catalog(name: str) -> bool:
    if not name:
        return False
    return name.strip().lower() in {n.lower() for n in await product_names()}
