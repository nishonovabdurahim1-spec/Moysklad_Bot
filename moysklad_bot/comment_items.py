"""Zakaz izohidagi qo'shimcha so'rovlarni («Кола 0.5 24шт», «Гарила 1 блок», «Бодринг 1 кг») ajratadi va MoySklad mahsulotlariga moslaydi."""
from __future__ import annotations

import re

import feedup
import moysklad_api as api

UNITS = r"шт|штук|кг|kg|гр|л|литр|блок|блока|пачка|пачки|уп|упаковка|коробка|ta|dona|xil|хил|вида|вид|ta\.?"
_LINE = re.compile(rf"^(?P<name>.*?)[\s:–—-]*(?P<qty>\d+(?:[.,]\d+)?)\s*(?P<unit>{UNITS})?\.?\s*$", re.I)
_NO_QTY = re.compile(r"^(?P<name>.*?)[\s:–—-]*(?P<qty>)(?P<unit>блок|пачка|коробка)\.?\s*$", re.I)


def split_lines(text: str) -> list[str]:
    """Satr yoki vergul bilan ajratadi (o'nlik vergul — «0,5» — buzilmaydi)."""
    parts = re.split(r"[\n;]+|,(?!\d)", text or "")
    return [p.strip(" .\t") for p in parts if p.strip(" .\t")]


def parse_line(raw: str) -> dict:
    m = _LINE.match(raw)
    if not m or not m.group("name").strip():
        return {"raw": raw, "name": raw, "qty": None, "unit": ""}
    return {"raw": raw, "name": m.group("name").strip(" :–—-"), "qty": float(m.group("qty").replace(",", ".")),
            "unit": (m.group("unit") or "").lower()}


def parse_comment(text: str) -> list[dict]:
    out = []
    for raw in split_lines(text):
        item = parse_line(raw)
        out.append(item)
    return out


def _key(s: str) -> str:
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"(?<=\d),(?=\d)", ".", s)
    s = re.sub(r"(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)", " ", s)        # «0.5л» → «0.5 л»
    s = re.sub(r"[^\w\s.+]|_", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)
    return feedup.to_cyr(" ".join(s.split()))


async def _candidates(name: str) -> list[dict]:
    words = sorted(re.findall(r"[^\W\d_]{3,}|\+\d+", name), key=len, reverse=True)
    queries = list(dict.fromkeys([name] + ([" ".join(words[:2])] if len(words) > 1 else []) + words[:2]))
    seen: dict[str, dict] = {}
    for q in queries:
        try:
            for r in await api.search_products(q, limit=30):
                seen.setdefault(r.get("id") or r["meta"]["href"].rsplit("/", 1)[-1], r)
        except Exception:
            continue
    return list(seen.values())


async def match_line(item: dict) -> dict:
    import abarot
    uoms = await abarot._uoms()
    k = _key(item["name"])
    ranked = []
    for r in await _candidates(item["name"]):
        sc = feedup.best_score(k, _key(r.get("name", "")))
        href = ((r.get("uom") or {}).get("meta") or {}).get("href", "")
        ranked.append({"id": r.get("id") or r["meta"]["href"].rsplit("/", 1)[-1], "name": r.get("name", "?"),
                       "uom": uoms.get(href.rsplit("/", 1)[-1], "") if href else "", "score": round(sc, 3)})
    ranked.sort(key=lambda x: -x["score"])
    top = [c for c in ranked[:3] if c["score"] >= 0.6]
    status = "none"
    if top:
        status = "ok" if top[0]["score"] >= 0.85 and (len(top) == 1 or top[0]["score"] - top[1]["score"] >= 0.08) else "maybe"
    return {**item, "status": status, "matches": top}


async def learned_line(item: dict, entry: dict) -> dict:
    """Lug'atdan topilgan qator: bot nimani qo'shishini aniq ko'rsatadi (admin o'rgatgan so'z)."""
    import comment_alias
    found, missing = await comment_alias.products_of(entry)
    base = {**item, "learned": True, "alias": entry["phrase"], "per": entry.get("per") or 1}
    if missing:
        return {**base, "status": "bad", "matches": [{"id": "", "name": n, "uom": "", "score": 1.0} for n in found],
                "error": f"Lug'atdagi «{'», «'.join(missing)}» MoySklad'da topilmadi — lug'atni yangilang"}
    fq = comment_alias.final_qty(entry, item["qty"], item.get("unit"))
    return {**base, "status": "ok", "final_qty": fq,
            "matches": [{"id": f["id"], "name": f["name"], "uom": f["uom"], "score": 1.0} for f in found]}


async def _with_stock(d: dict, store_id: str | None) -> dict:
    """Aniq topilgan qatorga skladdagi qoldiq va «minusga ketadimi» belgisini qo'shadi (otgruzkadagi COMMENT_MINUS qoidasi bilan bir xil)."""
    d = {**d, "stock": None, "minus": False}
    top = d.get("matches") or []
    if not store_id or d.get("status") != "ok" or len(top) != 1 or not top[0].get("id"):
        return d
    try:
        import comment_ai
        stock = await comment_ai._stock(top[0]["id"], store_id)
    except Exception:
        return d
    need = d.get("final_qty") or (d.get("qty") if (d.get("unit") or "") not in ("quti", "box", "блок", "коробка") else None)
    d["stock"] = stock
    d["minus"] = stock is not None and need is not None and stock < float(need)
    return d


async def preview(text: str, store_id: str | None = None) -> list[dict]:
    import asyncio

    import comment_alias
    import database
    dictionary = database.comment_aliases_all()
    sem = asyncio.Semaphore(4)

    async def one(it):
        async with sem:
            entry = comment_alias.lookup(it["name"], dictionary)
            if entry and it["qty"]:
                return await _with_stock(await learned_line(it, entry), store_id)
            if entry:                                       # so'z o'rgatilgan, lekin miqdor yo'q
                return {**it, "status": "noqty", "matches": [], "learned": True, "alias": entry["phrase"]}
            return await _with_stock(await match_line(it), store_id) if it["qty"] else {**it, "status": "noqty", "matches": []}
    return await asyncio.gather(*(one(i) for i in parse_comment(text)))
