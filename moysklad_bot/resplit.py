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
    rows, off = [], 0
    while True:      # expand faqat limit ≤ 100 da ishlaydi (aks holda tovar nomlari kelmaydi) — 100 tadan sahifalaymiz
        part = (await api._request("GET", f"/entity/demand/{demand_id}/positions",
                                   params={"expand": "assortment", "limit": 100, "offset": off})).get("rows", [])
        rows += part
        if len(part) < 100:
            return rows
        off += 100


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


def _org_href(d: dict) -> str:
    return ((d.get("organization") or {}).get("meta") or {}).get("href", "")


def _org_key(name: str | None) -> str:
    return re.sub(r"[«»\"'“”„]", " ", autoship.norm(name)).replace("  ", " ")


class Ctx:
    """Bir ishga tushirish uchun: holat, tashkilotlar (tovar so'zi -> tashkilot + hisob raqami), shartnomalar keshi."""

    def __init__(self, state_meta: dict, targets: list[tuple[str, dict, dict | None]], pay_attr: dict | None = None):
        self.state_meta = state_meta
        self.targets = targets                    # [(kalit so'z, tashkilot, hisob meta|None)]
        self.pay_attr = pay_attr                  # majburiy «Тип оплаты» (bo'sh nakladnoyga qo'yiladi)
        self._contracts: dict[str, str] = {}

    def missing_pay(self, src: dict) -> bool:
        """Nakladnoyda majburiy «Тип оплаты» yo'q — MoySklad saqlashni rad etadi."""
        if not self.pay_attr:
            return False
        href = self.pay_attr["meta"]["href"]
        return not any((a.get("meta") or {}).get("href") == href and a.get("value") not in (None, "") for a in src.get("attributes") or [])

    def target_of(self, name: str | None) -> tuple[dict, dict | None] | None:
        n = autoship.norm(name)
        for kw, org, acc in self.targets:
            if autoship.norm(kw) in n:
                return org, acc
        return None

    def groups(self, long_rows: list[dict]) -> list[tuple[tuple[dict, dict | None] | None, list[dict]]]:
        """6 oylik qatorlarni tashkilot bo'yicha guruhlaydi (qoidalar tartibida; qoidaga tushmagani — oxirida, tashkiloti o'zgarmaydi)."""
        out: dict[str, list] = {}
        tgt: dict[str, tuple | None] = {}
        for p in long_rows:
            t = self.target_of((p.get("assortment") or {}).get("name"))
            key = t[0]["meta"]["href"] if t else ""
            out.setdefault(key, []).append(p)
            tgt[key] = t
        order = [o["meta"]["href"] for _, o, _ in self.targets] + [""]
        return [(tgt[k], out[k]) for k in sorted(out, key=lambda k: order.index(k) if k in order else len(order))]

    async def contract_fits(self, src: dict, org_href: str) -> bool:
        href = ((src.get("contract") or {}).get("meta") or {}).get("href")
        if not href:
            return True
        if href not in self._contracts:
            try:
                c = await api._request("GET", "/entity/contract/" + href.rsplit("/", 1)[-1])
                self._contracts[href] = ((c.get("ownAgent") or {}).get("meta") or {}).get("href", "")
            except api.MoySkladError:
                self._contracts[href] = ""
        return self._contracts[href] == org_href


async def _org_account(org: dict) -> dict | None:
    """Tashkilotning hisob raqami: asosiysi; ro'yxat bo'sh bo'lsa — shu tashkilotning boshqa nakladnoyidagi hisob."""
    oid = org.get("id") or org["meta"]["href"].rsplit("/", 1)[-1]
    try:
        rows = (await api._request("GET", f"/entity/organization/{oid}/accounts")).get("rows", [])
    except api.MoySkladError as e:
        logger.warning("%s hisob raqamlarini o'qib bo'lmadi: %s", org.get("name"), e)
        rows = []
    rows.sort(key=lambda a: not a.get("isDefault"))
    if rows:
        return {"meta": rows[0]["meta"]}
    try:
        docs = (await api._request("GET", "/entity/demand", params={"filter": f"organization={org['meta']['href']}",
                                                                     "order": "moment,desc", "limit": 20})).get("rows", [])
    except api.MoySkladError:
        docs = []
    acc = next((d["organizationAccount"]["meta"] for d in docs if (d.get("organizationAccount") or {}).get("meta")), None)
    logger.info("%s: hisob raqami %s", org.get("name"), "boshqa nakladnoydan olindi" if acc else "topilmadi")
    return {"meta": acc} if acc else None


