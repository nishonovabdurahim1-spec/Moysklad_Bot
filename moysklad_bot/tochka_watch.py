"""tochka_watch.py — tochkalar nazorati.

1) Zakaz bermagan tochkalar. Ro'yxatdagi tochkalar (/tochkalar bilan beriladi, bazada saqlanadi) har kuni TOCHKA_WATCH_AT
   (standart 07:00, Toshkent) da tekshiriladi: so'nggi TOCHKA_WATCH_HOURS (24) soatda MoySklad'da «Заказ покупателя»
   ochilmagan tochkalar TO'LIQ ro'yxat bilan adminlarga yuboriladi. Bekor qilingan zakazlar (TOCHKA_SKIP_STATES) hisobmas.

2) Yordamchilarga qoldiq eslatmasi. Har kuni TOCHKA_STOCK_AT (07:00) da: ro'yxatdagi tochkalar so'nggi TOCHKA_STOCK_DAYS (7)
   kunda zakaz qilgan tovarlar jamlanadi -> kuniga o'rtacha qancha ketishi hisoblanadi -> barcha omborlardagi jami qoldig'i
   TOCHKA_STOCK_COVER (2) kunlik ehtiyojdan kam qolgan va tugagan tovarlar yuboriladi (WORKER_IDS + ADMIN_IDS).
   Ro'yxat hech qachon qisqartirilmaydi: 30 ta bo'lsa 30 tasi to'liq nomi bilan; uzun bo'lsa bir necha xabarga bo'linadi.

MoySklad'dan faqat o'qiladi, hech narsa yaratilmaydi. Zakazlar sahifalab (100/200 tadan) o'qiladi va darrov qisqartiriladi.
"""
from __future__ import annotations

import asyncio
import difflib
import html
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config
import database
import moysklad_api as api
import tg_text
from draft_store import get_catalog
from services import stock_table

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))
SEED_FILE = Path(__file__).with_name("tochkalar_seed.json")
SEED_FLAG = "tochka_seed_done"

esc = html.escape


# ----------------------------------------------------------------------
# Vaqt
# ----------------------------------------------------------------------
def _msk(t: datetime) -> str:
    """Toshkent vaqti -> MoySklad filtri uchun (Moskva, UTC+3)."""
    return t.astimezone(timezone(timedelta(hours=3))).strftime("%Y-%m-%d %H:%M:%S")


def _fmt(t: datetime) -> str:
    return t.astimezone(TASHKENT).strftime("%d.%m %H:%M")


def next_at(hhmm: str, now: datetime | None = None) -> datetime | None:
    """«07:00» (Toshkent) bo'yicha keyingi vaqt; bo'sh yoki noto'g'ri bo'lsa None."""
    try:
        hh, mm = (int(x) for x in hhmm.split(":"))
        now = now or datetime.now(TASHKENT)
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except (ValueError, AttributeError):
        return None
    return t if t > now else t + timedelta(days=1)


def _num(x: float) -> str:
    x = round(float(x), 2)
    return str(int(x)) if x.is_integer() else f"{x:g}"


# ----------------------------------------------------------------------
# Nomlarni MoySklad kontragentlariga moslash (qog'ozdagi nom -> kontragent)
# ----------------------------------------------------------------------
_TR = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "j", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
    "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    "қ": "k", "ғ": "g", "ў": "o", "ҳ": "h", "q": "k", "c": "k", "x": "h", "w": "v",
})


def tokens(s: str) -> list[str]:
    """Kirill/lotin farqisiz, tinish belgilarisiz so'zlar: «Чиланзар (Cono) Integro» -> [chilanzar, kono, integro]."""
    return re.findall(r"[a-z0-9]+", (s or "").lower().translate(_TR))


GENERIC = {"mondo", "kono", "ooo", "mchj", "ip"}


def _tok_in(t: str, pool: list[str]) -> bool:
    return any(t == p or (min(len(t), len(p)) >= 4 and (p.startswith(t) or t.startswith(p))) for p in pool)


def strong(query: str, name: str) -> bool:
    """Nomlar bir xil yoki kontragent nomi qog'ozdagi nomning hamma so'zlarini o'z ichiga oladi."""
    q, c = tokens(query), tokens(name)
    return bool(q) and (q == c or all(_tok_in(t, c) for t in q))


