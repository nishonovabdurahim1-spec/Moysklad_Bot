"""resplit.py — ESKI nakladnoylarni (MoySklad'da allaqachon bor otgruzkalarni) 6 oylik tovar bo'yicha ikkiga ajratish.

Bitta kontragent va davr tanlanadi. Har bir otgruzkada «Птичье молоко» / «Пробиотик» (config.LONG_SHELF_KEYWORDS) bo'lsa:
  • asl nakladnoyda faqat qolgan tovarlar qoladi (raqami, holati, sanasi o'zgarmaydi);
  • 6 oylik tovarlar uchun YANGI nakladnoy: xuddi shu sana-vaqt, xuddi shu zakazga bog'langan, holati config.LONG_SHELF_STATE («Не оплачено»).
Xavfsizlik: avval ko'rib chiqish (preview), keyin tasdiq; to'langan nakladnoy o'tkazib yuboriladi; yangisi yaratilmasa asl nakladnoy tovarlari qaytariladi;
qayta ishga tushirish xavfsiz (ajratilgan nakladnoyda 6 oylik tovardan boshqasi qolmaydi, ikkinchi marta ajratilmaydi)."""
import logging
import re
from datetime import date, datetime, timedelta

import autoship
import config
import moysklad_api as api

logger = logging.getLogger(__name__)

_DATE_RE = re.compile(r"^(\d{1,2})[./](\d{1,2})[./](\d{4})$|^(\d{4})-(\d{2})-(\d{2})$")
LONG_DESCRIPTION = "6 oylik tovar"
MAX_DEMANDS = 300


class ResplitError(Exception):
    pass


# ----------------------------------------------------------------------
# Buyruq matni: «Межик сити 01.10.2026 15.12.2026»
# ----------------------------------------------------------------------
def parse_date(s: str) -> date | None:
    m = _DATE_RE.match(s.strip())
    if not m:
        return None
    try:
        if m.group(1):
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        return date(int(m.group(4)), int(m.group(5)), int(m.group(6)))
    except ValueError:
        return None


def months_ago(d: date, n: int) -> date:
    """d dan n oy oldingi sana (oy oxiri bo'lsa — o'sha oyning oxirgi kuni)."""
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    m += 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    return date(y, m, 28)


def parse_args(text: str, today: date | None = None) -> tuple[str, date, date]:
    """(kontragent nomi, dan, gacha). Sanalar berilmasa — oxirgi 6 oy. Bitta sana — shundan bugungacha."""
    today = today or (datetime.utcnow() + timedelta(hours=5)).date()
    parts = (text or "").split()
    dates: list[date] = []
    while parts and len(dates) < 2 and (d := parse_date(parts[-1])):
        dates.insert(0, d)
        parts.pop()
    name = " ".join(parts).strip()
    if not name:
        raise ResplitError("Kontragent nomini yozing. Masalan:\n/ajrat Межик сити 01.10.2026 15.12.2026")
    if len(dates) == 2:
        start, end = dates
    elif len(dates) == 1:
        start, end = dates[0], today
    else:
        start, end = months_ago(today, 6), today
    if end < start:
        raise ResplitError("Oxirgi sana boshlang'ich sanadan oldin bo'lib qoldi.")
    return name, start, end


# ----------------------------------------------------------------------
# MoySklad
# ----------------------------------------------------------------------
async def find_agent(query: str) -> dict:
    rows = await api.search_counterparty(query, limit=10)
    q = autoship.norm(query)
    exact = [r for r in rows if autoship.norm(r.get("name")) == q]
    if len(exact) == 1:
        return exact[0]
    cand = exact or [r for r in rows if q in autoship.norm(r.get("name"))] or rows
    if not cand:
        raise ResplitError(f"«{query}» kontragenti MoySklad'da topilmadi.")
    if len(cand) > 1:
        names = "\n".join(f"• {r.get('name')}" for r in cand[:8])
        raise ResplitError(f"«{query}» bo'yicha bir nechta kontragent topildi — aniqroq yozing:\n{names}")
    return cand[0]


