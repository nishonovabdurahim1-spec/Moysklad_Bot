"""Feed Up tezkor zakaz: «09 Корасу 2» kabi qatorlarni kontragent + 4 xil mahsulot (har biri 5×uп) ga aylantiradi."""
from __future__ import annotations

import re
import time
from difflib import SequenceMatcher

import config
import moysklad_api as api

_TTL = 600
_cache: dict[str, tuple[float, object]] = {}
_LINE = re.compile(r"^(?P<name>.*?)[\s:=\-–—xх×*]*(?P<qty>\d+(?:[.,]\d+)?)\s*(?:уп\w*|up|ta|шт)?\.?\s*$", re.I)


def clear_cache() -> None:
    _cache.clear()


_LAT = [("shch", "щ"), ("sh", "ш"), ("ch", "ч"), ("yo", "е"), ("yu", "ю"), ("ya", "я"), ("ts", "ц"), ("kh", "х"), ("gh", "г"),
        ("o'", "у"), ("o‘", "у"), ("g'", "г"), ("g‘", "г"), ("ye", "е"), ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"),
        ("f", "ф"), ("g", "г"), ("h", "х"), ("i", "и"), ("j", "ж"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"),
        ("p", "п"), ("q", "к"), ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("w", "в"), ("x", "кс"), ("y", "й"), ("z", "з")]


def to_cyr(s: str) -> str:
    """Lotin yozuvini kirillga o'giradi (Chilonzor → чилонзор), kirill matn o'zgarmaydi."""
    out, i = [], 0
    while i < len(s):
        for lat, cyr in _LAT:
            if s.startswith(lat, i):
                out.append(cyr); i += len(lat); break
        else:
            out.append(s[i]); i += 1
    return "".join(out)


def key(name: str) -> str:
    """Solishtirish uchun: kichik harf, ё→е, lotin→kirill, «feed up» va qavs ichidagi kodsiz. Raqamlar (Сергили 3 бекат) SAQLANADI."""
    s = (name or "").lower().replace("ё", "е")
    s = re.sub(r"feed\s*-?\s*up", " ", s)
    s = re.sub(r"\(\s*\d+\s*\)", " ", s)
    s = re.sub(r"[^\w\s]|_", " ", s)
    return to_cyr(" ".join(s.split()))


def _prefix(a: str, b: str) -> int:
    p = 0
    for x, y in zip(a, b):
        if x != y:
            break
        p += 1
    return p


def score(a: str, b: str) -> float:
    """a — kiritilgan matn kaliti, b — kontragent kaliti. 0..1."""
    if not a or not b:
        return 0.0
    r = SequenceMatcher(None, a, b).ratio()
    p = _prefix(a, b)
    if p >= 4:
        r = max(r, 0.9 * p / min(len(a), len(b)))
    return r


def _tok_score(t: str, tokens: list[str]) -> float:
    best = 0.0
    for a in tokens:
        if t.isdigit() or a.isdigit():
            sc = 1.0 if t == a else 0.0
        elif t == a:
            sc = 1.0
        elif len(t) >= 3 and (a.startswith(t) or t.startswith(a) and len(a) >= 3):
            sc = 0.92
        else:
            sc = SequenceMatcher(None, t, a).ratio()
            if _prefix(t, a) >= 4:
                sc = max(sc, 0.9 * _prefix(t, a) / min(len(t), len(a)))
        best = max(best, sc)
    return best


def best_score(inp: str, agent_key: str) -> float:
    """Kirish matnini kontragent nomi bilan so'zma-so'z solishtiradi. Boshidagi filial raqami («09 Корасу») e'tiborga olinmaydi,
    lekin nom ichidagi raqam («Сергили 3 бекат») muhim."""
    toks = inp.split()
    atoks = agent_key.split()
    variants = [toks]
    k = 0
    while k < len(toks) and toks[k].isdigit():
        k += 1
    if 0 < k < len(toks):
        variants.append(toks[k:])
    best = 0.0
    for v in variants:
        if not v:
            continue
        per = [_tok_score(t, atoks) for t in v]
        cover = sum(1 for a in atoks if _tok_score(a, v) >= 0.8) / max(len(atoks), 1)
        best = max(best, 0.75 * (sum(per) / len(per)) + 0.25 * cover if min(per) >= 0.7 else 0.5 * (sum(per) / len(per)) * (0.5 + 0.5 * cover))
        best = max(best, score(" ".join(v), agent_key))
    return best


def short_name(name: str) -> str:
    """«Feed Up - Шухрат» → «Шухрат»; «Feed Up (Корасарой)» → «Корасарой»."""
    s = re.sub(r"^\s*feed\s*-?\s*up\s*[-–]?\s*", "", name or "", flags=re.I).strip()
    return re.sub(r"^\((.*)\)$", r"\1", s).strip() or name


def parse_lines(text: str) -> list[dict]:
    out = []
    for raw in (text or "").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        m = _LINE.match(raw)
        qty = None
        name = raw
        if m and m.group("name").strip():
            name = m.group("name").strip()
            qty = float(m.group("qty").replace(",", "."))
        out.append({"raw": raw, "name": name, "packs": qty})
    return out


async def _paged(path: str, params: dict) -> list[dict]:
    rows, off = [], 0
    while True:
        part = (await api._request("GET", path, params={**params, "limit": 1000, "offset": off})).get("rows", [])
        rows += part
        if len(part) < 1000:
            return rows
        off += 1000


async def feed_agents() -> list[dict]:
    hit = _cache.get("agents")
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]  # type: ignore[return-value]
    rows = await _paged("/entity/counterparty", {"filter": f"name~{config.FEEDUP_PREFIX}"})
    pref = re.sub(r"\s+", "", config.FEEDUP_PREFIX.lower())
    agents = [{"id": r.get("id") or r["meta"]["href"].rsplit("/", 1)[-1].split("?")[0], "name": r.get("name", "?"),
               "price_type": (r.get("priceType") or {}).get("name") or ""}
              for r in rows if pref in re.sub(r"[\s\-]+", "", (r.get("name") or "").lower())]
    _cache["agents"] = (time.time(), agents)
    return agents