async def _pay_attr() -> dict | None:
    try:
        return await autoship.get_payment_attribute()
    except Exception as e:                                  # maydon yo'q yoki qiymat topilmadi — qo'shmaymiz
        logger.warning("«Тип оплаты» qiymati olinmadi: %s", e)
        return None


async def make_ctx() -> Ctx:
    targets = []
    if config.LONG_SHELF_ORGS:
        orgs = await api.list_organizations()
        for kw, want in config.LONG_SHELF_ORGS:
            w = _org_key(want)
            found = [o for o in orgs if w and w in _org_key(o.get("name"))]
            if len(found) != 1:
                names = ", ".join(o.get("name", "?") for o in orgs)
                raise ResplitError(f"«{want.strip()}» tashkiloti MoySklad'da {'topilmadi' if not found else 'bir nechta'}. Bor tashkilotlar: {names}")
            targets.append((kw.strip(), found[0], await _org_account(found[0])))
    return Ctx(await _long_state(), targets, await _pay_attr())


def _org_name(t) -> str:
    return t[0].get("name", "?") if t else ""


def _primary(groups: list, src_org: str) -> int:
    """Faqat 6 oylik nakladnoyda qaysi guruh asl nakladnoyda qoladi: tashkiloti mos kelgani, bo'lmasa summasi kattasi."""
    for i, (t, _) in enumerate(groups):
        if (t[0]["meta"]["href"] if t else src_org) == src_org:
            return i
    sums = [sum(p.get("quantity", 0) * p.get("price", 0) for p in rows) for _, rows in groups]
    return sums.index(max(sums))


