"""salesdoc_sync.py — MoySklad qoldig'ini Sales Doctor (SalesDoc) omborlariga yozish. aiogram'siz (testlanadi).

Maqsad: agentlar SalesDoc'da faqat MoySklad'da haqiqatan bor tovarga buyurtma olsin.
MoySklad — asosiy manba. SalesDoc'ga yoziladigan son: «mavjud» = qoldiq − rezerv (SALESDOC_QTY=stock bo'lsa faqat qoldiq),
minus bo'lsa 0.

Oqim:
  1. build_plan()  — SalesDoc omborlari va qoldig'i (getStock) + MoySklad qoldig'i o'qiladi; omborlar va mahsulotlar
                     moslanadi (kod → nom); farqi bor qatorlar «o'zgarish» ro'yxatiga tushadi.
  2. format_plan() — admin uchun qisqa hisobot (/salesdoc).
  3. apply_plan()  — faqat o'zgargan qatorlar setStock bilan yoziladi (dont_zero_others=true: boshqa tovarlar tegilmaydi).

Rejim (SALESDOC_MODE): off = faqat /salesdoc ko'rsatadi; manual = /salesdoc da «Yuborish» tugmasi; auto = har
SALESDOC_EVERY daqiqada o'zi yuboradi. Xavfsizlik: MoySklad'dan bo'sh javob kelsa yoki moslangan tovarlarning katta qismi
birdan 0 ga tushadigan bo'lsa — hech narsa yozilmaydi va adminlarga xabar boriladi.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from dataclasses import dataclass, field

import config
import moysklad_api as api
import salesdoc_api as sd
from draft_store import get_catalog
from services import _store_rows

logger = logging.getLogger(__name__)
EPS = 1e-6


def norm(s: str | None) -> str:
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"[^0-9a-zа-яўқғҳ]+", " ", s)
    return " ".join(s.split())


@dataclass
class WhPlan:
    sd_id: str
    sd_name: str
    ms_names: list[str]
    changes: list[dict] = field(default_factory=list)      # {SD_id, name, old, new}
    matched: int = 0
    unmatched: list[str] = field(default_factory=list)     # SalesDoc tovarlari, MoySklad'da topilmadi
    zeroing: int = 0                                       # >0 dan 0 ga tushadiganlar


@dataclass
class Plan:
    whs: list[WhPlan] = field(default_factory=list)
    skipped_wh: list[str] = field(default_factory=list)    # MoySklad ombori topilmagan SalesDoc omborlari
    blocked: str = ""                                      # bo'sh bo'lmasa — yozish taqiqlangan (sabab)
    made_at: float = field(default_factory=time.time)

    @property
    def change_count(self) -> int:
        return sum(len(w.changes) for w in self.whs)


def parse_store_map(text: str) -> list[tuple[str, list[str]]]:
    """«SalesDoc ombori=MoySklad ombori, yana biri; ...» -> [(sd, [ms, ...])]. Nomning bir qismi yetarli."""
    out = []
    for part in (text or "").split(";"):
        if "=" not in part:
            continue
        left, right = part.split("=", 1)
        ms = [norm(x) for x in right.split(",") if norm(x)]
        if norm(left) and ms:
            out.append((norm(left), ms))
    return out


def map_stores(sd_whs: list[dict], ms_stores: list[dict], text: str = "") -> tuple[list[tuple[dict, list[dict]]], list[str]]:
    """SalesDoc ombori -> MoySklad omborlari. Tartib: SALESDOC_STORES qoidasi → nomi bir xil → SalesDoc'da bitta
    ombor bo'lsa, MoySklad'ning hamma omborlari yig'indisi. Qolganlari — o'tkazib yuboriladi (ro'yxatda)."""
    rules = parse_store_map(text)
    active = [w for w in sd_whs if str(w.get("active", "Y")).upper() != "N"]
    pairs, skipped = [], []
    for w in active:
        wn = norm(w.get("name"))
        ms: list[dict] = []
        for left, rights in rules:
            if left == wn or left in wn:
                ms = [s for s in ms_stores if any(r == norm(s["name"]) or r in norm(s["name"]) for r in rights)]
                break
        if not ms and not rules:
            ms = [s for s in ms_stores if norm(s["name"]) == wn]
            if not ms and len(active) == 1:
                ms = list(ms_stores)
        if ms:
            pairs.append((w, ms))
        else:
            skipped.append(str(w.get("name") or w.get("SD_id")))
    return pairs, skipped


def _ms_index(rows_by_store: list[list[dict]], use: str) -> tuple[dict, dict]:
    """MoySklad qatorlarini birlashtiradi: {kod: qty}, {norm(nom): qty}. qty = qoldiq − rezerv (yoki qoldiq)."""
    by_id: dict[str, dict] = {}
    for rows in rows_by_store:
        for r in rows:
            try:
                pid = api.entity_id(r)
            except (KeyError, TypeError):
                continue
            m = by_id.setdefault(pid, {"name": r.get("name", ""), "codes": set(), "stock": 0.0, "reserve": 0.0})
            for k in ("code", "article", "externalCode"):
                if r.get(k):
                    m["codes"].add(str(r[k]).strip().lower())
            m["stock"] += float(r.get("stock") or 0)
            m["reserve"] += float(r.get("reserve") or 0)
    by_code, by_name = {}, {}
    for m in by_id.values():
        q = m["stock"] - (0.0 if use == "stock" else m["reserve"])
        q = round(max(0.0, q), 3)
        for c in m["codes"]:
            by_code.setdefault(c, q)
        n = norm(m["name"])
        if n:
            by_name[n] = by_name.get(n, 0.0) + q if n in by_name else q
    return by_code, by_name


def plan_warehouse(w: dict, ms_names: list[str], rows_by_store: list[list[dict]], use: str = "available") -> WhPlan:
    by_code, by_name = _ms_index(rows_by_store, use)
    p = WhPlan(sd_id=str(w.get("SD_id") or ""), sd_name=str(w.get("name") or ""), ms_names=ms_names)
    for prod in w.get("products") or []:
        if str(prod.get("active", "Y")).upper() == "N" or not prod.get("SD_id"):
            continue
        code = str(prod.get("code_1C") or "").strip().lower()
        new = by_code.get(code) if code else None
        if new is None:
            new = by_name.get(norm(prod.get("name")))
        if new is None:
            p.unmatched.append(str(prod.get("name") or prod.get("SD_id")))
            continue
        p.matched += 1
        old = float(prod.get("quantity") or 0)
        if abs(old - new) > EPS:
            p.changes.append({"SD_id": prod["SD_id"], "name": prod.get("name", ""), "old": old, "new": new})
            if old > 0 and new <= 0:
                p.zeroing += 1
    p.changes.sort(key=lambda c: -abs(c["new"] - c["old"]))
    return p


def check_safety(plan: Plan, max_zero_share: float) -> str:
    for w in plan.whs:
        if w.matched == 0:
            continue
        if w.matched >= 10 and w.zeroing / w.matched > max_zero_share:
            return (f"«{w.sd_name}»: {w.zeroing} ta tovar birdan 0 ga tushadi ({w.matched} tadan) — "
                    f"MoySklad'dan noto'g'ri o'qilgan bo'lishi mumkin")
    return ""


async def build_plan() -> Plan:
    plan = Plan()
    sd_whs = await sd.get_stock()
    ms_stores = await get_catalog("store")
    pairs, plan.skipped_wh = map_stores(sd_whs, ms_stores, config.SALESDOC_STORES)
    for w, ms in pairs:
        rows = [await _store_rows(s["id"]) for s in ms]
        if not any(rows):
            plan.blocked = f"MoySklad «{', '.join(s['name'] for s in ms)}» omboridan qoldiq bo'sh keldi"
        plan.whs.append(plan_warehouse(w, [s["name"] for s in ms], rows, config.SALESDOC_QTY))
    if not plan.blocked:
        plan.blocked = check_safety(plan, config.SALESDOC_MAX_ZERO)
    return plan


async def apply_plan(plan: Plan) -> int:
    if plan.blocked:
        raise sd.SalesDocError("yozilmadi: " + plan.blocked)
    sent = 0
    for w in plan.whs:
        if w.changes:
            sent += await sd.set_stock(w.sd_id, [{"SD_id": c["SD_id"], "quantity": c["new"]} for c in w.changes])
    return sent


def _n(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def format_plan(plan: Plan, top: int = 12) -> str:
    what = "qoldiq − rezerv" if config.SALESDOC_QTY != "stock" else "qoldiq"
    lines = ["🔄 <b>SalesDoc ← MoySklad qoldig'i</b>", f"Yoziladigan son: MoySklad {what}.", ""]
    if not plan.whs:
        lines.append("SalesDoc omborlari MoySklad omborlariga moslanmadi (SALESDOC_STORES ni to'ldiring).")
    for w in plan.whs:
        lines.append(f"🏬 <b>{html.escape(w.sd_name)}</b> ← {html.escape(', '.join(w.ms_names))}")
        lines.append(f"Moslandi: {w.matched} ta · farqi bor: <b>{len(w.changes)}</b> ta · topilmadi: {len(w.unmatched)} ta")
        for c in w.changes[:top]:
            lines.append(f"• {html.escape(c['name'])}: {_n(c['old'])} → <b>{_n(c['new'])}</b>")
        if len(w.changes) > top:
            lines.append(f"… va yana {len(w.changes) - top} ta")
        if w.unmatched:
            names = ", ".join(html.escape(x) for x in w.unmatched[:8])
            more = f" va yana {len(w.unmatched) - 8} ta" if len(w.unmatched) > 8 else ""
            lines.append(f"❔ MoySklad'da topilmadi: {names}{more}")
        lines.append("")
    if plan.skipped_wh:
        lines.append("⏭ Moslanmagan SalesDoc omborlari: " + html.escape(", ".join(plan.skipped_wh)))
    if plan.blocked:
        lines.append("⛔ <b>Yozilmaydi:</b> " + html.escape(plan.blocked))
    return "\n".join(lines).strip()


# --- Avtomatik rejim ---------------------------------------------------------------------------------------------
_last_error_at = 0.0


async def _alert(bot, text: str) -> None:
    global _last_error_at
    if time.time() - _last_error_at < 3600:       # soatiga bittadan ko'p bezovta qilmaymiz
        return
    _last_error_at = time.time()
    for admin in config.ADMIN_IDS:
        try:
            await bot.send_message(admin, text)
        except Exception:
            logger.exception("Adminga (%s) SalesDoc xabarini yuborib bo'lmadi", admin)


async def run_once(bot=None) -> tuple[Plan, int]:
    plan = await build_plan()
    if plan.blocked:
        if bot:
            await _alert(bot, "⛔ SalesDoc qoldiq sinxroni to'xtatildi: " + html.escape(plan.blocked))
        return plan, 0
    sent = await apply_plan(plan)
    if sent:
        logger.info("SalesDoc: %s ta qator yangilandi", sent)
    return plan, sent


async def loop(bot) -> None:
    if config.SALESDOC_MODE != "auto" or not sd.configured():
        logger.info("SalesDoc avto-sinxron o'chiq (SALESDOC_MODE=%s).", config.SALESDOC_MODE)
        return
    every = max(config.SALESDOC_EVERY, 2) * 60
    await asyncio.sleep(30)
    while True:
        try:
            await run_once(bot)
        except Exception as e:
            logger.exception("SalesDoc sinxron xatosi")
            await _alert(bot, f"⚠️ SalesDoc qoldiq sinxroni xatosi: {html.escape(str(e))[:300]}")
        await asyncio.sleep(every)
