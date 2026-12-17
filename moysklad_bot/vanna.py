"""vanna.py — kafelardagi vannalar hisobi (faqat dona, pul hisobi yo'q).

Qanday ishlaydi:
  1) Yordamchi (yoki admin) Ilova'da kafeni qo'shadi: MoySklad kontragenti, kafening to'liq nomi va hozir kafeda
     nechta vanna borligi (boshlang'ich qoldiq).
  2) Shu paytdan keyingi har bir o'tkazilgan Отгрузка (demand) shu kontragentga bo'lsa, undagi vanna tovarlari
     soni avtomatik qo'shiladi. Vanna tovarlari: admin tanlagan tovarlar yoki nomida kalit so'z borlari
     (standart: «ванна», «vanna»).
  3) Vannalar qaytib kelganda yordamchi Ilova'da sonini yozadi — kafedagi son kamayadi.
  4) Istalgan payt «Sanab chiqdim: N ta» — yangi boshlang'ich nuqta (keyingi hisob shundan boshlanadi).

Hisob har safar MoySklad'dan qaytadan olinadi: kafedagi vanna = oxirgi boshlang'ich son + undan keyin o'tkazilgan
otgruzkalardagi vannalar − undan keyin qaytganlari. Shuning uchun otgruzka tahrirlansa, o'chirilsa yoki
o'tkazilmagan holatga qaytarilsa ham hech narsa ikki marta sanalmaydi. Kim, qachon, nima yozgani bazada saqlanadi.
MoySklad'da hech narsa yaratilmaydi va o'zgartirilmaydi — faqat o'qiladi.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import database
import moysklad_api as api

logger = logging.getLogger(__name__)

TASHKENT = timezone(timedelta(hours=5))
MOSCOW = timezone(timedelta(hours=3))
DEFAULT_KEYWORDS = ["ванна", "vanna"]
CACHE_TTL = 60          # soniya: otgruzkalar shuncha vaqt keshda turadi (har bosishda MoySklad'ga bormaslik uchun)
AGENT_CHUNK = 15        # bitta so'rovda nechta kontragent (URL uzun bo'lib ketmasligi uchun)
MAX_QTY = 100_000
KINDS = {"start": "Boshlang'ich", "set": "Sanab chiqildi", "return": "Qaytdi"}

esc = html.escape


class VannaError(ValueError):
    """Foydalanuvchiga ko'rsatiladigan xato (matni o'zbekcha)."""


# ----------------------------------------------------------------------
# Baza
# ----------------------------------------------------------------------
def _meta_get(k: str) -> str | None:
    with database._conn() as conn:
        r = conn.execute("SELECT v FROM vanna_meta WHERE k = ?", (k,)).fetchone()
        return r["v"] if r else None


def _meta_set(k: str, v: str) -> None:
    with database._conn() as conn:
        conn.execute("INSERT INTO vanna_meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, v))


def cafes_all() -> list[dict]:
    with database._conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM vanna_cafes ORDER BY label COLLATE NOCASE")]


def cafe_get(cafe_id: int) -> dict | None:
    with database._conn() as conn:
        r = conn.execute("SELECT * FROM vanna_cafes WHERE id = ?", (cafe_id,)).fetchone()
        return dict(r) if r else None


def events_of(cafe_ids: list[int] | None = None) -> list[dict]:
    with database._conn() as conn:
        if cafe_ids is None:
            rows = conn.execute("SELECT * FROM vanna_events ORDER BY at, id")
        else:
            marks = ",".join("?" * len(cafe_ids)) or "NULL"
            rows = conn.execute(f"SELECT * FROM vanna_events WHERE cafe_id IN ({marks}) ORDER BY at, id", cafe_ids)
        return [dict(r) for r in rows]


def _qty(raw) -> int:
    try:
        q = float(str(raw).replace(",", ".").strip())
    except (TypeError, ValueError):
        raise VannaError("Sonni raqam bilan yozing.") from None
    if q != int(q):
        raise VannaError("Vanna soni butun bo'lishi kerak.")
    q = int(q)
    if q < 0 or q > MAX_QTY:
        raise VannaError("Son 0 dan kichik yoki juda katta bo'lmasin.")
    return q


def add_cafe(agent_id: str, agent_name: str, label: str, qty, *, user_id: int | None, user_name: str = "",
             rid: str | None = None, now: int | None = None) -> dict:
    """Yangi kafe + boshlang'ich qoldiq. Kontragent allaqachon ro'yxatda bo'lsa — xato (bitta kafe bir marta)."""
    agent_id = str(agent_id or "").strip()
    label = " ".join(str(label or "").split())[:200] or str(agent_name or "").strip()
    if not agent_id:
        raise VannaError("MoySklad'dagi kontragentni tanlang.")
    if not label:
        raise VannaError("Kafe nomini yozing.")
    q = _qty(qty)
    now = now or int(time.time())
    with database._conn() as conn:
        if rid:
            old = conn.execute("SELECT cafe_id FROM vanna_events WHERE rid = ?", (rid,)).fetchone()
            if old:
                return cafe_get(old["cafe_id"]) or {}
        have = conn.execute("SELECT label FROM vanna_cafes WHERE agent_id = ?", (agent_id,)).fetchone()
        if have:
            raise VannaError(f"Bu kontragent ro'yxatda bor: «{have['label']}».")
        cur = conn.execute(
            "INSERT INTO vanna_cafes (agent_id, agent_name, label, created_at, created_by, created_by_name) "
            "VALUES (?, ?, ?, ?, ?, ?)", (agent_id, str(agent_name or label)[:255], label, now, user_id, user_name))
        cafe_id = cur.lastrowid
        conn.execute("INSERT INTO vanna_events (cafe_id, kind, qty, at, user_id, user_name, rid) VALUES (?, 'start', ?, ?, ?, ?, ?)",
                     (cafe_id, q, now, user_id, user_name, rid or None))
    return cafe_get(cafe_id) or {}


