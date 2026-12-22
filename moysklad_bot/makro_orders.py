"""makro_orders.py — «Макро» do'konlari Excel zakazlari (SAP eksporti): bitta faylda bir nechta filial bo'lishi mumkin.

Fayl ustunlari: ДатаСоздан | З-д | Маркет-КодНазвание | ДокумЗакуп | Номер поставки | Артикул | Наименование | Цена нетто |
Кол-во в поставке | БЕИ | Д/поставки до | Поставщик | Номер счета поставщика | Договор.

Qoidalar (qolgani chain_orders.import_order bilan bir xil — narx kontragent narx turidan, otgruzka, dublikat himoyasi):
  * Har «ДокумЗакуп» (Makro zakaz raqami) — alohida zakaz/otgruzka; raqam takror kelsa qayta ochilmaydi.
  * Filial: «M006-ТАШ..ГЛИНКА» -> kod «M006». Kod -> MoySklad kontragenti eslab qolinadi (chain_store «makro:M006»).
    Birinchi marta: nomi «Макро - …» kontragentlardan biriga aniq mos kelsa (ГЛИНКА = Глинка, ОЛМАЛЫК = Олмалик) — o'zi bog'lanadi,
    aks holda bot tugmalar bilan so'raydi. Makro uchun kontragent HECH QACHON avtomatik yaratilmaydi.
  * Mahsulot: Makro «Артикул» -> MoySklad mahsuloti eslab qolinadi (chain_products «makro:1000121914»). Nomlar lotincha
    («MOROJ.ICE CREAM YAGODA 120ML»), shuning uchun bot o'xshashini TAKLIF qiladi, lekin siz tasdiqlamaguningizcha ishlatmaydi.
  * Tashkilot — fayldagi yetkazib beruvchi (OOO VERTUNO): MAKRO_ORG_KEYWORDS.

Bu modul aiogram'ga bog'liq emas; Telegram qismi handlers/chain.py da.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime
from difflib import SequenceMatcher

import config
import database
import moysklad_api as api
from chain_orders import ChainItem, ChainOrder, ChainParseError, read_rows

logger = logging.getLogger(__name__)

COMPANY = "Макро"
STORE_PREFIX = "makro:"            # chain_store kaliti: makro:M006
PRODUCT_PREFIX = "makro:"          # chain_products kaliti: makro:1000121914
SUGGEST_MIN = 0.55                 # shundan past o'xshashlik taklif qilinmaydi


def is_makro(order: ChainOrder) -> bool:
    return (order.company or "").strip() == COMPANY


# ----------------------------------------------------------------------
# O'qish
# ----------------------------------------------------------------------
_HEAD = (("датасоздан", "created"), ("з-д", "plant"), ("маркет", "market"), ("докумзакуп", "po"),
         ("номер поставки", "delivery_no"), ("артикул", "art"), ("наименование", "name"), ("цена", "price"),
         ("кол-во", "qty"), ("беи", "unit"), ("д/поставки", "delivery"), ("номер счета", "supplier_name"),
         ("поставщик", "supplier"), ("договор", "contract"))


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return " ".join(str(v).replace("\xa0", " ").split())


def _num(v) -> float | None:
    if isinstance(v, bool) or v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(" ", "").replace("\xa0", "").replace(",", "."))
    except ValueError:
        return None


def _date(v) -> str:
    s = _cell(v)
    m = re.search(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})", s) or None
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(\d{2})[.\-/](\d{2})[.\-/](\d{4})", s)
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


def _header_map(cells: list[str]) -> dict[str, int]:
    cols: dict[str, int] = {}
    for j, c in enumerate(cells):
        low = c.lower()
        for prefix, key in _HEAD:
            if low.startswith(prefix) and key not in cols:
                cols[key] = j
                break
    return cols


def find_header(rows: list[list]) -> tuple[int, dict[str, int]] | None:
    """Makro jadvali sarlavhasi bo'lsa — (qator, ustunlar), aks holda None. Ikki shakl:
    yangi — «Маркет-КодНазвание» ustuni (M006-ТАШ..ГЛИНКА); eski (Лист1) — ikkita «З-д» ustuni: kod (WT03) va nom (Долина)."""
    for i, raw in enumerate(rows[:30]):
        cells = [_cell(c) for c in raw]
        cols = _header_map(cells)
        if "market" not in cols:
            plants = [j for j, c in enumerate(cells) if c.lower() == "з-д"]
            if len(plants) >= 2:
                cols["plant"], cols["plant_name"] = plants[0], plants[1]
        if {"art", "po", "qty"} <= cols.keys() and ("market" in cols or "plant_name" in cols):
            return i, cols
    return None


def looks_like(data: bytes) -> bool:
    try:
        return find_header(read_rows(data)) is not None
    except Exception:
        return False


_LAT2CYR = str.maketrans("ABCEHKMOPTXYaceopxy", "АВСЕНКМОРТХУасеорху")


_CODE = re.compile(r"\s*([A-Za-zА-Яа-я]{1,3})\s*(\d{1,4})(?!\d)")
_CYR_UP = str.maketrans("АВЕКМНОРСТХУ", "ABEKMHOPCTXY")


def store_code(market: str) -> str:
    """«M006-ТАШ..ГЛИНКА» -> «M006» (kirillcha «М» ham lotinchaga), eski shakl «WT03 Долина» -> «WT03». Kod yo'q bo'lsa ''."""
    m = _CODE.match(market or "")
    if not m:
        return ""
    letters = m.group(1).upper().translate(_CYR_UP)
    if not re.fullmatch(r"[A-Z]+", letters):
        return ""
    return f"M{int(m.group(2)):03d}" if letters == "M" else letters + m.group(2)


def store_title(market: str) -> str:
    """«M006-ТАШ..ГЛИНКА» -> «ГЛИНКА», «M148-ТАШ.ОБЛ..ОЛМАЛЫК» -> «ОЛМАЛЫК», «M007-ТАШ..ТЦ ЧИЛАНЗАР» -> «ТЦ ЧИЛАНЗАР»,
    «WT03 Долина» -> «Долина»."""
    s = (market or "").strip()
    if ".." in s:
        s = s.rsplit("..", 1)[1]
    elif store_code(s):
        s = _CODE.sub("", s, count=1).lstrip(" -")
    s = " ".join(s.split())
    return s.translate(_LAT2CYR) if re.search(r"[а-яА-ЯёЁ]", s) else s


def parse(data: bytes) -> list[ChainOrder]:
    """Makro faylidagi zakazlar (har ДокумЗакуп — bittadan). Makro formati bo'lmasa ChainParseError."""
    rows = read_rows(data)
    found = find_header(rows)
    if not found:
        raise ChainParseError("Makro zakaz jadvali topilmadi (Артикул / ДокумЗакуп / Маркет ustunlari kerak).")
    head, cols = found
    orders: dict[str, ChainOrder] = {}
    for i, raw in enumerate(rows[head + 1:], head + 2):
        def get(key: str, raw=raw):
            j = cols.get(key)
            return raw[j] if j is not None and j < len(raw) else None
        art, name, po = _cell(get("art")), _cell(get("name")), _cell(get("po"))
        if not art and not name:
            continue                                            # bo'sh / «Итого» qatori
        if not po:
            raise ChainParseError(f"{i}-qator: «{name or art}» uchun ДокумЗакуп (zakaz raqami) yo'q.")
        qty = _num(get("qty"))
        if qty is None or qty <= 0:
            raise ChainParseError(f"{i}-qator: «{name or art}» miqdori noto'g'ri.")
        market = _cell(get("market")) if "market" in cols else f"{_cell(get('plant'))} {_cell(get('plant_name'))}".strip()
        code = store_code(market)
        if not code:
            raise ChainParseError(f"{i}-qator: Makro filial kodi o'qilmadi («{market}»).")
        o = orders.get(po)
        if o is None:
            supplier = " ".join(x for x in (_cell(get("supplier_name")), _cell(get("supplier"))) if x)
            note = " · ".join(x for x in (f"поставка {_cell(get('delivery_no'))}" if _cell(get("delivery_no")) else "",
                                          f"договор {_cell(get('contract'))}" if _cell(get("contract")) else "") if x)
            o = orders[po] = ChainOrder(order_no=po, order_date=_date(get("created")), supplier=supplier,
                                        delivery_date=_date(get("delivery")), company=COMPANY,
                                        store=f"{code} {store_title(market)}".strip(), note=note)
        elif store_code(o.store) != code:
            raise ChainParseError(f"№{po} zakazida ikki xil filial bor ({o.store} va {market}).")
        q = int(qty) if float(qty).is_integer() else qty
        same = next((it for it in o.items if it.sku == art), None)
        if same:
            same.qty += q
        else:
            o.items.append(ChainItem(sku=art, name=name or art, unit=_cell(get("unit")) or "ШТ", qty=q,
                                     file_price=_num(get("price")) or 0, barcode=""))
    if not orders:
        raise ChainParseError("Makro faylida mahsulot qatorlari yo'q.")
    return list(orders.values())


