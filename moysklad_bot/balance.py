"""
balance.py — Green life omboridagi MANFIY qoldiqni boshqa skladlardan Перемещение bilan to'ldirish.

G'oya: tochkalarga otgruzka Green life'dan chiqadi (qoldig'i yetmasa minusga tushadi). Bot har kuni
belgilangan vaqtda (BALANCE_AT, standart 08:30 Toshkent) Green life'dagi minus qoldiqni topadi va
yetmagan miqdorni Новый цех / Сергили omborlaridan ko'chiradi — HAR MANBA OMBOR UCHUN BITTA Перемещение.
Tovar harakati hujjat bilan yuradi, shuning uchun qoldiq o'zi to'g'ri bo'lib boradi.

Xavfsizlik: BALANCE_LIVE=0 (standart) bo'lsa bot hujjat YARATMAYDI — faqat nima qilishini hisobot qiladi.
Faqat minus qoldiq (stock < 0) hisobga olinadi; rezerv hisobga olinmaydi.
"""
import asyncio
import html
import logging
from datetime import datetime, timedelta, timezone

import autoship
import config
import moysklad_api as api

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))      # O'zbekistonda yozgi/qishki vaqt yo'q
_run_lock = asyncio.Lock()


class BalanceError(Exception):
    """Sozlash xatosi (ombor topilmadi va h.k.) — adminga ko'rsatiladi."""


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:.3f}".rstrip("0").rstrip(".")


def _store_ref(store_id: str) -> str:
    return f"{api.MOYSKLAD_BASE_URL}/entity/store/{store_id}"


async def find_stores() -> tuple[dict, list[dict]]:
    """(Green life ombori, manba omborlar ro'yxati — BALANCE_SOURCE_KEYWORDS tartibida)."""
    target = await autoship.get_store()
    data = await api._request("GET", "/entity/store", params={"limit": 100})
    rows = data.get("rows", [])
    sources = []
    for kw in config.BALANCE_SOURCE_KEYWORDS:
        found = [r for r in rows if autoship.norm(kw) in autoship.norm(r.get("name")) and r["id"] != target["id"]]
        if len(found) != 1:
            names = ", ".join(r.get("name", "?") for r in rows)
            raise BalanceError(f"Manba ombor «{kw}» aniq topilmadi (topildi: {len(found)}). Mavjud omborlar: {names}")
        sources.append(found[0])
    return target, sources


async def stock_rows(store_id: str, mode: str) -> list[dict]:
    """Bitta ombor qoldig'i (mode: negativeOnly | positiveOnly). Sahifalab o'qiladi."""
    out: list[dict] = []
    offset = 0
    while True:
        data = await api._request("GET", "/report/stock/all", params={
            "filter": f"store={_store_ref(store_id)}", "stockMode": mode, "limit": 1000, "offset": offset})
        rows = data.get("rows", [])
        out += rows
        if len(rows) < 1000:
            return out
        offset += 1000


def plan_transfers(deficits: list[dict], sources: list[tuple[dict, dict[str, float]]]) -> tuple[dict, list[dict]]:
    """Sof hisob-kitob. deficits: [{id, name, meta, qty>0}], sources: [(ombor, {product_id: qoldiq})].
    Har mahsulot uchun qoldig'i eng ko'p manbadan olinadi, yetmasa keyingisidan.
    Natija: ({manba_ombor_id: [{meta, name, qty}]}, [yetmaganlar: {name, short}])"""
    left = {s["id"]: dict(stk) for s, stk in sources}
    moves: dict[str, list[dict]] = {}
    short: list[dict] = []
    for d in deficits:
        need = d["qty"]
        for s, _ in sorted(sources, key=lambda t: -left[t[0]["id"]].get(d["id"], 0)):
            have = left[s["id"]].get(d["id"], 0)
            if need <= 0 or have <= 0:
                continue
            take = min(have, need)
            left[s["id"]][d["id"]] = have - take
            moves.setdefault(s["id"], []).append({"meta": d["meta"], "name": d["name"], "qty": take})
            need -= take
        if need > 1e-9:
            short.append({"name": d["name"], "short": need})
    return moves, short