def add_event(cafe_id: int, kind: str, qty, *, user_id: int | None, user_name: str = "", note: str = "",
              rid: str | None = None, now: int | None = None) -> dict:
    """kind: return (qaytgan vannalar) yoki set (sanab chiqildi — yangi boshlang'ich son)."""
    if kind not in ("return", "set"):
        raise VannaError("Noma'lum amal.")
    if not cafe_get(cafe_id):
        raise VannaError("Kafe topilmadi.")
    q = _qty(qty)
    if kind == "return" and q == 0:
        raise VannaError("Qaytgan vannalar sonini yozing.")
    now = now or int(time.time())
    with database._conn() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO vanna_events (cafe_id, kind, qty, at, user_id, user_name, note, rid) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (cafe_id, kind, q, now, user_id, user_name, str(note or "")[:300], rid or None))
            eid = cur.lastrowid
        except sqlite3.IntegrityError:            # shu rid bilan allaqachon yozilgan (tugma ikki marta bosildi)
            eid = conn.execute("SELECT id FROM vanna_events WHERE rid = ?", (rid,)).fetchone()["id"]
        return dict(conn.execute("SELECT * FROM vanna_events WHERE id = ?", (eid,)).fetchone())


def delete_event(event_id: int) -> dict | None:
    """Xato yozuvni o'chirish (faqat admin). Kafening birinchi (boshlang'ich) yozuvi o'chirilmaydi."""
    with database._conn() as conn:
        r = conn.execute("SELECT * FROM vanna_events WHERE id = ?", (event_id,)).fetchone()
        if not r:
            return None
        first = conn.execute("SELECT MIN(id) AS m FROM vanna_events WHERE cafe_id = ?", (r["cafe_id"],)).fetchone()["m"]
        if r["id"] == first:
            raise VannaError("Boshlang'ich yozuvni o'chirib bo'lmaydi — «Sanab chiqdim» bilan to'g'rilang.")
        conn.execute("DELETE FROM vanna_events WHERE id = ?", (event_id,))
        return dict(r)


