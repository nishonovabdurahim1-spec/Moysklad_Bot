"""tochka_debts.py — «Точка» holatidagi otgruzkalarning qarzini bitta tugma bilan yopish.

Tochkalarga (o'z do'konlarimiz, «свои») otgruzka bot orqali «Точка» holatida yaratiladi. Ularning qarzini har bir tochka
uchun alohida «Привязка платежа» bilan yopish o'rniga, bu modul:
  1. «Точка» holatidagi, o'tkazilgan va to'liq to'lanmagan otgruzkalarni topadi (boshqa holatlar, masalan «Не оплачено» — tegilmaydi);
  2. ularni tochka (kontragent) + tashkilot + savdo kanali bo'yicha guruhlab, har guruhga «Приходный ордер» (cashin) yaratadi:
     operations[] orqali har otgruzkaga aynan qolgan qarz summasi bog'lanadi (bitta hujjatda ko'pi bilan debts.MAX_OPS ta);
  3. keyin har otgruzka haqiqatan to'langanini qayta o'qib tekshiradi;
  4. kerak bo'lsa yaratilgan hujjatlarni o'chirib, hammasini qaytaradi (undo).
Telegramga bog'liq emas. Pul tiyinda (1 so'm = 100).
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

import autoship
import config
import debts
import moysklad_api as api

logger = logging.getLogger(__name__)
STATE_NAME = config.SHIP_DEMAND_STATE          # «Точка»
DOC_TYPE = "cashin"                             # Приходный ордер — foydalanuvchi qo'lda ham shuni ishlatadi


class TochkaDebtError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato."""


def _href(obj: dict | None) -> str:
    return ((obj or {}).get("meta") or {}).get("href", "")


async def _state_href() -> str:
    try:
        return (await autoship.get_demand_state_meta(STATE_NAME))["href"]
    except autoship.ShippingError as e:
        raise TochkaDebtError(str(e)) from e


async def _list_state_demands(state_href: str) -> list[dict]:
    rows, off = [], 0
    while True:
        data = await api._request("GET", "/entity/demand", params={"filter": f"state={state_href};applicable=true",
                                                                     "order": "moment,asc", "limit": 1000, "offset": off})
        part = data.get("rows", []) or []
        rows += part
        if len(part) < 1000:
            break
        off += 1000
    return rows


def _row(r: dict) -> dict:
    due = int(r.get("sum") or 0) - int(r.get("payedSum") or 0)
    return {"id": r.get("id") or _href(r).rsplit("/", 1)[-1], "name": r.get("name", "?"), "meta": r["meta"],
            "agent": _href(r.get("agent")), "org": (r.get("organization") or {}).get("meta"),
            "channel": (r.get("salesChannel") or {}).get("meta"), "day": debts.demand_day(r.get("moment")),
            "sum": int(r.get("sum") or 0), "payed": int(r.get("payedSum") or 0), "due": due}


async def unpaid() -> list[dict]:
    """«Точка» holatidagi, o'tkazilgan, qarzi qolgan otgruzkalar (eskisidan)."""
    rows = await _list_state_demands(await _state_href())
    return [x for x in map(_row, rows) if x["due"] > 0 and x["org"]]


async def agent_names(dems: list[dict]) -> dict[str, str]:
    """Kontragent href -> nomi (har biri bir marta o'qiladi)."""
    out = {}
    for href in sorted({d["agent"] for d in dems if d["agent"]}):
        try:
            out[href] = (await api._request("GET", href)).get("name", "?")
        except api.MoySkladError:
            out[href] = "?"
    return out


def by_agent(dems: list[dict]) -> list[tuple[str, int, int]]:
    """[(kontragent href, soni, qarz)] — qarzi kattasidan."""
    acc: dict[str, list[int]] = {}
    for d in dems:
        a = acc.setdefault(d["agent"], [0, 0])
        a[0] += 1
        a[1] += d["due"]
    return sorted(((k, n, s) for k, (n, s) in acc.items()), key=lambda x: -x[2])


