"""comment_alias.py — «Izoh lug'ati»: admin bir marta o'rgatgan so'zlar.

Tochkadagilar bir xil narsani har xil yozadi («gorila», «горила 1 блок», «Gorilla»). Admin Mini App'da («Zakaz» → «Izoh tekshiruvi»)
noma'lum so'zni MoySklad mahsulotiga bog'laydi — bot keyingi zakazlarda o'sha so'zni AI'ga va taxminga qoldirmasdan, aynan
shu mahsulot sifatida qo'shadi. AI ishlamay qolsa ham lug'at ishlayveradi.

Qoidalar (xavfsizlik uchun):
  • moslash faqat ANIQ (kirill/lotin, katta-kichik harf, vergul/nuqta farqisiz); juda uzun nomda 1 harflik xatoga ruxsat;
  • «per» (1 blok/quti = necha dona) FAQAT izohda blok/quti/коробка/пачка yozilganda ko'paytiriladi: «gorila 2 блок» → 2×per,
    «gorila 24 шт» → 24 (o'zgarishsiz);
  • lug'atdagi mahsulot MoySklad'da topilmasa — qo'shilmaydi, adminga aytiladi.
"""
from __future__ import annotations

from difflib import SequenceMatcher

import database
import viloyat
from comment_items import _key

PACK_UNITS = {"quti", "box", "korobka", "kor", "blok", "pachka", "блок", "блока", "блоки", "коробка", "коробки", "кор",
              "пачка", "пачки", "уп", "упаковка", "упаковки"}


def key(name: str | None) -> str:
    return _key(name or "")


def is_pack(unit: str | None) -> bool:
    return (unit or "").strip().lower().rstrip(".") in PACK_UNITS


def split_products(s: str | None) -> list[str]:
    return [p.strip() for p in (s or "").split(";") if p.strip()]


def lookup(name: str | None, rows: list[dict] | None = None) -> dict | None:
    """Izohdagi mahsulot nomiga mos lug'at qatori (yoki None). Aniq moslik, yoki juda yaqin va yagona nomzod."""
    k = key(name)
    if not k:
        return None
    rows = database.comment_aliases_all() if rows is None else rows
    for r in rows:
        if r["alias"] == k:
            return r
    ranked = sorted(((SequenceMatcher(None, k, r["alias"]).ratio(), r) for r in rows), key=lambda x: -x[0])
    if ranked and ranked[0][0] >= 0.92 and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.04):
        return ranked[0][1]
    return None


def final_qty(entry: dict, qty: float, unit: str | None) -> float:
    """Izohdagi miqdor → mahsulot birligidagi miqdor (blok/quti bo'lsa per ga ko'paytiriladi)."""
    per = float(entry.get("per") or 1)
    return round(qty * per, 6) if is_pack(unit) else qty


async def products_of(entry: dict) -> tuple[list[dict], list[str]]:
    """Lug'at qatoridagi mahsulotlarni MoySklad'dan topadi: ([{id, name, uom}], topilmagan nomlar)."""
    found, missing = [], []
    for pn in split_products(entry["product"]):
        prod = await viloyat.find_product(pn)
        if prod:
            found.append({"id": prod["id"], "name": prod["name"], "uom": prod.get("uom", "")})
        else:
            missing.append(pn)
    return found, missing