def delete_cafe(cafe_id: int) -> bool:
    with database._conn() as conn:
        n = conn.execute("DELETE FROM vanna_cafes WHERE id = ?", (cafe_id,)).rowcount
        conn.execute("DELETE FROM vanna_events WHERE cafe_id = ?", (cafe_id,))
    _CACHE.clear()
    return bool(n)


def rename_cafe(cafe_id: int, label: str) -> None:
    label = " ".join(str(label or "").split())[:200]
    if not label:
        raise VannaError("Kafe nomini yozing.")
    with database._conn() as conn:
        if not conn.execute("UPDATE vanna_cafes SET label = ? WHERE id = ?", (label, cafe_id)).rowcount:
            raise VannaError("Kafe topilmadi.")


# ----------------------------------------------------------------------
# Qaysi tovarlar «vanna»
# ----------------------------------------------------------------------
def _norm(s: str) -> str:
    return " ".join(str(s or "").lower().replace("ё", "е").split())


def settings() -> dict:
    """{"keywords": [...], "products": [{id, name}]}. products bo'sh bo'lmasa — faqat shular hisoblanadi."""
    raw = _meta_get("settings")
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    kws = data.get("keywords")
    return {"keywords": [k for k in (kws if isinstance(kws, list) else DEFAULT_KEYWORDS) if _norm(k)],
            "products": [p for p in data.get("products") or [] if isinstance(p, dict) and p.get("id")]}


def save_settings(keywords, products) -> dict:
    if isinstance(keywords, str):
        keywords = keywords.replace(";", ",").split(",")
    kws = []
    for k in keywords or []:
        k = " ".join(str(k).split())[:60]
        if k and _norm(k) not in {_norm(x) for x in kws}:
            kws.append(k)
    prods = [{"id": str(p["id"]), "name": str(p.get("name") or "")[:255]}
             for p in (products or []) if isinstance(p, dict) and p.get("id")][:50]
    if not kws and not prods:
        raise VannaError("Kamida bitta kalit so'z yoki tovar kerak.")
    _meta_set("settings", json.dumps({"keywords": kws, "products": prods}, ensure_ascii=False))
    _CACHE.clear()
    return settings()


def is_vanna(product_id: str, name: str, conf: dict | None = None) -> bool:
    conf = conf or settings()
    if conf["products"]:
        return product_id in {p["id"] for p in conf["products"]}
    n = _norm(name)
    return any(_norm(k) in n for k in conf["keywords"])


# ----------------------------------------------------------------------
# MoySklad otgruzkalari
# ----------------------------------------------------------------------
def _href_id(obj: dict | None) -> str:
    return (((obj or {}).get("meta") or {}).get("href") or "").rsplit("/", 1)[-1].split("?")[0]


def _msk(ts: int) -> str:
    return datetime.fromtimestamp(ts, MOSCOW).strftime("%Y-%m-%d %H:%M:%S")


def parse_moment(m: str | None) -> int | None:
    """MoySklad vaqti («2026-12-17 10:30:00.000», Moskva) -> unix."""
    if not m:
        return None
    try:
        return int(datetime.strptime(str(m)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=MOSCOW).timestamp())
    except ValueError:
        return None


_CACHE: dict[tuple, tuple[float, list[dict]]] = {}
_NAMES: dict[str, str] = {}


async def _product_name(pid: str, href: str) -> str:
    if pid not in _NAMES:
        try:
            _NAMES[pid] = (await api._request("GET", href)).get("name") or ""
        except api.MoySkladError:
            logger.warning("Vanna: tovar nomini o'qib bo'lmadi: %s", pid, exc_info=True)
            return ""
    return _NAMES[pid]


