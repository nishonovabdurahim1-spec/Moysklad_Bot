"""Viloyat nakladnoyini MoySklad'da yaratish (chat uchun). Mini App'dagi /api/documents (viloyat=true) bilan bir xil qoidalar:
tashkilot/ombor sozlamadagi kalit so'zlar bo'yicha, to'lov turi VILOYAT_PAYMENT, holat — oddiy tovar uchun VILOYAT_STATE,
konditor tovari uchun VILOYAT_STATE_KOND (shuning uchun guruhga qarab alohida hujjat), sana — yuk xatdagi kun + hozirgi soat."""
from __future__ import annotations

from datetime import datetime, timedelta

import autoship
import config
import database
import moysklad_api as api
from draft_store import default_selection, get_catalog, get_payment_options


class DocError(Exception):
    """Hujjatni yaratib bo'lmadi (foydalanuvchiga ko'rsatiladi)."""


async def _pick(kind: str, keywords: list[str], user_id: int) -> dict:
    cat = await get_catalog(kind)
    label = "Tashkilot" if kind == "org" else "Ombor"
    if keywords:
        hit = [x for x in cat if any(k in (x["name"] or "").lower() for k in keywords)]
        if len(hit) != 1:
            raise DocError(f"{label} topilmadi: «{'/'.join(keywords)}». Mavjud: {', '.join(x['name'] for x in cat)}")
        return hit[0]
    org, store = await default_selection(user_id)
    chosen = org if kind == "org" else store
    if not chosen:
        raise DocError(f"{label} tanlanmagan. /setup orqali standart {label.lower()}ni belgilang.")
    return chosen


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
    attributes = None
    pay = await get_payment_options("demand")
    if pay and pay["options"]:
        want = config.VILOYAT_PAYMENT.strip().lower()
        opt = next((o for o in pay["options"] if o["name"].strip().lower() == want), None)
        if opt:
            attributes = [{"meta": pay["attr_meta"], "value": {"meta": opt["meta"]}}]
        elif pay["required"]:
            raise DocError(f"Тип оплаты «{config.VILOYAT_PAYMENT}» topilmadi. Mavjud: {', '.join(o['name'] for o in pay['options'])}")
    state_meta = None
    state = (config.VILOYAT_STATE_KOND if group == "kond" else config.VILOYAT_STATE).strip()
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
    out = {"id": res.get("id", ""), "name": res.get("name", "?"), "sum": round(total, 2), "n": len(lines), "group": group}
    try:   # hujjat yaratilgan — tarixga yozishdagi xato foydalanuvchiga ko'rinmasin
        database.save_document(user_id, "demand", out["id"], out["name"], user_name=user_name, source="chat",
                               counterparty=agent["name"], total=total, org_name=org["name"], store_name=store["name"])
    except Exception:
        pass
    return out