async def feed_products() -> tuple[list[dict], list[str]]:
    hit = _cache.get("products")
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]  # type: ignore[return-value]
    prods, missing = [], []
    for name in config.FEEDUP_PRODUCTS:
        rows = await api.search_products(name, limit=10)
        want = name.strip().lower()
        row = next((r for r in rows if (r.get("name") or "").strip().lower() == want), None)
        if not row and len(rows) == 1:
            row = rows[0]
        if not row:
            missing.append(name)
            continue
        prods.append({"id": row.get("id") or row["meta"]["href"].rsplit("/", 1)[-1],
                      "name": row.get("name", name), "price": api.get_product_price(row),
                      "prices": api.prices_by_type(row)})
    if not missing:
        _cache["products"] = (time.time(), (prods, missing))
    return prods, missing


def match(name: str, agents: list[dict]) -> list[dict]:
    k = key(name)
    ranked = sorted(({"id": a["id"], "name": a["name"], "price_type": a.get("price_type", ""),
                      "score": round(best_score(k, key(a["name"])), 3)} for a in agents), key=lambda x: -x["score"])
    return [c for c in ranked[:6] if c["score"] >= 0.5]


async def preview(text: str) -> dict:
    lines = parse_lines(text)
    agents = await feed_agents()
    prods, missing = await feed_products()
    per = config.FEEDUP_PER_PACK
    out = []
    for ln in lines:
        item = {"raw": ln["raw"], "name": ln["name"], "packs": ln["packs"], "error": None, "candidates": [], "pick": None}
        if ln["packs"] is None or ln["packs"] <= 0:
            item["error"] = "Miqdor topilmadi (masalan: «09 Корасу 2»)"
        else:
            cands = match(ln["name"], agents)
            item["candidates"] = cands
            if not cands:
                item["error"] = f"«{ln['name']}» bo'yicha Feed Up kontragenti topilmadi"
            elif cands[0]["score"] >= 0.6 and (cands[0]["score"] >= 0.999 or len(cands) == 1
                                               or cands[0]["score"] - cands[1]["score"] >= 0.1):
                item["pick"] = cands[0]["id"]
            item["ambiguous"] = item["pick"] is None
            for c in cands:      # har bir kontragentning O'Z narx turi bo'yicha narxlar
                c["prices"] = [price_of(p, c["price_type"]) for p in prods]
        out.append(item)
    return {"lines": out, "products": prods, "missing": missing, "per_pack": per, "agents": len(agents)}