async def shipments(agent_ids: list[str], since: int, *, refresh: bool = False) -> list[dict]:
    """since dan keyin o'tkazilgan otgruzkalar (shu kontragentlarga), faqat vanna qatorlari bilan:
    [{"id", "name", "agent", "at", "qty", "items": [(nom, son)]}]. Vannasizlari tashlab yuboriladi."""
    agent_ids = sorted(set(a for a in agent_ids if a))
    if not agent_ids:
        return []
    conf = settings()
    key = (tuple(agent_ids), since, json.dumps(conf, sort_keys=True))
    hit = _CACHE.get(key)
    if hit and not refresh and time.monotonic() - hit[0] < CACHE_TTL:
        return hit[1]
    out: list[dict] = []
    for i in range(0, len(agent_ids), AGENT_CHUNK):
        part = agent_ids[i:i + AGENT_CHUNK]
        flt = ";".join(f"agent={api.make_meta('counterparty', a)['meta']['href']}" for a in part)
        params = {"filter": f"{flt};moment>{_msk(since)}", "expand": "positions.assortment", "order": "moment,asc"}
        async for page in api.iter_rows("/entity/demand", params, page_size=100):
            for d in page:
                if d.get("applicable") is False:          # o'tkazilmagan (qoralama) otgruzka hisobmas
                    continue
                at = parse_moment(d.get("moment"))
                if at is None or at <= since:
                    continue
                items = []
                pos = d.get("positions")
                for p in (pos.get("rows") or []) if isinstance(pos, dict) else []:
                    asr = p.get("assortment") or {}
                    pid = _href_id(asr)
                    name = asr.get("name")
                    if name is None and pid:
                        name = await _product_name(pid, asr["meta"]["href"])
                    if pid and is_vanna(pid, name or "", conf):
                        items.append((name or "?", round(float(p.get("quantity") or 0))))
                qty = sum(q for _, q in items)
                if qty:
                    out.append({"id": d.get("id") or _href_id(d), "name": d.get("name") or "", "agent": _href_id(d.get("agent")),
                                "at": at, "qty": qty, "items": items})
    _CACHE[key] = (time.monotonic(), out)
    return out


# ----------------------------------------------------------------------
# Hisob
# ----------------------------------------------------------------------
def compute(cafe: dict, events: list[dict], ships: list[dict]) -> dict:
    """Kafedagi hozirgi vanna soni: oxirgi boshlang'ich (start/set) + keyingi otgruzkalar − keyingi qaytganlar."""
    evs = sorted((e for e in events if e["cafe_id"] == cafe["id"]), key=lambda e: (e["at"], e["id"]))
    base = None
    for e in evs:
        if e["kind"] in ("start", "set"):
            base = e
    if base is None:
        return {"current": 0, "base": 0, "base_at": cafe.get("created_at"), "given": 0, "returned": 0,
                "ships": [], "last_at": None}
    after = [e for e in evs if (e["at"], e["id"]) > (base["at"], base["id"])]
    mine = [s for s in ships if s["agent"] == cafe["agent_id"] and s["at"] > base["at"]]
    given = sum(s["qty"] for s in mine)
    returned = sum(e["qty"] for e in after if e["kind"] == "return")
    last = max([e["at"] for e in evs] + [s["at"] for s in mine], default=None)
    return {"current": base["qty"] + given - returned, "base": base["qty"], "base_at": base["at"],
            "given": given, "returned": returned, "ships": mine, "last_at": last}


def _since(cafes: list[dict], events: list[dict]) -> int:
    """Eng eski boshlang'ich nuqta (undan oldingi otgruzkalar hech kimga kerak emas)."""
    bases = {}
    for e in sorted(events, key=lambda e: (e["at"], e["id"])):
        if e["kind"] in ("start", "set"):
            bases[e["cafe_id"]] = e["at"]
    ids = {c["id"] for c in cafes}
    return min((t for cid, t in bases.items() if cid in ids), default=int(time.time()))


def _when(ts: int | None) -> str:
    return datetime.fromtimestamp(ts, TASHKENT).strftime("%d.%m.%Y %H:%M") if ts else ""


