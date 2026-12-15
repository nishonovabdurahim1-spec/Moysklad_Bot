"""Viloyat nakladnoylari: yuk xatidagi qisqa nomlar («СМЕС ВАН 20») → MoySklad tovarlari, narx va miqdor bilan.
Lug'at (alias → tovar, narx, necha dona) va filiallar bazada saqlanadi, Mini ilovadan tahrirlanadi."""
from __future__ import annotations

import asyncio
import json
import re
import time
from difflib import SequenceMatcher
from pathlib import Path

import config
import database
import feedup
import moysklad_api as api
import logging

logger = logging.getLogger(__name__)

_SEED = Path(__file__).with_name("viloyat_seed.json")
_TTL = 600
_cache: dict[str, tuple[float, object]] = {}


# ----------------------------------------------------------------------
# Viloyat nakladnoyi qoidalari — Mini App (/api/documents) va chat (viloyat_doc) SHU YERDAN foydalanadi
# ----------------------------------------------------------------------
def pick_by_keywords(cat: list[dict], keywords: list[str], label: str) -> tuple[dict | None, str | None]:
    """Katalogdan kalit so'z bo'yicha BITTA element: (element, None) yoki (None, xato matni)."""
    hit = [x for x in cat if any(k in (x["name"] or "").lower() for k in keywords)]
    if len(hit) != 1:
        return None, "%s topilmadi: «%s». Mavjud: %s" % (label, "/".join(keywords), ", ".join(x["name"] for x in cat))
    return hit[0], None


def payment_attributes(pay: dict | None) -> tuple[list | None, str | None]:
    """VILOYAT_PAYMENT bo'yicha «Тип оплаты» atributi. Topilmasa: majburiy bo'lsa xato, bo'lmasa o'tkazib yuboriladi."""
    if not pay or not pay.get("options"):
        return None, None
    want = config.VILOYAT_PAYMENT.strip().lower()
    opt = next((o for o in pay["options"] if o["name"].strip().lower() == want), None)
    if opt:
        return [{"meta": pay["attr_meta"], "value": {"meta": opt["meta"]}}], None
    if pay.get("required"):
        return None, "Тип оплаты «%s» topilmadi. Mavjud: %s" % (config.VILOYAT_PAYMENT, ", ".join(o["name"] for o in pay["options"]))
    return None, None


def state_name(group: str | None) -> str:
    """Guruhga qarab otgruzka holati: konditor — VILOYAT_STATE_KOND, qolgani — VILOYAT_STATE (bo'sh = o'zgartirilmaydi)."""
    return (config.VILOYAT_STATE_KOND if group == "kond" else config.VILOYAT_STATE).strip()


def clear_cache() -> None:
    _cache.clear()


def is_kond_product(name: str) -> bool:
    """MoySklad tovar nomi konditor ro'yxatida (config.VILOYAT_KOND_PRODUCTS) bormi — to'liq nom bo'yicha."""
    k = key(name)
    return any(k == key(x) for x in config.VILOYAT_KOND_PRODUCTS)


def group_of_products(product: str | None) -> str:
    """Lug'atdagi MoySklad nom(lar)i bo'yicha guruh: konditor tovari bo'lsa — 'kond', aks holda 'vil'."""
    return "kond" if any(is_kond_product(p) for p in split_products(product or "")) else "vil"


def ensure_seed() -> None:
    """Boshlang'ich lug'at (Excel'dan) — bazada yo'q qatorlar qo'shiladi, mavjudlari va o'chirilganlari tegilmaydi (versiya bo'yicha, bir marta)."""
    if not _SEED.exists():
        return
    data = json.loads(_SEED.read_text(encoding="utf-8"))
    ver = int(data.get("version", 1))
    if int(database.vil_meta_get("seed") or 0) >= ver:
        return
    have_i = {key(i["alias"]) for i in database.vil_items_all()}
    have_b = {key(b["alias"]) for b in database.vil_branches_all()}
    for it in data.get("items", []):
        if key(it["alias"]) not in have_i:
            database.vil_item_add_missing(it["alias"], it.get("product") or "", float(it.get("per") or 1), it.get("hint") or None)
    for b in data.get("branches", []):
        if key(b["alias"]) not in have_b:
            database.vil_branch_set(b["alias"], b.get("agent") or "")
    database.vil_meta_set("seed", str(ver))