def score(query: str, name: str) -> float:
    q, c = tokens(query), tokens(name)
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if all(_tok_in(t, c) for t in q):                 # «Чиланзар Хокимият» ⊂ «Чиланзар (Cono) Хокимият»
        return 0.9 + 0.05 * len(q) / max(len(c), 1)
    q = [t for t in q if t not in GENERIC] or q          # «Mondo», «Cono» ko'p tochkada bor — o'xshashlikka qo'shilmasin
    c = [t for t in c if t not in GENERIC] or c
    if sorted(q) == sorted(c):                           # faqat «Mondo»/«Cono» farq qiladi: «Сеул Мун (Мондо)» ≠ «Сеул мун Cono»
        return 0.88
    a, b = " ".join(q), " ".join(c)
    return max(difflib.SequenceMatcher(None, a, b).ratio(),
               difflib.SequenceMatcher(None, " ".join(sorted(q)), " ".join(sorted(c))).ratio())


def clean_line(line: str) -> str:
    """«12 Сергили Жиз-Биз» / «- Бахор» / «3. Алгоритм» -> nomning o'zi."""
    s = re.sub(r"^\s*(?:\d+\s*[.)]?\s+|[-•*·]\s*)", "", line or "")
    return " ".join(s.split()).strip(" .")


def parse_lines(text: str) -> list[str]:
    out = []
    for ln in (text or "").splitlines():
        s = clean_line(ln)
        if s and s.lower() not in {n.lower() for n in out}:
            out.append(s)
    return out


async def load_counterparties() -> list[dict]:
    """Barcha (arxivda bo'lmagan) kontragentlar: [{id, name, own}] — own = «свои» tegi bor. Sahifalab, qisqa ko'rinishda."""
    group = (config.ABAROT_GROUP or "").lower()
    out = []
    async for page in api.iter_rows("/entity/counterparty", {}):
        for r in page:
            try:
                cid = api.entity_id(r)
            except (KeyError, TypeError):
                continue
            tags = [t.lower() for t in (r.get("tags") or [])]
            out.append({"id": cid, "name": r.get("name") or "?", "own": bool(group) and group in tags})
    return out


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def agent_id_of(line: str) -> str | None:
    """Qator kontragent id'si (yoki uni o'z ichiga olgan MoySklad havolasi) bo'lsa — id, aks holda None."""
    s = (line or "").strip()
    m = _UUID.search(s)
    if not m:
        return None
    if m.group(0) == s or "moysklad" in s.lower():
        return m.group(0).lower()
    return None


def match_names(names: list[str], agents: list[dict]) -> dict:
    """-> {"exact": [(nom, agent)], "fuzzy": [(nom, agent)], "ambiguous": [(nom, [agent...])], "missing": [nom]}
    exact — nomi bir xil (yoki kontragent nomi uni to'liq o'z ichiga oladi); fuzzy — eng o'xshashi, aniq ajralib turadi
    (saqlanadi, lekin tekshirish uchun alohida ko'rsatiladi); ambiguous — bir nechta o'xshash (saqlanmaydi)."""
    res = {"exact": [], "fuzzy": [], "ambiguous": [], "missing": []}
    by_id = {a["id"]: a for a in agents}
    for nm in names:
        cid = agent_id_of(nm)
        if cid:                                          # MoySklad'dagi kontragent id'si yoki havolasi
            if cid in by_id:
                res["exact"].append((by_id[cid]["name"], by_id[cid]))
            else:
                res["missing"].append(nm)
            continue
        same = [a for a in agents if tokens(a["name"]) == tokens(nm)]
        own = [a for a in same if a.get("own")]
        if len(same) == 1 or len(own) == 1:              # nomi aynan bir xil — o'xshashlar emas, o'zi olinadi
            res["exact"].append((nm, same[0] if len(same) == 1 else own[0]))
            continue
        if len(same) > 1:                                # MoySklad'da bir xil nomli bir nechta kontragent
            res["ambiguous"].append((nm, same[:3]))
            continue
        scored = sorted(((score(nm, a["name"]) + (0.03 if a.get("own") else 0), a) for a in agents),
                        key=lambda x: -x[0])
        scored = [(s, a) for s, a in scored if s >= 0.7][:5]
        if not scored:
            res["missing"].append(nm)
            continue
        best, a = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0.0
        if tokens(nm) == tokens(a["name"]) or (strong(nm, a["name"]) and best - second >= 0.04):
            res["exact"].append((nm, a))
        elif best >= 0.75 and best - second >= 0.08:
            res["fuzzy"].append((nm, a))
        else:
            res["ambiguous"].append((nm, [x for _, x in scored[:3]]))
    return res