# ----------------------------------------------------------------------
# Filial -> kontragent
# ----------------------------------------------------------------------
_DROP = {"таш", "тц", "обл", "г", "макро", "makro", "macro", "м", "магазин"}


def fold(s: str | None) -> str:
    """Taqqoslash uchun: lotincha o'xshash harflar kirillchaga, ё->е, ы->и, ортиқча so'zlar (ТАШ, ТЦ, ОБЛ, Макро) olib tashlanadi."""
    s = (s or "").translate(_LAT2CYR).lower().replace("ё", "е").replace("ы", "и").replace("ъ", "").replace("'", "")
    words = [w for w in re.split(r"[^\w]+", s) if w and w not in _DROP]
    return "".join(words)


async def makro_agents() -> list[dict]:
    """MoySklad'dagi «Макро - …» kontragentlari: [{id, name}] (nom bo'yicha tartiblangan)."""
    seen: dict[str, dict] = {}
    for q in ("Макро", "Makro"):
        for r in await api.search_counterparty(q, limit=100):
            name = (r.get("name") or "").strip()
            if fold(name.split("-", 1)[0]) == "" and re.match(r"(?i)\s*(макро|makro)\b", name) and not r.get("archived"):
                seen.setdefault(api.entity_id(r), {"id": api.entity_id(r), "name": name})
    return sorted(seen.values(), key=lambda x: x["name"])