def _migrate_groups() -> None:
    """Eski nom — endi guruh tovar nomidan hisoblanadi (group_of_products), bazadagi belgi ishlatilmaydi."""
    return None


def key(s: str) -> str:
    """Solishtirish kaliti: kichik harf, ё→е, lotin→kirill, vergul→nuqta, belgilarsiz (0,5 = 0.5)."""
    s = (s or "").lower().replace("ё", "е").replace("э", "е").replace(",", ".")
    s = re.sub(r"(?<=\d)\s*(?:л|l)\b\.?", "", s)
    s = re.sub(r"[^\w\s.%+/]|_", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)
    return feedup.to_cyr(" ".join(s.split()))


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    r = SequenceMatcher(None, a, b).ratio()
    ta, tb = a.split(), b.split()
    if ta and tb and all(any(x == y or (len(x) >= 3 and y.startswith(x)) for y in tb) for x in ta) and len(ta) == len(tb):
        r = max(r, 0.9)
    return r


def match_alias(name: str, aliases: list[dict]) -> list[dict]:
    """Eng yaqin lug'at qatorlari [{alias, score}] (kamayish tartibida, ≥0.6)."""
    k = key(name)
    lit = _lit(name)
    same_key = sum(1 for a in aliases if key(a["alias"]) == k)

    def score(a: dict) -> float:
        if _lit(a["alias"]) == lit:
            return 1.0                          # harfma-harf bir xil (Э/Е ham farqlanadi) — eng ishonchli
        ka = key(a["alias"])
        if ka == k:
            # normallashgach teng (ЖЕМ ~ ЖЭМ): bittagina bo'lsa aniq; bir nechta bo'lsa tanlab bo'lmaydi — foydalanuvchidan so'raladi
            return 1.0 if same_key == 1 else 0.995
        return round(min(_ratio(k, ka), 0.99), 3)
    ranked = sorted(({"alias": a["alias"], "score": score(a)} for a in aliases), key=lambda x: -x["score"])
    return [c for c in ranked[:6] if c["score"] >= 0.6]


def _lit(s: str) -> str:
    """Harfma-harf solishtirish: faqat registr va bo'shliqlar e'tiborsiz (э/е, lotin/kirill farqi saqlanadi)."""
    return " ".join((s or "").lower().split())


def split_products(s: str) -> list[str]:
    return [p.strip() for p in (s or "").split(";") if p.strip()]


def _same(a: str, b: str) -> bool:
    return " ".join((a or "").lower().replace("ё", "е").split()) == " ".join((b or "").lower().replace("ё", "е").split())


async def find_product(name: str) -> dict | None:
    """MoySklad'dagi (arxivda bo'lmagan) tovar: nomi aynan mos kelsa — shu, aks holda faqat bitta natija bo'lsa — shu."""
    ck = "p:" + name.lower()
    hit = _cache.get(ck)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]  # type: ignore[return-value]
    rows = [r for r in await api.search_products(name, limit=50) if not r.get("archived")]
    row = next((r for r in rows if _same(r.get("name", ""), name)), None) or (rows[0] if len(rows) == 1 else None)
    res = None
    if row:
        res = {"id": row.get("id") or row["meta"]["href"].rsplit("/", 1)[-1].split("?")[0], "name": row.get("name", name),
               "price": api.get_product_price(row), "prices": api.prices_by_type(row),
               "uom": (row.get("uom") or {}).get("name", "")}
        _cache[ck] = (time.time(), res)
    return res


def _price(prod: dict, manual: float | None, agent_pt: str) -> tuple[float, str]:
    if manual is not None:
        return float(manual), "qo'lda"
    for pt, src in ((config.VILOYAT_PRICE_TYPE, config.VILOYAT_PRICE_TYPE), (agent_pt, agent_pt)):
        p = (prod.get("prices") or {}).get((pt or "").strip().lower())
        if p:
            return p, src
    return prod["price"], "oddiy narx"


_UZ = str.maketrans({"ў": "у", "қ": "к", "ғ": "г", "ҳ": "х"})


def _akey(s: str) -> str:
    """Kontragent nomi kaliti: key() + o'zbek kirill harflari (ў қ ғ ҳ) rus harflariga, qavs ichidagisiz emas."""
    return key((s or "").lower().translate(_UZ))