def format_match(res: dict, *, saved: int | None = None, total: int | None = None) -> str:
    lines = []
    if saved is not None:
        lines.append(f"🏪 <b>Tochkalar ro'yxati</b>: {total} ta saqlandi" + (f" (yangi: {saved})" if saved != total else ""))
        lines.append("")
    if res["exact"]:
        lines.append(f"✅ <b>Topildi</b> ({len(res['exact'])} ta):")
        for nm, a in res["exact"]:
            same = tokens(nm) == tokens(a["name"])
            lines.append(f"• {esc(a['name'])}" if same else f"• {esc(nm)} → {esc(a['name'])}")
        lines.append("")
    if res["fuzzy"]:
        lines.append(f"🟡 <b>Taxminan topildi — tekshiring</b> ({len(res['fuzzy'])} ta, saqlandi):")
        for nm, a in res["fuzzy"]:
            lines.append(f"• {esc(nm)} → {esc(a['name'])}")
        lines.append("")
    if res["ambiguous"]:
        lines.append(f"❓ <b>Bir nechta o'xshash</b> ({len(res['ambiguous'])} ta, saqlanmadi):")
        for nm, cands in res["ambiguous"]:
            lines.append(f"• {esc(nm)}: " + " / ".join(esc(c["name"]) for c in cands))
        lines.append("")
    if res["missing"]:
        lines.append(f"❌ <b>MoySklad'da topilmadi</b> ({len(res['missing'])} ta, saqlanmadi):")
        for nm in res["missing"]:
            lines.append(f"• {esc(nm)}")
        lines.append("")
    dup: dict[str, list[str]] = {}
    for nm, a in res["exact"] + res["fuzzy"]:
        dup.setdefault(a["name"], []).append(nm)
    for agent, nms in dup.items():
        if len(nms) > 1:
            lines.append(f"ℹ️ {', '.join(esc(n) for n in nms)} — MoySklad'da bitta kontragent: {esc(agent)}")
    if res["fuzzy"] or res["ambiguous"] or res["missing"]:
        lines.append("")
        lines.append("To'g'rilash: /tochka_qosh va keyingi qatorlarda MoySklad'dagi aniq nom (yoki kontragent havolasi); "
                     "noto'g'risini /tochka_ochir bilan olib tashlang.")
    return "\n".join(lines).strip()


def to_items(res: dict) -> list[dict]:
    return [{"agent_id": a["id"], "agent_name": a["name"], "label": nm} for nm, a in res["exact"] + res["fuzzy"]]


async def seed_if_empty(bot) -> None:
    """Baza bo'sh va boshlang'ich ro'yxat hali qo'llanmagan bo'lsa — tochkalar_seed.json dagi nomlarni moslab saqlaydi
    va natijani adminlarga yuboradi. Bir marta ishlaydi (keyin /tochkalar bilan boshqariladi)."""
    if database.tochka_watch_all() or database.vil_meta_get(SEED_FLAG) or not SEED_FILE.exists():
        return
    names = json.loads(SEED_FILE.read_text(encoding="utf-8")).get("names") or []
    if not names:
        return
    res = match_names(names, await load_counterparties())
    new = database.tochka_watch_add(to_items(res))
    database.vil_meta_set(SEED_FLAG, "1")
    text = format_match(res, saved=new, total=len(database.tochka_watch_all()))
    for uid in config.ADMIN_IDS:
        try:
            await tg_text.send_long(bot, uid, text)
        except Exception:
            logger.exception("Tochkalar ro'yxati natijasini (%s) ga yuborib bo'lmadi", uid)


# ----------------------------------------------------------------------
# Zakazlarni o'qish
# ----------------------------------------------------------------------
async def _skip_state_hrefs() -> set[str]:
    if not config.TOCHKA_SKIP_STATES:
        return set()
    skip = {s.lower().replace("ё", "е") for s in config.TOCHKA_SKIP_STATES}
    try:
        data = await api._request("GET", "/entity/customerorder/metadata")
    except api.MoySkladError:
        logger.warning("Zakaz holatlarini o'qib bo'lmadi — bekor qilinganlar ham hisobga olinadi", exc_info=True)
        return set()
    return {s["meta"]["href"] for s in data.get("states") or []
            if (s.get("name") or "").lower().replace("ё", "е") in skip and s.get("meta")}