async def list_demands(agent: dict, start: date, end: date) -> list[dict]:
    """Davr — Toshkent sanasi bilan (MoySklad vaqti Moskva: -2 soat)."""
    lo = api.tashkent_to_moysklad(f"{start:%Y-%m-%d} 00:00")
    hi = api.tashkent_to_moysklad(f"{end + timedelta(days=1):%Y-%m-%d} 00:00")
    flt = f"agent={agent['meta']['href']};moment>={lo};moment<{hi}"
    out: list[dict] = []
    offset = 0
    while True:
        data = await api._request("GET", "/entity/demand",
                                  params={"filter": flt, "order": "moment,asc", "limit": 100, "offset": offset})
        rows = data.get("rows", [])
        out += rows
        if len(rows) < 100 or len(out) >= MAX_DEMANDS:
            break
        offset += 100
    if len(out) > MAX_DEMANDS:
        raise ResplitError(f"Nakladnoy juda ko'p (>{MAX_DEMANDS}). Davrni qisqartiring.")
    return out


async def positions_of(demand_id: str) -> list[dict]:
    data = await api._request("GET", f"/entity/demand/{demand_id}/positions", params={"expand": "assortment", "limit": 1000})
    return data.get("rows", [])


def clean_position(p: dict) -> dict:
    out = {"assortment": {"meta": p["assortment"]["meta"]}, "quantity": p.get("quantity", 0), "price": p.get("price", 0)}
    for k in ("discount", "vat", "vatEnabled"):
        if k in p:
            out[k] = p[k]
    return out