def price_of(product: dict, price_type: str | None) -> tuple[float, bool]:
    """(narx, kontragent narx turi bo'yicha topildimi). Topilmasa — mahsulotning birinchi narxi."""
    p = (product.get("prices") or {}).get((price_type or "").strip().lower())
    return (p, True) if p is not None else (product["price"], False)


async def agent_price_type(agent_id: str) -> str:
    """Kontragentning narx turi nomi («Feed Up» va h.k.); belgilanmagan bo'lsa — bo'sh."""
    data = await api._request("GET", f"/entity/counterparty/{agent_id}")
    return (data.get("priceType") or {}).get("name") or ""


async def create_demand(agent_id: str, store_id: str, quantities: list[float], description: str = "") -> dict:
    """Feed Up otgruzkasini to'g'ridan-to'g'ri yaratadi (Mini App'dagi tezkor otgruzka qoidalari bilan bir xil):
    tashkilot — FEEDUP_ORG_KEYWORDS, «Тип оплаты» — FEEDUP_PAYMENT, holat — FEEDUP_STATE, narx — kontragentning
    o'z narx turi, sana — zakaz kuni qoidasi (autoship.business_moment). quantities — feed_products() tartibida, dona.
    Xato bo'lsa ValueError (foydalanuvchiga ko'rsatiladigan matn) ko'taradi."""
    from datetime import datetime, timedelta

    import autoship
    from draft_store import get_catalog, get_payment_options

    orgs = await get_catalog("org")
    kws = [k.lower() for k in config.FEEDUP_ORG_KEYWORDS]
    hit = [o for o in orgs if any(k in (o["name"] or "").lower() for k in kws)]
    if len(hit) != 1:
        raise ValueError("Feed Up uchun tashkilot topilmadi: «{}»".format("/".join(config.FEEDUP_ORG_KEYWORDS)))
    attributes = None
    pay = await get_payment_options("demand")
    if pay and pay["options"]:
        want = config.FEEDUP_PAYMENT.strip().lower()
        opt = next((o for o in pay["options"] if o["name"].strip().lower() == want), None)
        if not opt:
            raise ValueError(f"Тип оплаты «{config.FEEDUP_PAYMENT}» topilmadi")
        attributes = [{"meta": pay["attr_meta"], "value": {"meta": opt["meta"]}}]
    try:
        state_meta = await autoship.get_demand_state_meta(config.FEEDUP_STATE)
    except autoship.ShippingError as e:
        raise ValueError(str(e)) from e
    prods, missing = await feed_products()
    if missing:
        raise ValueError("MoySklad'da topilmadi: " + ", ".join(missing))
    ptype = await agent_price_type(agent_id)
    items = []
    for p, q in zip(prods, quantities, strict=True):
        if q <= 0:
            continue
        price, ok = price_of(p, ptype)
        if not ok:
            raise ValueError(f"«{p['name']}» uchun «{ptype or 'narx turi belgilanmagan'}» narxi topilmadi")
        items.append({"product_id": p["id"], "quantity": q, "price": price})
    if not items:
        raise ValueError("Mahsulot soni 0")
    moment = autoship.business_moment((datetime.utcnow() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"))
    return await api.create_document(doc_type="demand", organization_id=hit[0]["id"], store_id=store_id, items=items,
                                     agent_id=agent_id, description=description, attributes=attributes,
                                     moment=moment, state_meta=state_meta)