async def build_plan(agent: dict, start: date, end: date, ctx: Ctx | None = None) -> list[dict]:
    """Har bir nakladnoy uchun: {id, name, moment, kind, long, paid, restate, changes, new_orgs}. kind: split | only_long | paid
    restate=True — faqat 6 oylik tovarli nakladnoyda nimadir o'zgaradi (holat, tashkilot yoki tashkilot bo'yicha ajratish)."""
    if autoship.is_long_shelf_exempt(agent):
        raise ResplitError(f"«{agent.get('name', '?')}» istisno ro'yxatida — bu tochkada Птичье молоко / Пробиотик ajratilmaydi.")
    ctx = ctx or await make_ctx()
    long_href = ctx.state_meta.get("href", "")
    plan = []
    for d in await list_demands(agent, start, end):
        rows = await positions_of(d["id"])
        rest, long_ = split_rows(rows)
        if not long_:
            continue
        kind = "paid" if _paid(d) > 0 else ("only_long" if not rest else "split")
        groups = ctx.groups(long_)
        changes, new_orgs = [], []
        if kind == "split":
            new_orgs = [_org_name(t) for t, _ in groups]
        elif kind == "only_long":
            pi = _primary(groups, _org_href(d))
            t = groups[pi][0]
            if _state_href(d) != long_href:
                changes.append(f"holat → «{config.LONG_SHELF_STATE}»")
            if t and t[0]["meta"]["href"] != _org_href(d):
                changes.append(f"tashkilot → {t[0].get('name', '?')}" + ("" if t[1] else " (⚠️ hisob raqami topilmadi — o'zgarmaydi)"))
            new_orgs = [_org_name(t) for i, (t, _) in enumerate(groups) if i != pi]
            if new_orgs:
                changes.append("ajratiladi → " + ", ".join(n or "o'sha tashkilot" for n in new_orgs))
        plan.append({"id": d["id"], "name": d.get("name", "?"), "moment": d.get("moment"), "kind": kind, "paid": _paid(d),
                     "restate": bool(changes), "changes": changes, "new_orgs": new_orgs,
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
    n_new = sum(len(p.get("new_orgs") or [1]) for p in todo) + sum(len(p.get("new_orgs") or []) for p in restate)
    st = _h(config.LONG_SHELF_STATE)
    lines = [f"📦 <b>{_h(agent_name)}</b> · {start:%d.%m.%Y} — {end:%d.%m.%Y}"]
    if not plan:
        return lines[0] + "\n\nBu davrda Птичье молоко / Пробиотик bor nakladnoy topilmadi."
    head = f"Птичье молоко / Пробиотик bor nakladnoy: {len(plan)} ta; ajratiladi: <b>{len(todo)}</b> ta"
    if restate:
        head += f"; o'zgartiriladi: <b>{len(restate)}</b> ta"
    head += f"; yangi nakladnoy: {n_new} ta («{st}»)"
    lines.append(head + "\n")
    mark = {"split": "✂️", "only_long": "➖", "paid": "💳"}
    for p in plan[:40]:
        items = ", ".join(f"{_h(n)} ×{_qty(q)}" for n, q in p["long"][:4]) + (f" …+{len(p['long']) - 4}" if len(p["long"]) > 4 else "")
        if p["kind"] == "only_long":
            note = (" — " + "; ".join(_h(c) for c in p["changes"])) if p.get("restate") else " — faqat Птичье молоко / Пробиотик, hammasi joyida"
        elif p["kind"] == "split":
            orgs = [o for o in p.get("new_orgs") or [] if o]
            note = (" → yangi: " + ", ".join(_h(o) for o in orgs)) if orgs else ""
        else:
            note = f" — to'langan ({_money(p['paid'] / 100)}), o'tkazib yuboriladi"
        m = "🔄" if p.get("restate") else mark[p["kind"]]
        lines.append(f"{m} № {_h(p['name'])} · {_tash(p['moment'])}{note}\n    {items} · {_money(p.get('sum', 0))} so'm")
    if len(plan) > 40:
        lines.append(f"… yana {len(plan) - 40} ta")
    lines.append("\nAjratilganda: asl nakladnoyda Птичье молоко / Пробиотик qolmaydi (raqam, holat, sana, tashkilot o'zgarmaydi); yangi nakladnoy — xuddi shu sana-vaqt, "
                 "shu zakazga bog'langan, tovariga qarab tashkiloti: yogurt — Hasanov Goods, птичье молоко — Unigel Biznes (ikkalasi bo'lsa — ikkita nakladnoy)."
                 + (" 🔄 nakladnoyda faqat ko'rsatilgan narsa o'zgaradi (sana, tovar, narx o'zgarmaydi)." if restate else ""))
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


def new_demand_body(src: dict, long_rows: list[dict], state_meta: dict, target=None, keep_contract: bool = True,
                    pay_attr: dict | None = None) -> dict:
    """target = (tashkilot, hisob) — berilsa yangi nakladnoy shu tashkilot nomidan; aks holda asl nakladnoy tashkiloti."""
    body: dict = {
        "organization": {"meta": target[0]["meta"] if target else src["organization"]["meta"]},
        "agent": {"meta": src["agent"]["meta"]},
        "store": {"meta": src["store"]["meta"]},
        "moment": (src.get("moment") or "")[:19] or None,
        "state": {"meta": state_meta},
        "applicable": bool(src.get("applicable", True)),
        "positions": [clean_position(p) for p in long_rows],
    }
    if target and target[0]["meta"]["href"] != _org_href(src):
        if target[1]:
            body["organizationAccount"] = target[1]
    elif (src.get("organizationAccount") or {}).get("meta"):
        body["organizationAccount"] = {"meta": src["organizationAccount"]["meta"]}
    keys = ("customerOrder", "contract", "project", "salesChannel") if keep_contract else ("customerOrder", "project", "salesChannel")
    for k in keys:
        if (src.get(k) or {}).get("meta"):
            body[k] = {"meta": src[k]["meta"]}
    for k in ("vatEnabled", "vatIncluded", "shipmentAddress"):
        if k in src:
            body[k] = src[k]
    attrs = _clean_attrs(src.get("attributes"))
    if pay_attr and not any(a["meta"].get("href") == pay_attr["meta"]["href"] for a in attrs):
        attrs.append(pay_attr)                               # majburiy «Тип оплаты» asl nakladnoyda bo'sh edi
    if attrs:
        body["attributes"] = attrs
    return {k: v for k, v in body.items() if v is not None}


def _items(rows: list[dict]) -> str:
    return ", ".join(f"{(p['assortment'].get('name') or '?')} ×{_qty(p.get('quantity', 0))}" for p in rows)


async def _create_groups(src: dict, groups: list, ctx: Ctx) -> tuple[list[dict], str | None]:
    """Har bir guruh uchun yangi nakladnoy. Xato bo'lsa — shu chaqiruvda yaratilganlarni o'chiradi. (yaratilganlar, xato matni)"""
    created = []
    for t, rows in groups:
        org_href = t[0]["meta"]["href"] if t else _org_href(src)
        keep = org_href == _org_href(src) or await ctx.contract_fits(src, org_href)
        try:
            created.append(await api._request("POST", "/entity/demand",
                                              json_body=new_demand_body(src, rows, ctx.state_meta, t, keep_contract=keep,
                                                                        pay_attr=ctx.pay_attr)))
        except api.MoySkladError as e:
            for c in created:
                try:
                    await api._request("DELETE", f"/entity/demand/{c['id']}")
                except api.MoySkladError:
                    logger.exception("Yangi nakladnoy %s ni qaytarib o'chirib bo'lmadi", c.get("name"))
                    return created, f"{e}; avval yaratilgan № {c.get('name', '?')} ham o'chmay qoldi"
            return [], str(e)
    return created, None


async def _restore(demand_id: str, name: str, all_clean: list[dict], moved: list[dict], err: str) -> dict:
    try:
        await api._request("PUT", f"/entity/demand/{demand_id}", json_body={"positions": all_clean})
    except api.MoySkladError:
        logger.exception("Nakladnoy %s tovarlarini tiklab bo'lmadi", name)
        return {"status": "error", "name": name,
                "text": f"yangi nakladnoy yaratilmadi ({err}) va asl nakladnoy tovarlarini ham tiklab bo'lmadi! Ko'chirilayotgan tovar: {_items(moved)}"}
    return {"status": "error", "name": name, "text": f"yangi nakladnoy yaratilmadi ({err}); asl nakladnoy avvalgi holatiga qaytarildi"}


async def split_one(demand_id: str, ctx: Ctx) -> dict:
    """Bitta nakladnoyni ajratadi (6 oylik tovar tashkilot bo'yicha 1-2 ta yangi nakladnoyga). {'status', 'name', 'text'}"""
    src = await api._request("GET", f"/entity/demand/{demand_id}")
    name = src.get("name", "?")
    if _paid(src) > 0:
        return {"status": "skipped", "name": name, "text": "to'langan nakladnoy — tegilmadi"}
    rows = await positions_of(demand_id)
    rest, long_ = split_rows(rows)
    if not long_:
        return {"status": "skipped", "name": name, "text": "Птичье молоко / Пробиотик yo'q (allaqachon ajratilgan)"}
    if not rest:
        return {"status": "skipped", "name": name, "text": "faqat Птичье молоко / Пробиотик — ajratish shart emas"}
    all_clean = [clean_position(p) for p in rows]
    try:
        await api._request("PUT", f"/entity/demand/{demand_id}", json_body={"positions": [clean_position(p) for p in rest]})
    except api.MoySkladError as e:
        return {"status": "error", "name": name, "text": f"asl nakladnoyni o'zgartirib bo'lmadi, hech narsa o'zgarmadi ({e})"}
    created, err = await _create_groups(src, ctx.groups(long_), ctx)
    if err:
        return await _restore(demand_id, name, all_clean, long_, err)
    news = [c.get("name", "?") for c in created]
    return {"status": "done", "name": name, "new": news[0] if news else "?", "text": "→ yangi " + ", ".join(f"№ {n}" for n in news)}


async def restate_one(demand_id: str, ctx: Ctx) -> dict:
    """Faqat 6 oylik tovarli nakladnoy: holat → LONG_SHELF_STATE, tashkilot → tovariga mos; ikki tashkilot tovari bo'lsa — ajratadi.
    Sana, tovar narxi va miqdori o'zgarmaydi."""
    src = await api._request("GET", f"/entity/demand/{demand_id}")
    name = src.get("name", "?")
    if _paid(src) > 0:
        return {"status": "skipped", "name": name, "text": "to'langan nakladnoy — tegilmadi"}
    rows = await positions_of(demand_id)
    rest, long_ = split_rows(rows)
    if not long_ or rest:
        return {"status": "skipped", "name": name, "text": "endi faqat Птичье молоко / Пробиотик emas — tegilmadi"}
    groups = ctx.groups(long_)
    pi = _primary(groups, _org_href(src))
    t, keep_rows = groups[pi]
    others = [g for i, g in enumerate(groups) if i != pi]
    done: list[str] = []
    if others:
        all_clean = [clean_position(p) for p in rows]
        try:
            await api._request("PUT", f"/entity/demand/{demand_id}", json_body={"positions": [clean_position(p) for p in keep_rows]})
        except api.MoySkladError as e:
            return {"status": "error", "name": name, "text": f"nakladnoyni o'zgartirib bo'lmadi, hech narsa o'zgarmadi ({e})"}
        created, err = await _create_groups(src, others, ctx)
        if err:
            return await _restore(demand_id, name, all_clean, [p for _, rs_ in others for p in rs_], err)
        done.append("ajratildi → yangi " + ", ".join(f"№ {c.get('name', '?')}" for c in created))
    body: dict = {}
    if _state_href(src) != ctx.state_meta.get("href"):
        body["state"] = {"meta": ctx.state_meta}
    want_org = t[0]["meta"]["href"] if t else _org_href(src)
    no_acc = ""
    if want_org != _org_href(src) and not t[1]:
        no_acc = f"tashkilot o'zgarmadi: {t[0].get('name', '?')} da hisob raqami topilmadi (MoySklad'da qo'shing)"
        want_org = _org_href(src)
    if want_org != _org_href(src):
        body["organization"] = {"meta": t[0]["meta"]}
        body["organizationAccount"] = t[1]                       # yangi tashkilot hisobi
        if not await ctx.contract_fits(src, want_org):
            body["contract"] = None                              # eski tashkilot shartnomasi yangisiga to'g'ri kelmaydi
    if body and ctx.missing_pay(src):
        body["attributes"] = [ctx.pay_attr]                      # majburiy «Тип оплаты» bo'sh — MoySklad saqlamaydi
    if no_acc and not body and not done:
        return {"status": "error", "name": name, "text": no_acc}
    if not body and not done:
        return {"status": "skipped", "name": name, "text": "hammasi joyida (holat va tashkilot to'g'ri)"}
    if body:
        try:
            await api._request("PUT", f"/entity/demand/{demand_id}", json_body=body)
        except api.MoySkladError as e:
            return {"status": "error", "name": name, "text": "; ".join(done + [f"holat/tashkilotni o'zgartirib bo'lmadi ({e})"])}
        back = await api._request("GET", f"/entity/demand/{demand_id}")
        if _state_href(back) != ctx.state_meta.get("href") or _org_href(back) != want_org:
            return {"status": "error", "name": name, "text": "; ".join(done + ["MoySklad qaytarib o'qilganda o'zgarish ko'rinmadi"])}
        if "state" in body:
            done.append(f"holati → «{config.LONG_SHELF_STATE}»")
        if "organization" in body:
            done.append(f"tashkilot → {t[0].get('name', '?')}" + (" (shartnoma olib tashlandi)" if "contract" in body else ""))
        if "attributes" in body:
            done.append(f"«{config.PAYMENT_ATTR_NAME}» bo'sh edi → «{config.PAYMENT_ATTR_VALUE}»")
    if no_acc:
        return {"status": "error", "name": name, "text": "; ".join(done + [no_acc])}
    return {"status": "done", "name": name, "text": "; ".join(done)}


async def apply(demand_ids: list[str], restate_ids: list[str] | tuple = ()) -> list[dict]:
    ctx = await make_ctx()
    results = []
    jobs = [(did, split_one) for did in demand_ids] + [(did, restate_one) for did in restate_ids]
    for did, fn in jobs:                                     # ketma-ket: MoySklad so'rov limiti va xavfsizlik
        try:
            results.append(await fn(did, ctx))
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