async def create_move(org: dict, source: dict, target: dict, positions: list[dict], note: str) -> dict:
    body = {"organization": {"meta": org["meta"]}, "sourceStore": {"meta": source["meta"]},
            "targetStore": {"meta": target["meta"]}, "applicable": True, "description": note,
            "positions": [{"assortment": {"meta": p["meta"]}, "quantity": p["qty"]} for p in positions]}
    return await api._request("POST", "/entity/move", json_body=body)


async def run(live: bool | None = None) -> str:
    """Hisoblaydi va (live bo'lsa) Перемещение yaratadi. Adminga yuboriladigan HTML matnni qaytaradi."""
    live = config.BALANCE_LIVE if live is None else live
    async with _run_lock:                                   # ikki marta bir vaqtda ishlamasin
        target, sources = await find_stores()
        neg = await stock_rows(target["id"], "negativeOnly")
        deficits = [{"id": api.entity_id(r), "name": r.get("name", "?"), "meta": r["meta"], "qty": -r["stock"]}
                    for r in neg if (r.get("stock") or 0) < 0]
        title = "🔄 <b>Ostatka tekshiruvi</b>" + ("" if live else " (sinov rejimi: hujjat yaratilmaydi)")
        if not deficits:
            return f"{title}\n✅ {html.escape(target['name'])} omborida minus qoldiq yo'q."
        src_stock = []
        for s in sources:
            src_stock.append((s, {api.entity_id(r): r.get("stock") or 0
                                  for r in await stock_rows(s["id"], "positiveOnly")}))
        moves, short = plan_transfers(deficits, src_stock)
        lines = [title, f"Minus qoldiq: {len(deficits)} ta mahsulot ({html.escape(target['name'])})"]
        org = await autoship.get_org("other") if (live and moves) else None
        stamp = datetime.now(TASHKENT).strftime("%d.%m.%Y %H:%M")
        for s in sources:
            pos = moves.get(s["id"])
            if not pos:
                continue
            lines.append(f"\n📦 <b>{html.escape(s['name'])}</b> → {html.escape(target['name'])}: {len(pos)} ta pozitsiya")
            lines += [f"• {html.escape(p['name'])}: {_num(p['qty'])}" for p in pos[:15]]
            if len(pos) > 15:
                lines.append(f"… va yana {len(pos) - 15} ta")
            if live:
                doc = await create_move(org, s, target, pos, f"Avto-balans {stamp} (bot)")
                lines.append(f"✅ Перемещение №{html.escape(str(doc.get('name', '?')))} yaratildi")
        if short:
            lines.append("\n⚠️ <b>Boshqa skladlarda ham yetmadi:</b>")
            lines += [f"• {html.escape(x['name'])}: yetmaydi {_num(x['short'])}" for x in short[:15]]
        return "\n".join(lines)


async def notify(bot, text: str) -> None:
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text)
        except Exception:
            logger.exception("Balans hisobotini yuborib bo'lmadi (%s)", admin_id)


def next_run(now: datetime | None = None) -> datetime:
    hh, mm = (int(x) for x in config.BALANCE_AT.split(":"))
    now = now or datetime.now(TASHKENT)
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


async def daily_loop(bot) -> None:
    """Har kuni BALANCE_AT da ishga tushadi. BALANCE_AT bo'sh bo'lsa — o'chiq."""
    if not config.BALANCE_AT:
        logger.info("Avto-balans o'chiq (BALANCE_AT bo'sh).")
        return
    while True:
        wait = (next_run() - datetime.now(TASHKENT)).total_seconds()
        await asyncio.sleep(max(wait, 1))
        try:
            await notify(bot, await run())
        except BalanceError as e:
            await notify(bot, f"⚠️ Avto-balans: {html.escape(str(e))}")
        except Exception:
            logger.exception("Avto-balans xatosi")
            await notify(bot, "⚠️ Avto-balans ishlamadi (xato). Render loglarini tekshiring.")