def match_agent(title: str, agents: list[dict]) -> dict | None:
    """Makro filial nomi -> YAGONA aniq mos kontragent (harf farqi: ы/и, lotin/kirill, «ТЦ», «ТАШ» hisobga olinmaydi)."""
    t = fold(title)
    if not t:
        return None
    hit = [a for a in agents if fold(a["name"]) == t]
    if len(hit) == 1:
        return hit[0]
    hit = [a for a in agents if len(t) >= 4 and fold(a["name"]) and (t in fold(a["name"]) or fold(a["name"]) in t)]
    return hit[0] if len(hit) == 1 else None


async def resolve_counterparty(order: ChainOrder) -> dict | None:
    """{id, name, created: False, price_type} yoki None (filial hali bog'lanmagan — foydalanuvchi tanlaydi)."""
    code = store_code(order.store)
    saved = database.chain_store_get(STORE_PREFIX + code) if code else None
    if saved:
        try:
            row = await api._request("GET", f"/entity/counterparty/{saved['agent_id']}")
            return {"id": saved["agent_id"], "name": row.get("name") or saved["agent_name"], "created": False,
                    "price_type": (row.get("priceType") or {}).get("name") or ""}
        except api.MoySkladNotFound:
            database.chain_store_delete(STORE_PREFIX + code)
    title = order.store[len(code):].strip() if code else order.store
    alias = database.chain_store_get(STORE_PREFIX + NAME_TAG + fold(title)) if fold(title) else None
    if alias:                                               # Excel'dagi nomi bo'yicha o'rgatilgan
        try:
            row = await api._request("GET", f"/entity/counterparty/{alias['agent_id']}")
            if code:
                database.chain_store_set(STORE_PREFIX + code, alias["agent_id"], row.get("name") or alias["agent_name"])
            return {"id": alias["agent_id"], "name": row.get("name") or alias["agent_name"], "created": False,
                    "price_type": (row.get("priceType") or {}).get("name") or ""}
        except api.MoySkladNotFound:
            database.chain_store_delete(STORE_PREFIX + NAME_TAG + fold(title))
    agent = match_agent(title, await makro_agents())
    if agent is None:
        return None
    full = await api._request("GET", f"/entity/counterparty/{agent['id']}")
    database.chain_store_set(STORE_PREFIX + code, agent["id"], agent["name"])
    logger.info("Makro filiali bog'landi: %s -> %s", order.store, agent["name"])
    return {"id": agent["id"], "name": full.get("name") or agent["name"], "created": False,
            "price_type": (full.get("priceType") or {}).get("name") or ""}


NAME_TAG = "n:"                     # chain_store «makro:n:<nom>» — kodsiz, Excel'dagi filial nomi bo'yicha bog'lanish


def set_store(code: str, agent_id: str, agent_name: str) -> None:
    database.chain_store_set(STORE_PREFIX + code, agent_id, agent_name)


def teach_store(text: str, agent_id: str, agent_name: str) -> str:
    """Excel'dagi yozuv («M006», «M006-ТАШ..ГЛИНКА» yoki «ГЛИНКА») -> kontragent. Kod bo'lsa — kod bo'yicha, bo'lmasa nom
    bo'yicha eslab qolinadi. Qaytaradi: ko'rsatiladigan kalit («M006» yoki «ГЛИНКА»). Bo'sh/noto'g'ri bo'lsa ValueError."""
    code = store_code(text)
    if code:
        set_store(code, agent_id, agent_name)
        return code
    title = store_title(text)
    if len(fold(title)) < 3:
        raise ValueError("Excel'dagi kod (M006) yoki filial nomini yozing.")
    database.chain_store_set(STORE_PREFIX + NAME_TAG + fold(title), agent_id, agent_name)
    database.vil_meta_set(f"makro_store_name:{fold(title)}", title[:100])
    return title


def stores() -> list[dict]:
    """[{code, agent_id, agent_name}] — code: «M006» yoki nom bo'yicha bog'langanda Excel'dagi nom («ГЛИНКА»)."""
    out = []
    for r in database.chain_store_prefixed(STORE_PREFIX):
        key = r["store_key"][len(STORE_PREFIX):]
        if key.startswith(NAME_TAG):
            key = database.vil_meta_get(f"makro_store_name:{key[len(NAME_TAG):]}") or key[len(NAME_TAG):]
        out.append({"code": key, "agent_id": r["agent_id"], "agent_name": r["agent_name"]})
    return out


# ----------------------------------------------------------------------
# Artikul -> mahsulot
# ----------------------------------------------------------------------
_CATALOG: tuple[float, list[dict]] | None = None
_CATALOG_TTL = 600