def split_rows(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    rest, long_ = [], []
    for p in rows:
        (long_ if autoship.is_long_shelf((p.get("assortment") or {}).get("name")) else rest).append(p)
    return rest, long_


def _tash(moment: str | None) -> str:
    try:
        t = datetime.strptime((moment or "")[:19], "%Y-%m-%d %H:%M:%S") + timedelta(hours=2)
        return t.strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return moment or "?"


def _paid(d: dict) -> float:
    return float(d.get("payedSum") or 0)


def _state_href(d: dict) -> str:
    return ((d.get("state") or {}).get("meta") or {}).get("href", "")


async def build_plan(agent: dict, start: date, end: date) -> list[dict]:
    """Har bir nakladnoy uchun: {id, name, moment, kind, long:[(nom, miqdor)], paid, restate}. kind: split | only_long | paid
    restate=True — faqat 6 oylik tovarli nakladnoy hali LONG_SHELF_STATE holatida emas (tasdiqlansa holati o'zgartiriladi)."""
    long_href = (await _long_state()).get("href", "")
    plan = []
    for d in await list_demands(agent, start, end):
        rows = await positions_of(d["id"])
        rest, long_ = split_rows(rows)
        if not long_:
            continue
        kind = "paid" if _paid(d) > 0 else ("only_long" if not rest else "split")
        plan.append({"id": d["id"], "name": d.get("name", "?"), "moment": d.get("moment"), "kind": kind, "paid": _paid(d),
                     "restate": kind == "only_long" and _state_href(d) != long_href,
                     "long": [((p["assortment"].get("name") or "?"), p.get("quantity", 0)) for p in long_],
                     "sum": sum(p.get("quantity", 0) * p.get("price", 0) for p in long_) / 100})
    return plan


def _qty(q: float) -> str:
    return str(int(q)) if float(q).is_integer() else f"{q:g}"


def _money(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def format_plan(agent_name: str, start: date, end: date, plan: list[dict]) -> str:
    todo = [p for p in plan if p["kind"] == "split"]
    restate = [p for p in plan if p.get("restate")]
    st = _h(config.LONG_SHELF_STATE)
    lines = [f"📦 <b>{_h(agent_name)}</b> · {start:%d.%m.%Y} — {end:%d.%m.%Y}"]
    if not plan:
        return lines[0] + "\n\nBu davrda 6 oylik tovarli nakladnoy topilmadi."
    head = f"6 oylik tovar bor nakladnoy: {len(plan)} ta; ajratiladi: <b>{len(todo)}</b> ta → {len(todo)} ta yangi nakladnoy («{st}»)"
    if restate:
        head += f"; holati «{st}» ga o'tkaziladi: <b>{len(restate)}</b> ta"
    lines.append(head + "\n")
    mark = {"split": "✂️", "only_long": "➖", "paid": "💳"}
    for p in plan[:40]:
        items = ", ".join(f"{_h(n)} ×{_qty(q)}" for n, q in p["long"][:4]) + (f" …+{len(p['long']) - 4}" if len(p["long"]) > 4 else "")
        if p["kind"] == "only_long":
            note = f" — faqat 6 oylik tovar, holati «{st}» ga o'tkaziladi" if p.get("restate") else f" — faqat 6 oylik tovar, holati allaqachon «{st}»"
        else:
            note = {"paid": f" — to'langan ({_money(p['paid'] / 100)}), o'tkazib yuboriladi"}.get(p["kind"], "")
        m = "🔄" if p.get("restate") else mark[p["kind"]]
        lines.append(f"{m} № {_h(p['name'])} · {_tash(p['moment'])}{note}\n    {items} · {_money(p.get('sum', 0))} so'm")
    if len(plan) > 40:
        lines.append(f"… yana {len(plan) - 40} ta")
    lines.append("\nAjratilganda: asl nakladnoyda 6 oylik tovar qolmaydi (raqam, holat, sana o'zgarmaydi); yangi nakladnoy — xuddi shu sana-vaqt va shu zakazga bog'langan."
                 + (f" Holati o'zgaradigan nakladnoyda faqat holat o'zgaradi (tovar, sana, summa o'zgarmaydi)." if restate else ""))
    return "\n".join(lines)


def _h(s) -> str:
    import html
    return html.escape(str(s))


async def _long_state() -> dict:
    return await autoship.get_demand_state_meta(config.LONG_SHELF_STATE)


def _clean_attrs(attrs: list[dict] | None) -> list[dict]:
    out = []
    for a in attrs or []:
        v = a.get("value")
        if isinstance(v, dict) and "meta" in v:
            v = {"meta": v["meta"]}
        if a.get("meta") is not None and v is not None:
            out.append({"meta": a["meta"], "value": v})
    return out


def new_demand_body(src: dict, long_rows: list[dict], state_meta: dict) -> dict:
    body: dict = {
        "organization": {"meta": src["organization"]["meta"]},
        "agent": {"meta": src["agent"]["meta"]},
        "store": {"meta": src["store"]["meta"]},
        "moment": (src.get("moment") or "")[:19] or None,
        "state": {"meta": state_meta},
        "description": LONG_DESCRIPTION,
        "applicable": bool(src.get("applicable", True)),
        "positions": [clean_position(p) for p in long_rows],
    }
    for k in ("customerOrder", "contract", "project", "salesChannel"):
        if (src.get(k) or {}).get("meta"):
            body[k] = {"meta": src[k]["meta"]}
    for k in ("vatEnabled", "vatIncluded", "shipmentAddress"):
        if k in src:
            body[k] = src[k]
    attrs = _clean_attrs(src.get("attributes"))
    if attrs:
        body["attributes"] = attrs
    return {k: v for k, v in body.items() if v is not None}


async def split_one(demand_id: str, state_meta: dict) -> dict:
    """Bitta nakladnoyni ajratadi. {'status': 'done'|'skipped'|'error', 'name', 'new', 'text'}"""
    src = await api._request("GET", f"/entity/demand/{demand_id}")
    name = src.get("name", "?")
    if _paid(src) > 0:
        return {"status": "skipped", "name": name, "text": "to'langan nakladnoy — tegilmadi"}
    rows = await positions_of(demand_id)
    rest, long_ = split_rows(rows)
    if not long_:
        return {"status": "skipped", "name": name, "text": "6 oylik tovar yo'q (allaqachon ajratilgan)"}
    if not rest:
        return {"status": "skipped", "name": name, "text": "faqat 6 oylik tovar — ajratish shart emas"}
    all_clean = [clean_position(p) for p in rows]
    try:
        await api._request("PUT", f"/entity/demand/{demand_id}", json_body={"positions": [clean_position(p) for p in rest]})
    except api.MoySkladError as e:
        return {"status": "error", "name": name, "text": f"asl nakladnoyni o'zgartirib bo'lmadi, hech narsa o'zgarmadi ({e})"}
    try:
        new = await api._request("POST", "/entity/demand", json_body=new_demand_body(src, long_, state_meta))
    except api.MoySkladError as e:
        try:
            await api._request("PUT", f"/entity/demand/{demand_id}", json_body={"positions": all_clean})
        except api.MoySkladError:
            logger.exception("Nakladnoy %s tovarlarini tiklab bo'lmadi", name)
            return {"status": "error", "name": name,
                    "text": f"yangi nakladnoy yaratilmadi ({e}) va asl nakladnoy tovarlarini ham tiklab bo'lmadi! "
                            f"6 oylik tovar: " + ", ".join(f"{n} ×{_qty(q)}" for n, q in
                                                          [((p['assortment'].get('name') or '?'), p.get('quantity', 0)) for p in long_])}
        return {"status": "error", "name": name, "text": f"yangi nakladnoy yaratilmadi ({e}); asl nakladnoy avvalgi holatiga qaytarildi"}
    return {"status": "done", "name": name, "new": new.get("name", "?"), "text": f"→ yangi № {new.get('name', '?')}"}


async def restate_one(demand_id: str, state_meta: dict) -> dict:
    """Faqat 6 oylik tovarli nakladnoyning holatini LONG_SHELF_STATE ga o'tkazadi (boshqa hech narsa o'zgarmaydi)."""
    src = await api._request("GET", f"/entity/demand/{demand_id}")
    name = src.get("name", "?")
    if _paid(src) > 0:
        return {"status": "skipped", "name": name, "text": "to'langan nakladnoy — tegilmadi"}
    rest, long_ = split_rows(await positions_of(demand_id))
    if not long_ or rest:
        return {"status": "skipped", "name": name, "text": "endi faqat 6 oylik tovar emas — tegilmadi"}
    if _state_href(src) == state_meta.get("href"):
        return {"status": "skipped", "name": name, "text": f"holati allaqachon «{config.LONG_SHELF_STATE}»"}
    try:
        await api._request("PUT", f"/entity/demand/{demand_id}", json_body={"state": {"meta": state_meta}})
    except api.MoySkladError as e:
        return {"status": "error", "name": name, "text": f"holatni o'zgartirib bo'lmadi ({e})"}
    back = await api._request("GET", f"/entity/demand/{demand_id}")
    if _state_href(back) != state_meta.get("href"):
        return {"status": "error", "name": name, "text": "holat o'zgarmadi (MoySklad qaytarib o'qilganda)"}
    return {"status": "done", "name": name, "text": f"holati → «{config.LONG_SHELF_STATE}»"}


async def apply(demand_ids: list[str], restate_ids: list[str] | tuple = ()) -> list[dict]:
    state_meta = await _long_state()
    results = []
    jobs = [(did, split_one) for did in demand_ids] + [(did, restate_one) for did in restate_ids]
    for did, fn in jobs:                                     # ketma-ket: MoySklad so'rov limiti va xavfsizlik
        try:
            results.append(await fn(did, state_meta))
        except Exception as e:
            logger.exception("Ajratishda xato: %s", did)
            results.append({"status": "error", "name": did, "text": f"kutilmagan xato: {e}"})
    return results


def format_result(results: list[dict]) -> str:
    icon = {"done": "✅", "skipped": "↩️", "error": "❌"}
    done = sum(1 for r in results if r["status"] == "done")
    err = sum(1 for r in results if r["status"] == "error")
    head = f"📦 Natija: bajarildi <b>{done}</b> ta" + (f", xato <b>{err}</b> ta" if err else "") + f" (jami {len(results)})"
    return head + "\n\n" + "\n".join(f"{icon[r['status']]} № {_h(r['name'])} {_h(r['text'])}" for r in results[:60])