def plan_docs(dems: list[dict]) -> list[list[dict]]:
    """Hujjatlar rejasi: kontragent + tashkilot + savdo kanali bo'yicha guruh, har biri ko'pi bilan MAX_OPS ta."""
    groups: dict[tuple, list[dict]] = {}
    for d in dems:
        groups.setdefault((d["agent"], _href({"meta": d["org"]}), _href({"meta": d["channel"]})), []).append(d)
    out = []
    for items in groups.values():
        for i in range(0, len(items), debts.MAX_OPS):
            out.append(items[i:i + debts.MAX_OPS])
    return out


async def pay(selected: list[dict], *, live: bool | None = None, tag: str = "",
              on_progress: Callable[[int, int], Awaitable[None]] | None = None) -> dict:
    """Tanlangan otgruzkalarni yopadi. Oldin «Точка» ro'yxati qayta o'qiladi: boshqa joyda yopilgan yoki holati
    o'zgarganlari o'tkazib yuboriladi, summa = ko'rsatilgan qarz va hozirgi qarzning kichigi.
    -> {"docs": [{id,name,sum,n}], "paid", "count", "skipped": [nomlar], "unverified": [nomlar], "live", "planned"}"""
    live = config.DEBT_LIVE if live is None else live
    fresh = {d["id"]: d for d in await unpaid()}
    todo, skipped = [], []
    for d in selected:
        cur = fresh.get(d["id"])
        amount = min(d["due"], cur["due"]) if cur else 0
        if amount > 0:
            todo.append({**cur, "due": amount})
        else:
            skipped.append(d["name"])
    paid = sum(d["due"] for d in todo)
    plan = plan_docs(todo)
    if not todo or not live:
        return {"docs": [], "paid": paid, "count": len(todo), "skipped": skipped, "unverified": [], "live": live,
                "planned": len(plan)}

    docs = []
    for i, chunk in enumerate(plan):
        body = {"organization": {"meta": chunk[0]["org"]}, "agent": {"meta": {"href": chunk[0]["agent"], "type": "counterparty",
                                                                              "mediaType": "application/json"}},
                "sum": sum(d["due"] for d in chunk), "moment": debts._moment_now(), "applicable": True,
                "description": f"Bot: «{STATE_NAME}» qarzi yopildi, {len(chunk)} ta otgruzka" + (f" #{tag}" if tag else ""),
                "operations": [{"meta": d["meta"], "linkedSum": d["due"]} for d in chunk]}
        if chunk[0]["channel"]:
            body["salesChannel"] = {"meta": chunk[0]["channel"]}
        try:
            doc = await api._request("POST", f"/entity/{DOC_TYPE}", json_body=body)
        except api.MoySkladError as e:
            if docs:
                raise PartialError(docs, f"{len(docs)} ta hujjat yaratildi, keyingisida xato: {e}") from e
            raise
        docs.append({"id": doc.get("id"), "name": doc.get("name", "?"), "sum": body["sum"], "n": len(chunk)})
        if on_progress:
            try:
                await on_progress(i + 1, len(plan))
            except Exception:                              # progress xabari xatosi ishni to'xtatmasin
                logger.warning("progress xabari yangilanmadi", exc_info=True)

    after = {d["id"]: d for d in await unpaid()}          # tekshiruv: yopilganlar endi ro'yxatda yo'q yoki qarzi kamaygan
    before = {d["id"]: d for d in todo}
    unverified = [d["name"] for i, d in before.items()
                  if i in after and after[i]["payed"] < fresh[i]["payed"] + d["due"]]
    return {"docs": docs, "paid": paid, "count": len(todo), "skipped": skipped, "unverified": unverified, "live": True,
            "planned": len(plan)}


class PartialError(TochkaDebtError):
    """Bir qism hujjatlar yaratildi, keyin xato — yaratilganlar ro'yxati bilan (qaytarish mumkin bo'lsin)."""

    def __init__(self, docs: list[dict], msg: str):
        super().__init__(msg)
        self.docs = docs


async def undo(docs: list[dict]) -> tuple[int, list[str]]:
    """Yaratilgan Приходный ордер'larni o'chiradi. -> (o'chirilganlar soni, o'chmaganlar nomlari)."""
    ok, failed = 0, []
    for d in docs:
        try:
            await api._request("DELETE", f"/entity/{DOC_TYPE}/{d['id']}")
            ok += 1
        except api.MoySkladNotFound:
            ok += 1                                        # allaqachon o'chirilgan
        except api.MoySkladError:
            failed.append(str(d.get("name", "?")))
    return ok, failed