async def catalog(refresh: bool = False) -> list[dict]:
    """Hamma faol mahsulotlar [{id, name, article, code}] (10 daqiqa kesh; telefon xotirasi uchun faqat shu maydonlar)."""
    global _CATALOG
    if _CATALOG and not refresh and time.time() - _CATALOG[0] < _CATALOG_TTL:
        return _CATALOG[1]
    items: list[dict] = []
    async for page in api.iter_rows("/entity/product"):
        for r in page:
            if r.get("archived"):
                continue
            items.append({"id": api.entity_id(r), "name": r.get("name") or "", "article": str(r.get("article") or ""),
                          "code": str(r.get("code") or "")})
    _CATALOG = (time.time(), items)
    return items


def clear_cache() -> None:
    global _CATALOG
    _CATALOG = None


_CYR2LAT = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k",
            "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h",
            "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya",
            "қ": "k", "ғ": "g", "ў": "u", "ҳ": "h"}
_UNIT = {"ml": "ml", "мл": "ml", "l": "l", "л": "l", "lt": "l", "литр": "l", "gr": "g", "g": "g", "гр": "g", "г": "g",
         "kg": "kg", "кг": "kg", "sht": "sht", "шт": "sht"}
_STOP = {"moroj", "cono", "kono", "morojenoe", "morozhenoe", "morojnoe", "marojnoe", "muzqaymoq", "ice", "cream", "krem", "krim", "ays", "ais",
         "sht", "dona", "x", "stakan", "new", "nyu"}
# Bir xil narsaning turli yozilishi (Makro lotincha/o'zbekcha <-> MoySklad ruscha): so'z boshi -> bitta shakl
_SYN = ((("qaymoq", "kaymok", "slivoch", "slivk"), "slivoch"), (("kakos", "kokos"), "kokos"),
        (("sherbet", "sorbet"), "sorbet"), (("vistash", "fistash", "pistach", "pistash"), "fistash"),
        (("klubni",), "klubnik"), (("banan",), "banan"), (("shokol", "chokol"), "shokolad"), (("yagod",), "yagod"),
        (("marakuy",), "marakuy"), (("lesn",), "lesn"), (("baunt", "bount"), "baunti"), (("fruit", "frut"), "frut"),
        (("ferer",), "ferero"), (("vanil",), "vanil"), (("kivi",), "kivi"))
_NOT_ICE = ("djem", "sirop", "smes", "kokteil", "kokteyl", "topin", "chai", "chay", "sok", "pyure", "djus", "lopatk", "stakanchik",
            "konus", "vafl", "posipk")
_PHRASES = (("ormon mevalari", "lesnie yagodi"), ("ormon mevasi", "lesnie yagodi"))
_SIZE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(ml|мл|lt|l|л|литр|gr|g|гр|г|kg|кг)(?![a-zа-я])", re.I)


def _translit(s: str) -> str:
    return "".join(_CYR2LAT.get(ch, ch) for ch in s.lower().replace("ё", "е"))


def _squash(w: str) -> str:
    """Bir xil tovushlarni yaqinlashtirish: kh->h, ks->x, ikki harf -> bitta, «y» unli oldidan."""
    w = w.replace("kh", "h").replace("ks", "x").replace("iy", "i").replace("yy", "y").replace("w", "v").replace("ph", "f")
    w = w.replace("ch", "\x00").replace("c", "k").replace("\x00", "ch")          # coca/calippo = koka/kalippo
    w = re.sub(r"(.)\1+", r"\1", w)
    for prefixes, canon in _SYN:
        if w.startswith(prefixes):
            return canon
    return w


def sizes(name: str) -> set[str]:
    out = set()
    for num, unit in _SIZE.findall(name or ""):
        n = float(num.replace(",", "."))
        u = _UNIT.get(unit.lower(), unit.lower())
        if u == "l":
            n, u = n * 1000, "ml"
        if u == "kg":
            n, u = n * 1000, "g"
        out.add(f"{n:g}{u}")
    return out


def words(name: str) -> list[str]:
    s = _SIZE.sub(" ", name or "")
    s = re.sub(r"[’'ʻ`ʼ]", "", _translit(s))
    for a, b in _PHRASES:
        s = s.replace(a, b)
    toks = [_squash(t) for t in re.split(r"[^a-z0-9]+", s) if t and t not in _STOP]
    return [t for t in toks if t not in _STOP and not t.isdigit() and len(t) > 1]


def _cover(a: list[str], b: list[str]) -> float:
    if not a:
        return 0.0
    tot = sum(len(x) for x in a)
    def r(x: str, y: str) -> float:
        same = 0
        while same < min(len(x), len(y)) and x[same] == y[same]:
            same += 1
        return max(SequenceMatcher(None, x, y).ratio(), 0.9 if same >= 5 else 0.0)
    got = sum(len(x) * max((r(x, y) for y in b), default=0.0) for x in a)
    return got / tot


def similarity(makro_name: str, ms_name: str) -> float:
    """0..1. Hajmi (120ML, 150GR) ikkalasida bo'lib, farq qilsa — 0. Nomlar transliteratsiya qilinib so'zma-so'z solishtiriladi."""
    sa, sb = sizes(makro_name), sizes(ms_name)
    if sa and sb and not (sa & sb):
        return 0.0
    wa, wb = words(makro_name), words(ms_name)
    if not wa or not wb:
        return 0.0
    score = 0.65 * _cover(wa, wb) + 0.35 * _cover(wb, wa)
    if sa and not sb:
        score -= 0.1
        if len(wb) == 1:                             # «Клубника», «Манго» — xomashyo, muzqaymoq emas: faqat taklif
            score = min(score, 0.6)
    if any(w.startswith(_NOT_ICE) for w in wb):       # джем, сироп, смесь... — Makro muzqaymog'i bo'lishi mumkin emas
        score *= 0.7
    return max(0.0, min(1.0, score))


