"""Mahsulot standartlari: otgruzka paytida zakazdagi miqdor standart qadamga (pachka/korobka) yaxlitlanadi.
Ro'yxat standards.json da (Excel «Стандарты при заказе» dan). Misollar:
  Птичье молоко 380г (qadam 10): 7→10, 15→20;   160 gr (qadam 15): 10→15, 20→15, 25→30;
  Кофе собой коробка (qadam 50, up 0.4): 70→100;   Frozen 500мл (qadam 17, min 34): 20→34."""
from __future__ import annotations

import json
import logging
import re
from difflib import SequenceMatcher
from pathlib import Path

logger = logging.getLogger(__name__)
_FILE = Path(__file__).parent / "standards.json"
_EPS = 1e-9
_loaded: list[dict] | None = None


def _key(name: str | None) -> str:
    s = (name or "").lower().replace("ё", "е")
    return re.sub(r"[^\w]+", "", s)


def _seed_from_file() -> list[dict]:
    try:
        return json.loads(_FILE.read_text(encoding="utf-8")).get("standards", [])
    except Exception as e:
        logger.warning("standards.json o'qilmadi: %s", e)
        return []


def load() -> list[dict]:
    """Standartlar: bazadan (Mini ilovada tahrirlanadi). Baza bo'sh bo'lsa — standards.json dan birinchi marta to'ldiriladi."""
    global _loaded
    if _loaded is None:
        import database
        try:
            if database.standards_count() == 0:
                for r in _seed_from_file():
                    database.standard_set(r["name"], r["step"], r.get("min"), r.get("up", 0.5), r.get("unit"))
            _loaded = [{k: v for k, v in r.items() if v is not None} for r in database.standards_all()]
        except Exception as e:
            logger.warning("Standartlar bazadan o'qilmadi, fayldan olinadi: %s", e)
            _loaded = _seed_from_file()
    return _loaded


def reset_cache() -> None:
    global _loaded
    _loaded = None


def find(name: str | None) -> dict | None:
    """Mahsulot nomi bo'yicha standart: avval aniq (belgilarsiz), keyin juda yaqin (≥0.93)."""
    k = _key(name)
    if not k:
        return None
    best, best_r = None, 0.0
    for s in load():
        sk = _key(s["name"])
        if sk == k:
            return s
        r = SequenceMatcher(None, k, sk).ratio()
        if r > best_r:
            best, best_r = s, r
    return best if best_r >= 0.93 else None


def round_qty(qty: float, step: float, minimum: float | None = None, up: float = 0.5) -> float:
    """qty ni step ning karralisiga yaxlitlaydi: qoldiq step*up dan kam bo'lmasa — yuqoriga, aks holda pastga; kamida minimum."""
    if qty <= 0 or step <= 0:
        return qty
    n = int((qty + _EPS) // step)
    rem = qty - n * step
    if rem > _EPS and rem >= up * step - _EPS:
        n += 1
    res = n * step
    res = max(res, minimum if minimum else step)
    return round(res, 6)


def adjust(name: str | None, qty: float, uom: str | None = None) -> tuple[float, bool]:
    """(yangi miqdor, o'zgardimi). Standart topilmasa — miqdor o'zgarmaydi."""
    s = find(name)
    if not s:
        return qty, False
    k = 0.001 if (s.get("unit") == "гр" and (uom or "").lower().startswith("кг")) else 1.0
    step = s["step"] * k
    new = round_qty(qty, step, (s.get("min") or s["step"]) * k, s.get("up", 0.5))
    return new, abs(new - qty) > 1e-9


async def check_against_moysklad() -> list[dict]:
    """Har bir standart nomini MoySklad mahsulotlari bilan solishtiradi.
    Qaytaradi: [{name, ok, suggestions: [MoySklad nomlari]}] — ok=False bo'lsa yaxlitlash shu mahsulotga ishlamaydi."""
    import asyncio

    import moysklad_api as api
    sem = asyncio.Semaphore(5)

    async def one(st: dict) -> dict:
        name = st["name"]
        words = sorted(re.findall(r"\w{3,}", name), key=len, reverse=True)
        queries = [name] + ([" ".join(words[:2])] if len(words) > 1 else []) + words[:1]
        seen: dict[str, float] = {}
        async with sem:
            for q in dict.fromkeys(queries):
                try:
                    rows = await api.search_products(q, limit=20)
                except Exception:
                    continue
                for r in rows:
                    n = r.get("name") or ""
                    if _key(n) == _key(name):
                        return {"name": name, "ok": True, "suggestions": []}
                    seen[n] = max(seen.get(n, 0), SequenceMatcher(None, _key(n), _key(name)).ratio())
        sug = [n for n, r in sorted(seen.items(), key=lambda x: -x[1]) if r >= 0.6][:4]
        return {"name": name, "ok": False, "suggestions": sug}
    return await asyncio.gather(*(one(s) for s in load()))