async def overview(*, refresh: bool = False) -> dict:
    """Hamma kafelar: [{id, label, agent_name, current, given, returned, base, last_at}]."""
    cafes = cafes_all()
    events = events_of()
    err = None
    ships: list[dict] = []
    if cafes:
        try:
            ships = await shipments([c["agent_id"] for c in cafes], _since(cafes, events), refresh=refresh)
        except api.MoySkladError as e:          # MoySklad ishlamasa ham ro'yxat (otgruzkalarsiz) ko'rinsin
            logger.warning("Vanna: otgruzkalarni o'qib bo'lmadi: %s", e)
            err = str(e)
    rows = []
    for c in cafes:
        r = compute(c, events, ships)
        rows.append({"id": c["id"], "label": c["label"], "agent_name": c["agent_name"], "agent_id": c["agent_id"],
                     "current": r["current"], "given": r["given"], "returned": r["returned"], "base": r["base"],
                     "base_at": r["base_at"], "last_at": r["last_at"]})
    return {"rows": rows, "total": sum(r["current"] for r in rows), "error": err, "settings": settings()}


async def detail(cafe_id: int, *, refresh: bool = False) -> dict:
    cafe = cafe_get(cafe_id)
    if not cafe:
        raise VannaError("Kafe topilmadi.")
    events = events_of([cafe_id])
    err = None
    base_at = _since([cafe], events)
    try:
        ships = await shipments([cafe["agent_id"]], base_at, refresh=refresh)
    except api.MoySkladError as e:
        ships, err = [], str(e)
    r = compute(cafe, events, ships)
    hist = [{"type": "event", "id": e["id"], "kind": e["kind"], "qty": e["qty"], "at": e["at"],
             "user": e.get("user_name") or "", "note": e.get("note") or ""} for e in events]
    hist += [{"type": "ship", "id": s["id"], "name": s["name"], "qty": s["qty"], "at": s["at"],
              "items": [{"name": n, "qty": q} for n, q in s["items"]]} for s in r["ships"]]
    hist.sort(key=lambda h: h["at"], reverse=True)
    return {"cafe": {"id": cafe["id"], "label": cafe["label"], "agent_name": cafe["agent_name"],
                     "agent_id": cafe["agent_id"], "created_by": cafe.get("created_by_name") or ""},
            **{k: r[k] for k in ("current", "base", "base_at", "given", "returned", "last_at")},
            "history": hist, "error": err}


def format_overview(ov: dict) -> str:
    """Chat uchun (/vannalar) matn."""
    if not ov["rows"]:
        return ("🧊 Vanna hisobidagi kafelar hali yo'q.\n"
                "Ilova → «Vanna» bo'limida kafeni qo'shing: nomi va hozir nechta vanna borligi.")
    lines = [f"🧊 <b>Kafelardagi vannalar: jami {ov['total']} ta</b>", ""]
    for r in sorted(ov["rows"], key=lambda r: -r["current"]):
        extra = []
        if r["given"]:
            extra.append(f"+{r['given']} berildi")
        if r["returned"]:
            extra.append(f"−{r['returned']} qaytdi")
        tail = f" <i>({', '.join(extra)})</i>" if extra else ""
        lines.append(f"• {esc(r['label'])}: <b>{r['current']}</b> ta{tail}")
    if ov.get("error"):
        lines += ["", f"⚠️ Otgruzkalar o'qilmadi, son eskirgan bo'lishi mumkin: {esc(ov['error'])}"]
    kw = ov["settings"]
    lines += ["", "Vanna deb sanaladigan tovarlar: " + esc(
        ", ".join(p["name"] for p in kw["products"]) if kw["products"] else "nomida «" + "», «".join(kw["keywords"]) + "» borlari")]
    return "\n".join(lines)


async def run_overview(refresh: bool = False) -> dict:
    return await asyncio.wait_for(overview(refresh=refresh), timeout=120)