async def candidates(item: ChainItem, limit: int = 6) -> list[dict]:
    """O'xshash MoySklad mahsulotlari [{id, name, score}] — eng mosi birinchi. Makro artikuli MoySklad artikuli/kodiga teng
    bo'lsa — o'sha 1.0 ball bilan birinchi."""
    cat = await catalog()
    art = item.sku.strip()
    out = []
    for p in cat:
        if art and art in (p["article"], p["code"]):
            sc = 1.0
        else:
            sc = similarity(item.name, p["name"])
        if sc >= SUGGEST_MIN:
            out.append({"id": p["id"], "name": p["name"], "score": round(sc, 3)})
    out.sort(key=lambda x: (-x["score"], x["name"]))
    return out[:limit]


SUGGEST_OK = 0.7                   # «Takliflarni tasdiqlash» faqat shundan yuqori va raqibidan aniq ustun bo'lsa


def best(cands: list[dict]) -> dict | None:
    """Ishonchli taklif: eng yuqori ball >= SUGGEST_OK va ikkinchisidan kamida 0.05 ustun."""
    if not cands or cands[0]["score"] < SUGGEST_OK:
        return None
    if len(cands) > 1 and cands[0]["score"] - cands[1]["score"] < 0.05:
        return None
    return cands[0]


_AUTO_NOTES: list[str] = []


def take_auto_notes() -> list[str]:
    """Oxirgi zakazda bot o'zi bog'lagan artikullar (natija xabarida ko'rsatish uchun) — o'qilgach tozalanadi."""
    out = list(_AUTO_NOTES)
    _AUTO_NOTES.clear()
    return out


async def auto_link(item: ChainItem, refresh: bool = False) -> dict | None:
    """Ishonchli o'xshash (best) bo'lsa — artikulni bog'laydi, «avto» deb belgilaydi va katalog qatorini qaytaradi."""
    if refresh:
        await catalog(refresh=True)
    top = best(await candidates(item))
    if not top:
        return None
    art = item.sku.strip()
    set_product(art, top["id"], top["name"], item.name)
    database.vil_meta_set(f"makro_auto:{art}", str(top["score"]))
    _AUTO_NOTES.append(f"{art} {item.name} → {top['name']} ({round(top['score'] * 100)}%)")
    logger.info("Makro artikuli o'zi bog'landi: %s %s -> %s (%.2f)", art, item.name, top["name"], top["score"])
    return top


def remember(order: ChainOrder) -> None:
    """Makro faylidan kelgan har bir artikul va filial bot bazasida saqlanadi (keyin Mini App'da ko'rinadi, o'zi bog'lanadi)."""
    for it in order.items:
        art = it.sku.strip()
        if art and it.name and database.vil_meta_get(f"makro_known:{art}") != it.name:
            database.vil_meta_set(f"makro_known:{art}", it.name[:200])
    code = store_code(order.store)
    if code and not database.vil_meta_get(f"makro_seen_store:{code}"):
        database.vil_meta_set(f"makro_seen_store:{code}", order.store[:100])


def known_articles() -> dict[str, str]:
    """Bot biladigan hamma Makro artikullari {artikul: Makro nomi}: oldingi fayllardan (SEED) + keyin kelganlari."""
    out = dict(SEED_ARTICLES)
    pre = "makro_known:"
    out.update({k[len(pre):]: v for k, v in database.vil_meta_prefixed(pre).items()})
    return out


async def auto_link_pending(refresh: bool = True) -> list[str]:
    """Bog'lanmagan ma'lum artikullarni katalogdan (yangi qo'shilgan mahsulotlar ham) qayta qidiradi; ishonchlisini bog'laydi."""
    if refresh:
        await catalog(refresh=True)
    done = []
    for it in unmapped_items():
        if await auto_link(it):
            done.append(it.sku)
    take_auto_notes()
    return done


async def resolve_product(item: ChainItem) -> dict | None:
    """Tasdiqlangan/eslab qolingan moslik (chain_products «makro:<artikul>») -> MoySklad'da artikuli/kodi Makro artikuliga teng
    YAGONA mahsulot -> katalogdan ishonchli o'xshashi (auto_link, «avto» belgisi bilan). Bo'lmasa None (siz tanlaysiz)."""
    key = PRODUCT_PREFIX + item.sku.strip()
    saved = database.chain_product_get(key)
    if saved:
        try:
            return await api._request("GET", f"/entity/product/{saved['product_id']}")
        except api.MoySkladNotFound:
            database.chain_product_delete(key)
    art = item.sku.strip()
    if art:
        try:
            rows = (await api._request("GET", "/entity/product", params={"search": art, "limit": 10})).get("rows", [])
        except api.MoySkladNotFound:
            rows = []
        hit = [r for r in rows if art in (str(r.get("article") or ""), str(r.get("code") or ""))]
        if len(hit) == 1:
            database.chain_product_set(key, api.entity_id(hit[0]), hit[0].get("name") or "")
            return hit[0]
    top = await auto_link(item)
    if top is None:
        top = await auto_link(item, refresh=True)               # MoySklad'ga yangi mahsulot qo'shilgan bo'lishi mumkin
    if top is None:
        return None
    try:
        return await api._request("GET", f"/entity/product/{top['id']}")
    except api.MoySkladNotFound:
        database.chain_product_delete(key)
        return None