def _agent_score(qk: str, nk: str) -> float:
    """Filial nomi va kontragent nomi qanchalik o'xshash (0..1). So'zma-so'z ham solishtiriladi:
    «кухон чархий» ~ «Кухон Чархи (Наманган)», «чархий кухон» ~ «Кухон Чархий»."""
    if not qk or not nk:
        return 0.0
    if nk == qk:
        return 1.0
    sc = max(_ratio(qk, nk), 0.7 if qk in nk else 0.0)
    qw = [w for w in qk.split() if len(w) >= 3]
    nw = nk.split()
    if qw and nw:
        per = [max(SequenceMatcher(None, w, x).ratio() for x in nw) for w in qw]
        sc = max(sc, 0.95 * sum(per) / len(per))
    return sc


def _agent_row(r: dict, sc: float) -> dict:
    return {"id": r.get("id") or r["meta"]["href"].rsplit("/", 1)[-1].split("?")[0], "name": r.get("name", "?"),
            "price_type": (r.get("priceType") or {}).get("name") or "", "score": round(sc, 3)}


async def _local_agents(qk: str, skip: set[str]) -> list[dict]:
    """MoySklad qidiruvi aniq topmaganda: barcha kontragent nomlari (1 soat keshda) orasidan o'xshashlarini topadi."""
    import customers
    try:
        names = await customers.counterparty_names()
    except Exception as e:  # tarmoq xatosi — tanlovsiz davom etamiz
        logger.warning("Kontragentlar ro'yxati olinmadi: %s", e)
        return []
    out = []
    for cid, name in names.items():
        if cid in skip:
            continue
        sc = _agent_score(qk, _akey(name))
        if sc >= 0.6:
            out.append({"id": cid, "name": name, "price_type": "", "score": round(sc, 3), "local": True})
    return out


async def find_agents(text: str) -> list[dict]:
    """Filial → MoySklad kontragentlari. Avval lug'atdagi nom, bo'lmasa kiritilgan matn bo'yicha qidiriladi.
    MoySklad qidiruvi yaqin nom topmasa, barcha kontragentlar orasidan o'xshashlari tanlov uchun beriladi."""
    text = (text or "").strip()
    if not text:
        return []
    branches = database.vil_branches_all()
    br = next((b for b in branches if key(b["alias"]) == key(text)), None)
    query = (br["agent"] if br and br["agent"] else text)
    qk = _akey(query)
    rows = await api.search_counterparty(query, limit=30)
    out = [_agent_row(r, _agent_score(qk, _akey(r.get("name", "")))) for r in rows]
    if not any(c["score"] >= 0.9 for c in out):
        out += await _local_agents(qk, {c["id"] for c in out})
    out.sort(key=lambda x: -x["score"])
    return [c for c in out[:6] if c["score"] >= 0.5]