def _href_id(obj: dict | None) -> str:
    return (((obj or {}).get("meta") or {}).get("href") or "").rsplit("/", 1)[-1].split("?")[0]


async def orders(since: datetime, until: datetime, *, positions: bool = False) -> list[dict]:
    """[since; until] oralig'ida YARATILGAN zakazlar (bekor qilinganlarsiz), qisqa ko'rinishda:
    [{"agent": kontragent id, "items": [(tovar id, miqdor)]}]. positions=True bo'lsa tovarlari ham (expand, 100 tadan)."""
    skip = await _skip_state_hrefs()
    params = {"filter": f"created>={_msk(since)};created<={_msk(until)}", "order": "created,asc"}
    if positions:
        params["expand"] = "positions"
    out = []
    async for page in api.iter_rows("/entity/customerorder", params, page_size=100 if positions else None):
        for r in page:
            if (((r.get("state") or {}).get("meta") or {}).get("href")) in skip:
                continue
            row = {"agent": _href_id(r.get("agent")), "items": []}
            if positions:
                pos = r.get("positions")
                for p in (pos.get("rows") or []) if isinstance(pos, dict) else []:
                    pid = _href_id(p.get("assortment"))
                    if pid:
                        row["items"].append((pid, float(p.get("quantity") or 0)))
            out.append(row)
    return out


# ----------------------------------------------------------------------
# 1) Zakaz bermagan tochkalar
# ----------------------------------------------------------------------
async def missing_report(now: datetime | None = None) -> dict | None:
    """-> {"missing": [tochka...], "ordered": N, "total": N, "since", "until"}; ro'yxat bo'sh bo'lsa None."""
    watch = database.tochka_watch_all()
    if not watch:
        return None
    until = now or datetime.now(TASHKENT)
    since = until - timedelta(hours=config.TOCHKA_WATCH_HOURS)
    got = {o["agent"] for o in await orders(since, until)}
    missing = [w for w in watch if w["agent_id"] not in got]
    return {"missing": missing, "ordered": len(watch) - len(missing), "total": len(watch), "since": since, "until": until}


def format_missing(rep: dict) -> str:
    period = f"{_fmt(rep['since'])} — {_fmt(rep['until'])}"
    if not rep["missing"]:
        return f"✅ <b>Hamma tochkalar zakaz berdi</b> ({rep['total']} ta)\n🕖 {period}"
    lines = [f"🏪 <b>Zakaz bermagan tochkalar: {len(rep['missing'])} ta</b> ({rep['total']} tadan)",
             f"🕖 {period}", ""]
    for i, w in enumerate(rep["missing"], 1):
        lines.append(f"{i}. {esc(w['agent_name'])}")
    return "\n".join(lines)


async def notify_missing(bot) -> None:
    rep = await missing_report()
    if rep is None:
        logger.info("Tochkalar ro'yxati bo'sh — zakaz tekshiruvi o'tkazib yuborildi (/tochkalar bilan bering).")
        return
    text = format_missing(rep)
    for uid in config.TOCHKA_WATCH_IDS:
        try:
            await tg_text.send_long(bot, uid, text)
        except Exception:
            logger.exception("Zakaz bermagan tochkalar xabarini (%s) ga yuborib bo'lmadi", uid)