_PER_BOX = re.compile(r"(\d+)\s*[-xх×]?\s*(?:шт|sht|dona|ta)\b", re.I)


async def unit_ratio(product: dict) -> float | None:
    """Makro miqdori DONA (ШТ). MoySklad'da mahsulot korobka/blok hisobida bo'lsa — 1 korobkadagi dona soni: nomidagi «(12-шт)»,
    so'ng /quti bilan o'rgatilgani. Oddiy dona mahsulot — 1. Korobka, lekin soni noma'lum — None (otgruzka qilinmaydi)."""
    import abarot
    from comment_ai import _is_box_uom
    href = ((product.get("uom") or {}).get("meta") or {}).get("href", "")
    uom = (await abarot._uoms()).get(href.rsplit("/", 1)[-1], "") if href else ""
    if not _is_box_uom(uom):
        return 1.0
    m = _PER_BOX.search(product.get("name") or "")
    if m and int(m.group(1)) > 0:
        return float(m.group(1))
    return database.box_size_get(product.get("id") or api.entity_id(product))


def is_off(art: str) -> bool:
    """Nofaol (vaqtincha bizda yo'q) artikul: Makro buyurtma qilsa otgruzkaga qo'shilmaydi. MoySklad'ga tegilmaydi."""
    return database.vil_meta_get(f"makro_off:{art.strip()}") == "1"


def set_off(art: str, off: bool) -> None:
    database.vil_meta_set(f"makro_off:{art.strip()}", "1" if off else "")


def delivery_no(order: ChainOrder) -> str:
    """Makro «Номер поставки» (zakaz izohidan): otgruzka izohiga faqat shu yoziladi."""
    m = re.search(r"поставка\s+(\S+)", order.note or "")
    return m.group(1) if m else ""


def set_product(art: str, product_id: str, product_name: str, makro_name: str = "") -> None:
    database.chain_product_set(PRODUCT_PREFIX + art.strip(), product_id, product_name)
    if database.vil_meta_get(f"makro_auto:{art.strip()}"):
        database.vil_meta_set(f"makro_auto:{art.strip()}", "")          # siz tanladingiz — endi «avto» emas
    if makro_name:
        database.vil_meta_set(f"makro_name:{art.strip()}", makro_name[:200])


def products() -> list[dict]:
    """[{art, product_id, product_name, makro_name}]"""
    out = []
    for r in database.chain_product_prefixed(PRODUCT_PREFIX):
        art = r["code"][len(PRODUCT_PREFIX):]
        out.append({"art": art, "product_id": r["product_id"], "product_name": r["product_name"] or "",
                    "makro_name": database.vil_meta_get(f"makro_name:{art}") or "", "off": is_off(art)})
    return out


def delete(key: str) -> str | None:
    """«M006» -> filial bog'lanishini, «1000121914» -> mahsulot mosligini o'chiradi. Nima o'chganini qaytaradi."""
    k = key.strip()
    code = store_code(k)
    if code and re.fullmatch(r"[A-Za-zА-Яа-я]{1,3}\s*\d{1,4}", k):
        return f"filial {code}" if database.chain_store_delete(STORE_PREFIX + code) else None
    if database.chain_product_get(PRODUCT_PREFIX + k):
        database.chain_product_delete(PRODUCT_PREFIX + k)
        return f"artikul {k}"
    f = fold(store_title(k))
    if f and database.chain_store_delete(STORE_PREFIX + NAME_TAG + f):
        return f"filial nomi {k}"
    return None


# ----------------------------------------------------------------------
# Kutayotgan zakazlardan: bog'lanmagan filial va mahsulotlar
# ----------------------------------------------------------------------
def _open_makro_orders() -> list[ChainOrder]:
    import chain_orders
    out = []
    for row in database.chain_orders_list(chain_orders.RETRYABLE, limit=200):
        if not row.get("payload"):
            continue
        try:
            o = chain_orders.order_from_payload(row["payload"])
        except Exception:
            continue
        if is_makro(o):
            out.append(o)
    return out


def unmapped_items(orders: list[ChainOrder] | None = None) -> list[ChainItem]:
    """Tasdiqlanmagan artikullar (har biri bir marta): kutayotgan Makro zakazlaridagilar, so'ng ma'lum artikullar ro'yxatidagilar
    (SEED_ARTICLES — oldingi Makro fayllaridan; orders berilsa — faqat o'shalar)."""
    seen: dict[str, ChainItem] = {}
    for o in _open_makro_orders() if orders is None else orders:
        for it in o.items:
            art = it.sku.strip()
            if art and art not in seen and not database.chain_product_get(PRODUCT_PREFIX + art):
                seen[art] = it
    if orders is None:
        for art, name in known_articles().items():
            if art not in seen and not database.chain_product_get(PRODUCT_PREFIX + art):
                seen[art] = ChainItem(sku=art, name=name, unit="ШТ", qty=0, file_price=0, barcode="")
    return list(seen.values())