async def preview(branch: str, text: str, picks: dict | None = None, agent_id: str | None = None, groups: dict | None = None) -> dict:
    ensure_seed()
    _migrate_groups()
    aliases = database.vil_items_all()
    by_alias = {a["alias"]: a for a in aliases}
    agents = await find_agents(branch) if branch.strip() else []
    agent = next((a for a in agents if a["id"] == agent_id), None) if agent_id else None
    # Umumiy ro'yxatdan (taxminiy) topilganini o'zi tanlamaydi — foydalanuvchi tugma bilan tanlaydi
    if not agent and agents and (agents[0]["score"] >= 0.999 or (not agents[0].get("local") and (
            len(agents) == 1 or agents[0]["score"] - agents[1]["score"] >= 0.1))):
        agent = agents[0]
    if agent and agent.get("local") and not agent.get("price_type"):
        try:  # umumiy ro'yxatdan tanlangan kontragentning narx turini olamiz
            full = await api._request("GET", f"/entity/counterparty/{agent['id']}")
            agent["price_type"] = (full.get("priceType") or {}).get("name") or ""
        except Exception as e:
            logger.warning("Kontragent narx turi olinmadi (%s): %s", agent["id"], e)
        agent["local"] = False
    pt = (agent or {}).get("price_type", "")
    out, total = [], 0.0
    for ln in feedup.parse_lines(text):
        item = {"raw": ln["raw"], "qty": ln["packs"], "status": "ok", "alias": None, "candidates": [], "products": [], "error": None, "grp": "vil"}
        name = ln["name"]
        whole = match_alias(ln["raw"], aliases)
        if ln["packs"] is None or ln["packs"] <= 0:
            item["status"], item["error"] = "noqty", "Miqdor topilmadi (masalan: «СМЕС ВАН 20»)"
            out.append(item)
            continue
        cands = match_alias(name, aliases)
        if whole and whole[0]["score"] >= 0.999 and not (cands and cands[0]["score"] >= 0.999):
            item["status"], item["error"] = "noqty", "Miqdor topilmadi"
            out.append(item)
            continue
        item["candidates"] = cands
        pick = (picks or {}).get(ln["raw"])
        if pick and pick in by_alias:
            chosen = pick
        elif cands and (cands[0]["score"] >= 0.999 or (cands[0]["score"] >= 0.85 and (len(cands) == 1 or cands[0]["score"] - cands[1]["score"] >= 0.08))):
            chosen = cands[0]["alias"]
        else:
            chosen = None
        if not chosen:
            item["status"] = "maybe" if cands else "none"
            item["error"] = "Qaysi biri?" if cands else f"«{name}» lug'atda yo'q — «Tovarlar» bo'limidan qo'shing"
            out.append(item)
            continue
        item["alias"] = chosen
        a = by_alias[chosen]
        g = (groups or {}).get(ln["raw"]) or group_of_products(a["product"])      # qo'lda tanlash > konditor tovari > viloyat
        item["grp"] = "kond" if g == "kond" else "vil"
        if not split_products(a["product"]):
            item["status"] = "bad"
            item["error"] = "MoySklad nomi hali yozilmagan — «Tovarlar» bo'limida to'ldiring"
            item["hint"] = a.get("hint") or ""
            out.append(item)
            continue
        qty = ln["packs"] * float(a["per"] or 1)
        for pn in split_products(a["product"]):
            prod = await find_product(pn)
            if not prod:
                item["status"] = "bad"
                item["error"] = f"MoySklad'da «{pn}» topilmadi (arxivda yoki nomi o'zgargan)"
                item["products"].append({"name": pn, "id": None, "qty": qty, "price": 0, "src": "", "sum": 0})
                continue
            price, src = _price(prod, a["price"], pt)
            s = round(price * qty, 2)
            total += s
            item["products"].append({"id": prod["id"], "name": prod["name"], "qty": qty, "price": price, "src": src, "sum": s,
                                     "uom": prod.get("uom", "")})
        out.append(item)
    # Yuk xati doim BITTA nakladnoy: konditor tovari (masalan Чизкейк) bor bo'lsa hammasi konditorniki, bo'lmasa hammasi viloyatniki.
    # Qo'lda tanlov (groups) bo'lsa — o'sha tanlov butun xatga qo'llanadi.
    manual = {("kond" if v == "kond" else "vil") for raw, v in (groups or {}).items() if v and any(it["raw"] == raw for it in out)}
    doc_group = ("kond" if "kond" in manual else "vil") if manual else ("kond" if any(it["grp"] == "kond" for it in out) else "vil")
    for it in out:
        it["grp"] = doc_group
    totals = {"vil": 0.0, "kond": 0.0}
    for it in out:
        totals[it["grp"]] += sum(p["sum"] for p in it["products"])
    return {"agent": agent, "agents": agents, "lines": out, "total": round(total, 2), "totals": {k: round(v, 2) for k, v in totals.items()},
            "price_type": config.VILOYAT_PRICE_TYPE}


async def check_items() -> list[dict]:
    """Lug'atdagi har bir tovar MoySklad'da (arxivdan tashqari) borligini tekshiradi. [{alias, product, ok, suggestions}]"""
    ensure_seed()
    sem = asyncio.Semaphore(6)

    async def one(a: dict) -> dict:
        async with sem:
            names, bad, sugg = split_products(a["product"]), [], []
            for n in names:
                if not await find_product(n):
                    bad.append(n)
                    rows = [r for r in await api.search_products(n, limit=8) if not r.get("archived")]
                    sugg += [r["name"] for r in rows if r.get("name") not in sugg][:5]
            return {"alias": a["alias"], "product": a["product"], "ok": not bad, "missing": bad, "suggestions": sugg[:6]}

    return await asyncio.gather(*(one(a) for a in database.vil_items_all() if split_products(a["product"])))