# ----------------------------------------------------------------------
# 2) Tochkalar oladigan tovarlardan kam qolganlari
# ----------------------------------------------------------------------
async def stock_report(now: datetime | None = None) -> dict:
    """-> {"out": [...], "low": [...], "products": N, "days", "cover", "scope": "list"|"all", "points": N}
    har qator: {id, name, total, per_day, days_left}"""
    until = now or datetime.now(TASHKENT)
    since = until - timedelta(days=config.TOCHKA_STOCK_DAYS)
    watch = {w["agent_id"] for w in database.tochka_watch_all()}
    demand: dict[str, float] = {}
    for o in await orders(since, until, positions=True):
        if watch and o["agent"] not in watch:
            continue
        for pid, qty in o["items"]:
            demand[pid] = demand.get(pid, 0.0) + qty
    stores = await get_catalog("store")
    table = await stock_table(stores[:8], flt="all", limit=100000)
    by_id = {r["id"]: r for r in table["rows"]}
    low, out = [], []
    for pid, qty in demand.items():
        r = by_id.get(pid)
        if r is None or qty <= 0:
            continue                                     # xizmat / komplekt — qoldig'i yo'q
        per_day = qty / config.TOCHKA_STOCK_DAYS
        total = float(r["total"])
        row = {"id": pid, "name": r["name"], "total": total, "per_day": per_day,
               "days_left": total / per_day if per_day else 0}
        if total <= 0:
            out.append(row)
        elif total < per_day * config.TOCHKA_STOCK_COVER:
            low.append(row)
    out.sort(key=lambda x: x["name"].lower())
    low.sort(key=lambda x: (x["days_left"], x["name"].lower()))
    return {"out": out, "low": low, "products": len(demand), "days": config.TOCHKA_STOCK_DAYS,
            "cover": config.TOCHKA_STOCK_COVER, "scope": "list" if watch else "all", "points": len(watch)}


def format_stock(rep: dict) -> str:
    who = f"{rep['points']} ta tochka" if rep["scope"] == "list" else "barcha mijozlar"
    basis = (f"{who} so'nggi {rep['days']} kunda olgan {rep['products']} xil tovar bo'yicha; "
             f"qoldig'i {_num(rep['cover'])} kunlik ehtiyojdan kami")
    if not rep["out"] and not rep["low"]:
        return f"✅ <b>Tochkalar oladigan tovarlar yetarli</b>\n<i>{basis}</i>"
    lines = [f"📦 <b>Tochkalar oladigan tovarlardan kam qolgani: {len(rep['out']) + len(rep['low'])} ta</b>",
             f"<i>{basis}</i>", ""]
    if rep["out"]:
        lines.append(f"⛔ <b>Tugagan</b> ({len(rep['out'])} ta):")
        for i, r in enumerate(rep["out"], 1):
            lines.append(f"{i}. {esc(r['name'])} — qoldiq <b>{_num(r['total'])}</b>, kuniga ~{_num(r['per_day'])}")
        lines.append("")
    if rep["low"]:
        lines.append(f"📉 <b>Kam qolgan</b> ({len(rep['low'])} ta):")
        for i, r in enumerate(rep["low"], 1):
            lines.append(f"{i}. {esc(r['name'])} — qoldiq <b>{_num(r['total'])}</b>, kuniga ~{_num(r['per_day'])}"
                         f" (~{_num(round(r['days_left'], 1))} kunga)")
    return "\n".join(lines).strip()


async def notify_stock(bot) -> None:
    text = format_stock(await stock_report())
    for uid in config.TOCHKA_STOCK_IDS:
        try:
            await tg_text.send_long(bot, uid, text)
        except Exception:
            logger.exception("Qoldiq eslatmasini (%s) ga yuborib bo'lmadi", uid)


# ----------------------------------------------------------------------
# Kunlik ishga tushirish
# ----------------------------------------------------------------------
async def _loop(at: str, job, bot, title: str) -> None:
    if next_at(at) is None:
        logger.info("%s o'chiq (vaqt bo'sh yoki noto'g'ri).", title)
        return
    while True:
        await asyncio.sleep(max((next_at(at) - datetime.now(TASHKENT)).total_seconds(), 1))
        try:
            await job(bot)
        except Exception:
            logger.exception("%s xatosi", title)
        await asyncio.sleep(120)                     # bir daqiqada ikki marta yuborilmasin


async def run(bot) -> None:
    """Bot ishga tushganda: boshlang'ich ro'yxat (kerak bo'lsa) va ikkala kunlik vazifa."""
    try:
        await seed_if_empty(bot)
    except Exception:
        logger.exception("Boshlang'ich tochkalar ro'yxatini moslab bo'lmadi (keyingi ishga tushishda qayta uriniladi)")
    await asyncio.gather(
        _loop(config.TOCHKA_WATCH_AT, notify_missing, bot, "Zakaz bermagan tochkalar xabari"),
        _loop(config.TOCHKA_STOCK_AT, notify_stock, bot, "Tochkalar qoldiq eslatmasi"),
    )