def unmapped_stores(orders: list[ChainOrder] | None = None) -> list[str]:
    """Kutayotgan Makro zakazlaridagi bog'lanmagan filiallar: [«M063 ЭКОПАРК», ...]."""
    out: dict[str, str] = {}
    for o in _open_makro_orders() if orders is None else orders:
        code = store_code(o.store)
        title = fold(o.store[len(code):] if code else o.store)
        if code and code not in out and not database.chain_store_get(STORE_PREFIX + code) \
                and not (title and database.chain_store_get(STORE_PREFIX + NAME_TAG + title)):
            out[code] = o.store
    return list(out.values())


def item_by_art(art: str) -> ChainItem | None:
    for o in _open_makro_orders():
        for it in o.items:
            if it.sku.strip() == art:
                return it
    name = known_articles().get(art)
    if name:
        return ChainItem(sku=art, name=name, unit="ШТ", qty=0, file_price=0, barcode="")
    return None


async def find_product_by_name(text: str) -> list[dict]:
    """/makro_mahsulot uchun: aniq nom (registrsiz) -> o'sha; aks holda nomida shu so'zlar bor mahsulotlar (8 tagacha)."""
    cat = await catalog()
    t = " ".join(text.lower().replace("ё", "е").split())
    exact = [p for p in cat if " ".join(p["name"].lower().replace("ё", "е").split()) == t]
    if exact:
        return exact
    parts = t.split()
    return [p for p in cat if all(w in p["name"].lower().replace("ё", "е") for w in parts)][:8]


def org_keywords() -> list[str]:
    return [k.lower() for k in config.MAKRO_ORG_KEYWORDS]


# ----------------------------------------------------------------------
# Oldingi Makro fayllaridan ma'lum filiallar va artikullar (2026-yil iyul–dekabr): bot birinchi ishga tushganda o'zi o'rganadi
# ----------------------------------------------------------------------
SEED_VERSION = "2026-12-22b"        # o'zgarsa bot yonganda seed() yana bir marta ishlaydi (faqat bo'sh joylarni to'ldiradi)
SEED_STORES = {          # Excel kodi -> MoySklad kontragenti (aniq nom)
    "M006": "Макро - Глинка",
    "M007": "Макро - Чиланзар",
    "M059": "Макро - Экопарк",
    "M061": "Макро - Ташсельмаш",
    "M095": "Макро - Оксорой урбан",          # Excel: «ОКСАРОЙ УРБАН»
    "M146": "Макро - Юнус Обод",              # Excel: «ЮНУСОБОД 9КВ»
    "M148": "Макро - Олмалик",
    "WT03": "Макро - Водий",                  # eski shakl: «WT03 Долина» (Долина = Vodiy) — taxmin, tekshiring
}
SEED_ARTICLES = {        # Makro artikuli -> Makro nomi (MoySklad mahsuloti bot katalogidan o'xshashi bo'yicha topiladi)
    "1000121906": "MOROJ.ESKIMO SHOKOLAD 50GR",
    "1000121907": "MOROJ.ESKIMO MANGO 50GR",
    "1000121908": "MOROJ.SHERBET KAKOS 38GR",
    "1000121909": "MOROJ.SHERBET MANGO 400GR",
    "1000121913": "MOROJ.DUBAI VISTASHKA MONDO 110GR",
    "1000121914": "MOROJ.ICE CREAM YAGODA 120ML",
    "1000121915": "MOROJ.ICE CREAM SHOKOLAD 120ML",
    "1000121916": "MOROJ.ICE CREAM KLUBNICHNIY 120ML",
    "1000121917": "MOROJ.ICE CREAM BANANOVIY 120ML",
    "1000121926": "MOROJ.ESKIMO MARAKUYA 50GR",
    "1000121927": "MOROJ.ESKIMO O'RMON MEVALARI 50GR",
    "1000121928": "MOROJ.ICE CREAM MARAKUYALI 120ML",
    "1000121929": "MOROJ.BON BON KARTON KLUBNIKA 80GR",
    "1000121930": "MOROJ.BON BON KARTON KIVI 80GR",
    "1000121931": "MOROJ.BON BON KARTON BANAN 80GR",
    "1000121932": "MOROJ.CONO SORBET FANTA CALIPPO 80GR",
    "1000121933": "MOROJ.CONO SORBET MARAKUYA CALIPPO 80GR",
    "1000121934": "MOROJ.CONO SORBET MANGO CALIPPO 80GR",
    "1000121935": "MOROJ.CONO SORBET COCA COLA CALIPPO 80GR",
    "1000121936": "MOROJ.CONO BON FISTASHKA 200GR",
    "1000121937": "MOROJ.CONO BON FERERO ROSHE 200GR",
    "1000121938": "MOROJ.CONO BON KLUBNIKA 200GR",
    "1000121939": "MOROJ.CONO BON BAUNTI 200GR",
    "1000121940": "MOROJ.CONO BON BANAN 200GR",
    "1000121941": "MOROJ.CONO KFC QAYMOQLI 200GR",
    "1000121942": "MOROJ.CONO KFC KLUBNIKA 200GR",
    "1000121943": "MOROJ.CONO KFC BANAN 200GR",
    "1000121944": "MOROJ.DUBAI CONO PISTACHIO 50GR",
    "1000121945": "MOROJ.CONO FRUIT POP 150GR",
}


