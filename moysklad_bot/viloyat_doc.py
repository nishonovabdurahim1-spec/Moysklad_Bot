"""Viloyat nakladnoyini MoySklad'da yaratish (chat uchun). Mini App'dagi /api/documents (viloyat=true) bilan bir xil qoidalar:
tashkilot/ombor sozlamadagi kalit so'zlar bo'yicha, to'lov turi VILOYAT_PAYMENT, holat — oddiy tovar uchun VILOYAT_STATE,
konditor tovari uchun VILOYAT_STATE_KOND (shuning uchun guruhga qarab alohida hujjat), sana — yuk xatdagi kun + hozirgi soat."""
from __future__ import annotations

from datetime import datetime, timedelta

import autoship
import config
import database
import moysklad_api as api
import viloyat
from draft_store import default_selection, get_catalog, get_payment_options


class DocError(Exception):
    """Hujjatni yaratib bo'lmadi (foydalanuvchiga ko'rsatiladi)."""


async def _pick(kind: str, keywords: list[str], user_id: int) -> dict:
    cat = await get_catalog(kind)
    label = "Tashkilot" if kind == "org" else "Ombor"
    if keywords:
        found, err = viloyat.pick_by_keywords(cat, keywords, label)
        if err:
            raise DocError(err)
        return found
    org, store = await default_selection(user_id)
    chosen = org if kind == "org" else store
    if not chosen:
        raise DocError(f"{label} tanlanmagan. /setup orqali standart {label.lower()}ni belgilang.")
    return chosen


def ms_to_tashkent(moment: str | None) -> str:
    """MoySklad vaqti ("2026-11-30 08:01:12.000", Moskva) -> Toshkent "30.11.2026 10:01". Noma'lum bo'lsa — bo'sh."""
    try:
        t = datetime.strptime(str(moment)[:16], "%Y-%m-%d %H:%M") + timedelta(hours=2)
        return t.strftime("%d.%m.%Y %H:%M")
    except (ValueError, TypeError):
        return ""


def _moment(date_iso: str | None) -> str | None:
    now_msk = datetime.utcnow() + timedelta(hours=3)
    if date_iso:
        hm = (datetime.utcnow() + timedelta(hours=5)).strftime("%H:%M")
        return api.tashkent_to_moysklad(f"{date_iso}T{hm}")
    return autoship.business_moment(now_msk.strftime("%Y-%m-%d %H:%M:%S"))


def merge_products(lines: list[dict]) -> list[dict]:
    """Bir xil tovar va narxdagi qatorlarni qo'shadi -> create_document items."""
    merged: dict[str, dict] = {}
    for ln in lines:
        for p in ln["products"]:
            k = f"{p['id']}|{p['price']}"
            if k in merged:
                merged[k]["quantity"] += p["qty"]
            else:
                merged[k] = {"product_id": p["id"], "quantity": p["qty"], "price": p["price"]}
    return list(merged.values())


async def create_group(group: str, lines: list[dict], agent: dict, date_iso: str | None, user_id: int, user_name: str = "") -> dict:
    """Bitta guruh (vil | kond) uchun «Отгрузка» yaratadi. -> {id, name, sum, n, group}"""
    items = merge_products(lines)
    if not items:
        raise DocError("Hujjatga qo'shadigan tovar yo'q.")
    org = await _pick("org", config.VILOYAT_ORG_KEYWORDS, user_id)
    store = await _pick("store", config.VILOYAT_STORE_KEYWORDS, user_id)
    attributes, perr = viloyat.payment_attributes(await get_payment_options("demand"))
    if perr:
        raise DocError(perr)
    state_meta = None
    state = viloyat.state_name(group)
    if state:
        try:
            state_meta = await autoship.get_demand_state_meta(state)
        except autoship.ShippingError as e:
            raise DocError(str(e)) from e
    try:
        res = await api.create_document(doc_type="demand", organization_id=org["id"], store_id=store["id"], items=items,
                                        agent_id=agent["id"], description="", attributes=attributes,
                                        moment=_moment(date_iso), state_meta=state_meta)
    except (api.MoySkladError, ValueError) as e:
        raise DocError(str(e)) from e
    total = sum(p["sum"] for ln in lines for p in ln["products"])
    # MoySklad hujjatni saqlagach raqam/sanani o'zgartirgan bo'lishi mumkin (masalan eski sana) — haqiqiy holatini qayta o'qiymiz
    real = res
    if res.get("id"):
        try:
            real = await api._request("GET", f"/entity/demand/{res['id']}", params={"expand": "state"}) or res
        except api.MoySkladError:
            real = res
    out = {"id": res.get("id", ""), "name": real.get("name") or res.get("name", "?"), "sum": round(total, 2), "n": len(lines), "group": group,
           "date": ms_to_tashkent(real.get("moment") or res.get("moment")), "state": ((real.get("state") or {}).get("name") or state),
           "org": org["name"], "store": store["name"], "payment": config.VILOYAT_PAYMENT if attributes else "",
           "items": [{"name": p["name"], "qty": p["qty"], "price": p["price"], "sum": p["sum"]} for ln in lines for p in ln["products"]]}
    try:   # hujjat yaratilgan — tarixga yozishdagi xato foydalanuvchiga ko'rinmasin
        database.save_document(user_id, "demand", out["id"], out["name"], user_name=user_name, source="chat",
                               counterparty=agent["name"], total=total, org_name=org["name"], store_name=store["name"])
    except Exception:
        pass
    return out
