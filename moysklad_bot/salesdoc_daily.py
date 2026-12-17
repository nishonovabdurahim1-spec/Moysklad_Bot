"""salesdoc_daily.py — Sales Doctor'da chiqib ketgan tovarlarni kun oxirida MoySklad otgruzkasiga yozish. aiogram'siz.

Muammo: agentlar SalesDoc'da sotadi, tovar ombordan chiqadi, lekin MoySklad buni bilmaydi va qoldiq ko'p ko'rinadi.
Yechim: har kuni SALESDOC_DAILY_AT da jo'natilgan (SALESDOC_DAILY_STATUSES) buyurtmalar o'qiladi, tovarlari jamlanadi va
«Sales» kontragentiga (SALESDOC_DAILY_AGENT) bitta otgruzka yoziladi (tashkilot qoidasi bo'lsa — tashkilotga bittadan).

Ikki marta hisoblamaslik: har buyurtma bazada (salesdoc_done) belgilanadi; belgilangani qayta olinmaydi. Otgruzka
externalCode'i buyurtmalar ro'yxatidan hosil bo'ladi — javob yo'qolsa ham MoySklad'da bor-yo'qligi tekshiriladi.
Moslanmagan tovar: shu buyurtma butunlay keyinga qoldiriladi (hech narsa yo'qolmaydi) va ro'yxatda ko'rsatiladi.
Bekor qilingan (5) buyurtmalar olinmaydi; qaytarilgan miqdor (returned) ayiriladi.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import config
import database
import moysklad_api as api
import salesdoc_api as sd
from draft_store import get_catalog
from salesdoc_sync import norm

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))
EPS = 1e-6
META_FROM = "salesdoc_daily_from"


class DailyError(Exception):
    pass


@dataclass
class Group:
    org: dict
    store: dict
    lines: dict = field(default_factory=dict)       # product_id -> {name, qty, amount}
    orders: list = field(default_factory=list)      # SalesDoc SD_id

    @property
    def total(self) -> float:
        return sum(v["amount"] for v in self.lines.values())


@dataclass
class DayPlan:
    day: str
    date_from: str
    groups: list[Group] = field(default_factory=list)
    held: list[str] = field(default_factory=list)    # «buyurtma: sabab» — bu safar yozilmaydi
    seen: int = 0                                    # SalesDoc'dan kelgan (holati mos) buyurtmalar
    already: int = 0                                 # oldin yozilganlar
    agent: dict | None = None
    problem: str = ""                                # bo'sh bo'lmasa — yozib bo'lmaydi

    @property
    def order_count(self) -> int:
        return sum(len(g.orders) for g in self.groups)


# --- sana -------------------------------------------------------------------------------------------------------
def today() -> date:
    return datetime.now(TASHKENT).date()


def start_date(day: date) -> date:
    """Shu sanadan oldingi buyurtmalar olinmaydi: SALESDOC_DAILY_FROM → bazadagi birinchi kun → bugun."""
    for v in (config.SALESDOC_DAILY_FROM, database.vil_meta_get(META_FROM)):
        try:
            if v:
                return date.fromisoformat(v.strip())
        except ValueError:
            logger.warning("SalesDoc: noto'g'ri sana %r", v)
    return day


def window(day: date) -> tuple[str, str]:
    lo = max(start_date(day), day - timedelta(days=max(config.SALESDOC_DAILY_DAYS, 1) - 1))
    return lo.isoformat(), day.isoformat()


# --- moslash ----------------------------------------------------------------------------------------------------
def product_index(products: list[dict]) -> tuple[dict, dict]:
    """MoySklad mahsulotlari -> ({kod: product}, {norm(nom): product yoki None — bir xil nomli bir nechta bo'lsa})."""
    by_code, by_name = {}, {}
    for p in products:
        for k in ("code", "article", "externalCode"):
            v = str(p.get(k) or "").strip().lower()
            if v:
                by_code.setdefault(v, p)
        n = norm(p.get("name"))
        if n:
            by_name[n] = None if n in by_name and by_name[n] is not p else p
    return by_code, by_name


def match_product(sd_prod: dict, by_code: dict, by_name: dict) -> dict | None:
    code = str(sd_prod.get("code_1C") or "").strip().lower()
    if code and code in by_code:
        return by_code[code]
    return by_name.get(norm(sd_prod.get("name")))


def parse_org_rules(text: str) -> list[tuple[str, str]]:
    out = []
    for part in (text or "").split(";"):
        if "=" in part:
            left, right = (norm(x) for x in part.split("=", 1))
            if left and right:
                out.append((left, right))
    return out


def _find_one(items: list[dict], keyword: str) -> dict | None:
    k = norm(keyword)
    if not k:
        return None
    exact = [i for i in items if norm(i["name"]) == k]
    hit = exact or [i for i in items if k in norm(i["name"])]
    return hit[0] if len(hit) == 1 else None


def pick_org(product_name: str, orgs: list[dict], rules: list[tuple[str, str]], default: dict | None) -> dict | None:
    n = norm(product_name)
    for word, org_kw in rules:
        if word in n:
            return _find_one(orgs, org_kw)
    return default


def default_org(orgs: list[dict]) -> dict | None:
    if config.SALESDOC_DAILY_ORG:
        return _find_one(orgs, config.SALESDOC_DAILY_ORG)
    by_id = {o["id"]: o for o in orgs}
    if config.DEFAULT_ORGANIZATION_ID in by_id:
        return by_id[config.DEFAULT_ORGANIZATION_ID]
    return orgs[0] if len(orgs) == 1 else None


def default_store(stores: list[dict]) -> dict | None:
    if config.SALESDOC_DAILY_STORE:
        return _find_one(stores, config.SALESDOC_DAILY_STORE)
    by_id = {s["id"]: s for s in stores}
    if config.DEFAULT_STORE_ID in by_id:
        return by_id[config.DEFAULT_STORE_ID]
    return stores[0] if len(stores) == 1 else None


def _num(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def order_lines(order: dict) -> list[dict]:
    """Buyurtmadan chiqib ketgan qatorlar: [{prod, qty, amount}] (qaytarilgani ayirilgan, bonus narxsiz)."""
    out = []
    for kind in ("orderProducts", "bonus"):
        for ln in order.get(kind) or []:
            q0 = _num(ln.get("quantity"))
            qty = q0 - _num(ln.get("returned"))
            if qty <= EPS:
                continue
            amount = 0.0
            if kind == "orderProducts" and q0 > EPS:
                amount = _num(ln.get("summa")) / q0 * qty
            out.append({"prod": ln.get("product") or {}, "qty": qty, "amount": amount})
    return out


def order_label(o: dict) -> str:
    cl = (o.get("client") or {}).get("clientName") or ""
    return f"№{o.get('SD_id')}" + (f" ({cl})" if cl else "")


def build(day: str, date_from: str, orders: list[dict], done: set[str], products: list[dict],
          orgs: list[dict], store: dict | None) -> DayPlan:
    """Sof hisob (tarmoqsiz): buyurtmalar -> guruhlar (tashkilot+ombor) bo'yicha jamlangan qatorlar."""
    plan = DayPlan(day=day, date_from=date_from)
    by_code, by_name = product_index(products)
    rules = parse_org_rules(config.SALESDOC_DAILY_ORGS)
    org0 = default_org(orgs)
    groups: dict[tuple[str, str], Group] = {}
    for o in sorted(orders, key=lambda x: str(x.get("dateDocument") or x.get("dateCreate") or "")):
        sid = str(o.get("SD_id") or "")
        if not sid or int(_num(o.get("status"))) not in config.SALESDOC_DAILY_STATUSES:
            continue
        plan.seen += 1
        if sid in done:
            plan.already += 1
            continue
        if store is None:
            plan.held.append(f"{order_label(o)}: MoySklad ombori aniqlanmadi (SALESDOC_DAILY_STORE)")
            continue
        lines, why = [], ""
        for ln in order_lines(o):
            p = match_product(ln["prod"], by_code, by_name)
            if p is None:
                why = f"«{ln['prod'].get('name') or ln['prod'].get('code_1C') or '?'}» MoySklad'da topilmadi"
                break
            org = pick_org(p["name"], orgs, rules, org0)
            if org is None:
                why = f"«{p['name']}» uchun tashkilot aniqlanmadi (SALESDOC_DAILY_ORG / SALESDOC_DAILY_ORGS)"
                break
            lines.append((org, p, ln))
        if why:
            plan.held.append(f"{order_label(o)}: {why}")
            continue
        if not lines:
            continue
        for org, p, ln in lines:
            g = groups.setdefault((org["id"], store["id"]), Group(org=org, store=store))
            row = g.lines.setdefault(p["id"], {"name": p["name"], "qty": 0.0, "amount": 0.0})
            row["qty"] += ln["qty"]
            row["amount"] += ln["amount"]
            if sid not in g.orders:
                g.orders.append(sid)
    plan.groups = list(groups.values())
    return plan


# --- MoySklad / SalesDoc o'qish ---------------------------------------------------------------------------------
async def load_products() -> list[dict]:
    out = []
    async for page in api.iter_rows("/entity/product"):
        for r in page:
            out.append({"id": api.entity_id(r), "name": r.get("name", ""), "code": r.get("code"),
                        "article": r.get("article"), "externalCode": r.get("externalCode")})
    return out


async def find_agent() -> dict | None:
    name = config.SALESDOC_DAILY_AGENT
    if not name:
        return None
    rows = await api.search_counterparty(name, limit=20)
    exact = [r for r in rows if norm(r.get("name")) == norm(name)]
    return exact[0] if len(exact) == 1 else None


async def make_plan(day: date | None = None) -> DayPlan:
    day = day or today()
    d_from, d_to = window(day)
    orders = await sd.get_orders(d_from, d_to, config.SALESDOC_DAILY_STATUSES)
    ids = [str(o.get("SD_id")) for o in orders if o.get("SD_id")]
    done = database.salesdoc_done_ids(ids)
    orgs = await get_catalog("org")
    stores = await get_catalog("store")
    plan = build(day.isoformat(), d_from, orders, done, await load_products(), orgs, default_store(stores))
    plan.agent = await find_agent()
    if not config.SALESDOC_DAILY_AGENT:
        plan.problem = "Kontragent nomi berilmagan (SALESDOC_DAILY_AGENT)"
    elif plan.agent is None:
        plan.problem = f"MoySklad'da «{config.SALESDOC_DAILY_AGENT}» kontragenti topilmadi (aynan shu nom bilan bitta bo'lishi kerak)"
    return plan


# --- yozish -----------------------------------------------------------------------------------------------------
def external_code(day: str, g: Group) -> str:
    h = hashlib.sha1((g.org["id"] + g.store["id"] + ",".join(sorted(g.orders))).encode()).hexdigest()[:12]
    return f"salesdoc-{day}-{h}"


async def _existing(code: str) -> dict | None:
    data = await api._request("GET", "/entity/demand", params={"filter": f"externalCode={code}", "limit": 1})
    rows = data.get("rows") or []
    return rows[0] if rows else None


async def _extras() -> tuple[list | None, dict | None]:
    import autoship
    attr = await autoship.get_payment_attribute()
    state = await autoship.get_demand_state_meta(config.SALESDOC_DAILY_STATE) if config.SALESDOC_DAILY_STATE else None
    return ([attr] if attr else None), state


async def write_group(plan: DayPlan, g: Group, attrs, state) -> str:
    claimed = database.salesdoc_claim(g.orders, plan.day)
    if set(claimed) != set(g.orders):          # boshqa jarayon allaqachon olgan — bu safar tegmaymiz
        database.salesdoc_release(claimed)
        raise DailyError("buyurtmalarning bir qismi allaqachon yozilmoqda, keyinroq qayta urinib ko'ring")
    code = external_code(plan.day, g)
    items = [{"product_id": pid, "quantity": round(v["qty"], 3),
              "price": round(v["amount"] / v["qty"], 2) if v["qty"] > EPS else 0}
             for pid, v in g.lines.items()]
    desc = f"Sales Doctor {plan.day}: {len(g.orders)} ta buyurtma (№ " + ", ".join(g.orders)[:3000] + ")"
    try:
        doc = await _existing(code)
        if doc is None:
            doc = await api.create_document(
                "demand", g.org["id"], g.store["id"], items, agent_id=api.entity_id(plan.agent), description=desc,
                attributes=attrs, moment=api.tashkent_to_moysklad(f"{plan.day} 23:00"), state_meta=state,
                extra={"externalCode": code})
    except Exception:
        try:
            doc = await _existing(code)      # javob yo'qolgan, lekin hujjat yaratilgan bo'lishi mumkin
        except Exception:
            doc = None
        if doc is None:
            database.salesdoc_release(g.orders)
            raise
    name = doc.get("name") or "?"
    database.salesdoc_finish(g.orders, name)
    return name


async def apply(plan: DayPlan) -> list[str]:
    """Rejadagi har guruh uchun otgruzka yaratadi. Qaytaradi: yaratilgan hujjat nomlari."""
    if plan.problem:
        raise DailyError(plan.problem)
    if not plan.groups:
        return []
    if not config.SALESDOC_DAILY_FROM and not database.vil_meta_get(META_FROM):
        database.vil_meta_set(META_FROM, plan.date_from)      # bundan oldingilar hech qachon olinmaydi
    attrs, state = await _extras()
    names = []
    for g in plan.groups:
        names.append(await write_group(plan, g, attrs, state))
    return names


# --- matn -------------------------------------------------------------------------------------------------------
def _n(x: float) -> str:
    x = round(x, 3)
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def money(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def format_plan(plan: DayPlan, top: int = 15) -> str:
    lines = [f"🧾 <b>Sales Doctor → MoySklad otgruzka ({plan.day})</b>",
             f"Buyurtmalar: {plan.date_from} — {plan.day}, holati: {', '.join(map(str, config.SALESDOC_DAILY_STATUSES))}.",
             f"Topildi: {plan.seen} ta · oldin yozilgan: {plan.already} ta · endi yoziladi: <b>{plan.order_count}</b> ta", ""]
    agent = plan.agent["name"] if plan.agent else (config.SALESDOC_DAILY_AGENT or "—")
    for g in plan.groups:
        lines.append(f"🏢 {html.escape(g.org['name'])} · 🏬 {html.escape(g.store['name'])} → 👤 {html.escape(agent)}")
        lines.append(f"{len(g.orders)} ta buyurtma, {len(g.lines)} xil tovar, jami {money(g.total)} so'm")
        rows = sorted(g.lines.values(), key=lambda v: -v["qty"])
        for v in rows[:top]:
            lines.append(f"• {html.escape(v['name'])} — <b>{_n(v['qty'])}</b>")
        if len(rows) > top:
            lines.append(f"… va yana {len(rows) - top} xil")
        lines.append("")
    if not plan.groups:
        lines.append("Yoziladigan yangi buyurtma yo'q.")
        lines.append("")
    if plan.held:
        lines.append(f"⏸ <b>Keyinga qoldi</b> ({len(plan.held)} ta) — tuzatilgach keyingi safar yoziladi:")
        for h in plan.held[:10]:
            lines.append("• " + html.escape(h))
        if len(plan.held) > 10:
            lines.append(f"… va yana {len(plan.held) - 10} ta")
        lines.append("")
    if plan.problem:
        lines.append("⛔ <b>Yozib bo'lmaydi:</b> " + html.escape(plan.problem))
    return "\n".join(lines).strip()


# --- kunlik ish -------------------------------------------------------------------------------------------------
def next_run(now: datetime | None = None) -> datetime | None:
    m = re.match(r"^(\d{1,2}):(\d{2})$", config.SALESDOC_DAILY_AT or "")
    if not m:
        return None
    now = now or datetime.now(TASHKENT)
    try:
        t = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    except ValueError:
        return None
    return t if t > now else t + timedelta(days=1)


async def _tell(bot, text: str) -> None:
    for admin in config.ADMIN_IDS:
        try:
            await bot.send_message(admin, text)
        except Exception:
            logger.exception("Adminga (%s) SalesDoc kunlik xabarini yuborib bo'lmadi", admin)


async def run_once(bot) -> None:
    plan = await make_plan()
    text = format_plan(plan)
    if config.SALESDOC_DAILY_MODE != "on":
        await _tell(bot, text + "\n\nℹ️ Ko'rish rejimi (SALESDOC_DAILY_MODE=preview): hech narsa yozilmadi.")
        return
    if plan.problem or not plan.groups:
        await _tell(bot, text)
        return
    try:
        names = await apply(plan)
    except Exception as e:
        logger.exception("SalesDoc kunlik otgruzka xatosi")
        await _tell(bot, text + f"\n\n⚠️ Yozilmadi: {html.escape(str(e))[:300]}")
        return
    await _tell(bot, text + "\n\n✅ Yaratildi: " + html.escape(", ".join(names)))


async def loop(bot) -> None:
    if config.SALESDOC_DAILY_MODE not in ("preview", "on") or not sd.configured() or next_run() is None:
        logger.info("SalesDoc kunlik otgruzka o'chiq (SALESDOC_DAILY_MODE=%s).", config.SALESDOC_DAILY_MODE)
        return
    while True:
        await asyncio.sleep(max((next_run() - datetime.now(TASHKENT)).total_seconds(), 1))
        try:
            await run_once(bot)
        except Exception as e:
            logger.exception("SalesDoc kunlik otgruzka xatosi")
            await _tell(bot, f"⚠️ SalesDoc kunlik otgruzka: {html.escape(str(e))[:300]}")
        await asyncio.sleep(120)