def auto_score(art: str) -> float | None:
    """Bot o'zi (ishonchli taklif bo'yicha) bog'lagan artikulning o'xshashlik bali; siz tasdiqlagan/o'zgartirgan bo'lsa None."""
    v = database.vil_meta_get(f"makro_auto:{art}")
    try:
        return float(v) if v else None
    except ValueError:
        return None


async def seed(force: bool = False) -> dict:
    """Ma'lum filial kodlari va artikullarni o'rgatadi — faqat hali BO'SH bo'lganlarini (siz o'rgatgani o'zgarmaydi).
    Artikul: katalogdan ishonchli taklif (best) topilsa bog'lanadi va «avto» deb belgilanadi; topilmasa Mini App'da taklif bilan
    tasdiqlashga qoladi. Bir marta ishlaydi (SEED_VERSION); force=True — qayta. -> hisobot."""
    if not force and database.vil_meta_get("makro_seed") == SEED_VERSION:
        return {"skipped": True}
    rep: dict = {"stores": [], "stores_missing": [], "auto": [], "ask": [], "kept": []}
    agents = {a["name"].strip().lower(): a for a in await makro_agents()}
    for code, name in SEED_STORES.items():
        if database.chain_store_get(STORE_PREFIX + code):
            continue
        a = agents.get(name.lower())
        if a:
            set_store(code, a["id"], a["name"])
            rep["stores"].append(f"{code} -> {a['name']}")
        else:
            rep["stores_missing"].append(f"{code} -> {name}")
    await catalog(refresh=True)
    for art, name in known_articles().items():
        saved = database.chain_product_get(PRODUCT_PREFIX + art)
        if saved:
            rep["kept"].append(f"{art} {name} -> {saved['product_name']}")
            continue
        item = ChainItem(sku=art, name=name, unit="ШТ", qty=0, file_price=0, barcode="")
        cands = await candidates(item)
        top = best(cands)
        if top:
            set_product(art, top["id"], top["name"], name)
            database.vil_meta_set(f"makro_auto:{art}", str(top["score"]))
            rep["auto"].append(f"{art} {name} -> {top['name']} ({round(top['score'] * 100)}%)")
        else:
            hint = f"{cands[0]['name']} ({round(cands[0]['score'] * 100)}%)" if cands else "o'xshashi yo'q"
            rep["ask"].append(f"{art} {name} -> ? ehtimol: {hint}")
    database.vil_meta_set("makro_seed", SEED_VERSION)
    return rep


SYNC_EVERY = 6 * 3600                 # MoySklad katalogini qayta o'qib, bog'lanmagan artikullarni qidirish oralig'i (soniya)


async def seed_on_start(delay: float = 30) -> None:
    """Bot yonganda (fon vazifasi): bir marta seed(), so'ng har SYNC_EVERY da MoySklad'ga yangi qo'shilgan mahsulotlar orasidan
    bog'lanmagan Makro artikullarini qidiradi (auto_link_pending). Xato bo'lsa — keyingi safar qayta urinadi."""
    import asyncio
    await asyncio.sleep(delay)
    try:
        rep = await seed()
        if not rep.get("skipped"):
            logger.info("Makro o'rgatildi: filial %d, avto artikul %d, tasdiqlash kerak %d",
                        len(rep["stores"]), len(rep["auto"]), len(rep["ask"]))
    except Exception:
        logger.exception("Makro seed bajarilmadi (keyingi yonishda qayta urinadi)")
    while True:
        await asyncio.sleep(SYNC_EVERY)
        try:
            done = await auto_link_pending()
            if done:
                logger.info("Makro: yangi mahsulotlar bilan %d ta artikul o'zi bog'landi", len(done))
        except Exception:
            logger.exception("Makro: katalogni qayta o'qib bo'lmadi")


if __name__ == "__main__":                      # telefonda: python3 makro_orders.py  -> hisobot (o'rgatadi, qayta ishga tushirsa ham xavfsiz)
    import asyncio

    async def _main() -> None:
        database.init_db()
        try:
            rep = await seed(force=True)
        finally:
            await api.close_session()
        for k, title in (("stores", "Filiallar bog'landi"), ("stores_missing", "MoySklad'da topilmagan kontragentlar"),
                         ("auto", "Artikullar avtomatik bog'landi (tekshirib qo'ying)"), ("ask", "Tasdiqlash kerak (Mini App > Makro)"),
                         ("kept", "Avval o'rgatilgan (o'zgarmadi)")):
            print(f"\n== {title}: {len(rep.get(k, []))}")
            for line in rep.get(k, []):
                print("  " + line)

    asyncio.run(_main())
