"""chain_orders.py — zanjir (masalan «Теген») do'konlaridan keladigan Excel zakazlarni avtomatik rasmiylashtirish.

Oqim (admin chatga .xls/.xlsx yuboradi):
  1. fayl o'qiladi (parse): zakaz raqami, do'kon, yetkazish sanasi, mahsulotlar (shtrixkod, soni);
  2. do'kon -> MoySklad kontragenti topiladi, yo'q bo'lsa YARATILADI («Компания + Название магазина»);
  3. NARXLAR faqat MoySklad'dagi kontragentning narx turidan olinadi (faylning «Цена закупки» ustuni e'tiborga olinmaydi).
     Kontragent yangi bo'lsa yoki narx turi/narxlar yo'q bo'lsa — zakaz OCHILMAYDI, nima yetishmasligi aytiladi;
     admin narxlarni sozlagach «🔁 Qayta urinish» bosadi (faylni qayta yuborish shart emas);
  4. Feed Up kabi zakaz pokupatelyasiz to'g'ridan-to'g'ri OTGRUZKA yaratiladi (tashkilot qoidasi, Green life ombori;
     holat «Договор», «Тип оплаты» — «Перечисление»: config.CHAIN_DEMAND_STATE / CHAIN_PAYMENT).
     Avval ochilib, otgruzkasi chiqmay qolgan eski zakazlar esa avvalgidek zakaz orqali otgruzka qilinadi.
     CHAIN_AUTO_SHIP=0 — faqat zakaz pokupatelya ochiladi (eski tartib), otgruzka qo'lda.

Bu modul aiogram'ga bog'liq emas (testlash oson); Telegram qismi handlers/chain.py da.
"""
import asyncio
import html
import io
import json
import logging
import re
from dataclasses import asdict, dataclass, field

import autoship
import config
import database
import moysklad_api as api

logger = logging.getLogger(__name__)

XLS_MAGIC = b"\xd0\xcf\x11\xe0"
XLSX_MAGIC = b"PK"

# Holatlar (database.chain_orders.status)
SHIPPED, ORDERED, NEED_PRICES, NEED_PRODUCTS, ERROR, DUPLICATE, NEED_STORE = (
    "shipped", "ordered", "need_prices", "need_products", "error", "duplicate", "need_store")
RETRYABLE = (NEED_PRICES, NEED_PRODUCTS, NEED_STORE, ORDERED, ERROR)


class ChainParseError(Exception):
    """Fayl zanjir zakazi formatida emas yoki o'qib bo'lmadi."""


class ChainError(Exception):
    """Zakazni rasmiylashtirib bo'lmaydi (masalan, bir nechta mos kontragent)."""


@dataclass
class ChainItem:
    sku: str
    name: str
    unit: str
    qty: float
    file_price: float
    barcode: str


@dataclass
class ChainOrder:
    order_no: str
    order_date: str = ""
    supplier: str = ""
    delivery_date: str = ""
    company: str = ""
    store: str = ""
    address: str = ""
    manager: str = ""
    note: str = ""
    items: list[ChainItem] = field(default_factory=list)


@dataclass
class Result:
    status: str
    order_no: str
    store: str = ""
    counterparty: str = ""
    created_cp: bool = False
    price_type: str = ""
    ms_order: str = ""
    demand: str = ""
    total: float = 0.0
    lines: list[dict] = field(default_factory=list)          # {name, qty, price, sum}
    missing_products: list[str] = field(default_factory=list)
    missing_prices: list[str] = field(default_factory=list)
    error: str = ""
    notes: list[str] = field(default_factory=list)
    makro: bool = False                                       # Makro zakazi (makro_orders): filial/artikul moslash tugmalari


# ----------------------------------------------------------------------
# Excel o'qish
# ----------------------------------------------------------------------
def read_rows(data: bytes) -> list[list]:
    """Birinchi varaq qatorlari. .xlsx — openpyxl, eski .xls — xlrd (requirements.txt da)."""
    if data[:2] == XLSX_MAGIC:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    if data[:4] == XLS_MAGIC:
        try:
            import xlrd
        except ImportError as e:                       # pragma: no cover - requirements.txt da bor
            raise ChainParseError("Eski .xls o'qish uchun 'xlrd' kutubxonasi kerak (pip install xlrd).") from e
        try:
            sheet = xlrd.open_workbook(file_contents=data).sheet_by_index(0)
        except Exception as e:
            raise ChainParseError(f"Excel faylni ochib bo'lmadi: {e}") from e
        return [sheet.row_values(i) for i in range(sheet.nrows)]
    raise ChainParseError("Bu Excel (.xls / .xlsx) fayl emas.")


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _num(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def _qty(x: float) -> float | int:
    return int(x) if float(x).is_integer() else x


def _date(v: str) -> str:
    m = re.search(r"(\d{4})[.\-/](\d{2})[.\-/](\d{2})", v or "")
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ""


_META = {"поставщик": "supplier", "дата поставки": "delivery", "компания": "company",
         "название магазина": "store", "адрес склада": "address", "менеджер": "manager", "примечание": "note"}


def parse(data: bytes) -> ChainOrder:
    """Zanjir Excel zakazini o'qiydi. Format: sarlavha «Заказ № … от …», kalit-qiymat qatorlari, so'ng jadval
    (#, SKU, Название SKU, Ед.измерения, Количество, Цена закупки, Сумма, Штрихкод)."""
    rows = read_rows(data)
    order_no = order_date = ""
    meta: dict[str, str] = {}
    cols: dict[str, int] = {}
    items: list[ChainItem] = []
    for i, raw in enumerate(rows):
        cells = [_s(c) for c in raw]
        filled = [c for c in cells if c]
        if not filled:
            continue
        low = [c.lower() for c in cells]
        if not cols:
            if "sku" in low and any("количество" in c for c in low):
                for j, c in enumerate(low):
                    if c == "sku":
                        cols["sku"] = j
                    elif "название" in c:
                        cols["name"] = j
                    elif c.startswith("ед"):
                        cols["unit"] = j
                    elif "количество" in c:
                        cols["qty"] = j
                    elif "цена" in c:
                        cols["price"] = j
                    elif "штрих" in c:
                        cols["barcode"] = j
                if "qty" not in cols or ("name" not in cols and "sku" not in cols):
                    raise ChainParseError("Jadval sarlavhasi to'liq emas (SKU / Название / Количество kerak).")
                continue
            m = re.search(r"заказ\s*№\s*(\d+)", " ".join(filled), re.I)
            if m:
                order_no = m.group(1)
                order_date = _date(" ".join(filled))
                continue
            key = filled[0].lower()
            if key in _META and len(filled) > 1:
                meta[_META[key]] = filled[1]
            continue
        # jadval qatorlari
        def cell(name: str) -> str:
            j = cols.get(name)
            return cells[j] if j is not None and j < len(cells) else ""
        name, sku = cell("name"), cell("sku")
        if not name and not sku:
            continue                                   # «Итого» qatori
        qty = _num(raw[cols["qty"]] if cols["qty"] < len(raw) else None)
        if qty is None or qty <= 0:
            raise ChainParseError(f"{i + 1}-qator: «{name or sku}» miqdori noto'g'ri.")
        bc = cell("barcode")
        items.append(ChainItem(sku=sku, name=name or sku, unit=cell("unit") or "шт", qty=_qty(qty),
                               file_price=_num(raw[cols["price"]]) or 0 if "price" in cols and cols["price"] < len(raw) else 0,
                               barcode=bc))
    if not order_no:
        raise ChainParseError("Zakaz raqami topilmadi (sarlavha «Заказ № …» bo'lishi kerak).")
    if not meta.get("store"):
        raise ChainParseError("«Название магазина» topilmadi.")
    if not items:
        raise ChainParseError("Zakazda mahsulot qatorlari yo'q.")
    return ChainOrder(order_no=order_no, order_date=order_date, supplier=meta.get("supplier", ""),
                      delivery_date=_date(meta.get("delivery", "")), company=meta.get("company", ""),
                      store=meta["store"], address=meta.get("address", ""), manager=meta.get("manager", ""),
                      note=meta.get("note", ""), items=items)


def order_from_payload(payload: str) -> ChainOrder:
    d = json.loads(payload)
    d["items"] = [ChainItem(**it) for it in d.get("items", [])]
    return ChainOrder(**d)


def parse_any(data: bytes) -> list[ChainOrder]:
    """Fayldagi zakazlar: Makro (bir faylda bir nechta filial) yoki oddiy zanjir shabloni (bitta zakaz)."""
    import makro_orders
    try:
        rows = read_rows(data)
    except ChainParseError:
        raise
    except Exception as e:
        raise ChainParseError(f"Excel faylni ochib bo'lmadi: {e}") from e
    if makro_orders.find_header(rows):
        return makro_orders.parse(data)
    return [parse(data)]


# ----------------------------------------------------------------------
# Nomlar va moslashtirish
# ----------------------------------------------------------------------
def norm(s: str | None) -> str:
    return re.sub(r"[^\w]+", " ", (s or "").lower().replace("ё", "е")).strip()


def store_key(company: str, store: str) -> str:
    return f"{norm(company)}|{norm(store)}"


def counterparty_name(order: ChainOrder) -> str:
    return f"{order.company} {order.store}".strip()


_locks: dict[str, asyncio.Lock] = {}
_prod_cache: dict[str, dict] = {}


def clear_cache() -> None:
    _prod_cache.clear()
    _locks.clear()


def _lock(key: str) -> asyncio.Lock:
    return _locks.setdefault(key, asyncio.Lock())


def store_number(store: str) -> str:
    """Do'kon nomi boshidagi raqam: «28 Чирчик…» / «Т17 Гринвич» / «09 Саракулька» -> «28» / «17» / «9». Raqam bo'lmasa ''."""
    m = re.match(r"\s*[TТtт]?\s*0*(\d{1,4})(?!\d)", store or "")
    return m.group(1) if m else ""


async def _find_by_store_number(order: ChainOrder) -> list[dict]:
    """MoySklad'da do'kon raqami bo'yicha kontragentlar: «T28 ТЕГЕН ВЕСНА» ← Excel'dagi «28 Чирчик микрорайон-1».
    Mos: nom «Т<raqam>» bilan boshlanadi, YOKI kompaniya nomi bor va raqam alohida so'z sifatida keladi."""
    num = store_number(order.store)
    if not num:
        return []
    company_n = norm(order.company)
    seen: dict[str, dict] = {}
    for q in (f"Т{num}", f"T{num}"):                       # kirill va lotin «T»
        for r in await api.search_counterparty(q, limit=50):
            seen.setdefault(api.entity_id(r), r)
    t_pat = re.compile(rf"^[tт]\s?0*{num}(?!\d)")
    n_pat = re.compile(rf"(^| )0*{num}( |$)")
    out = []
    for r in seen.values():
        nm = norm(r.get("name"))
        if t_pat.search(nm) or (company_n and company_n in nm and n_pat.search(nm)):
            out.append(r)
    pref = [r for r in out if company_n and company_n in norm(r.get("name"))]
    return pref or out


async def resolve_counterparty(order: ChainOrder) -> dict:
    """{id, name, created, price_type}. Tartib: eslab qolingan moslik -> MoySklad qidiruvi -> yangi yaratish."""
    key = store_key(order.company, order.store)
    saved = database.chain_store_get(key)
    if saved:
        try:
            row = await api._request("GET", f"/entity/counterparty/{saved['agent_id']}")
            return {"id": saved["agent_id"], "name": row.get("name") or saved["agent_name"], "created": False,
                    "price_type": (row.get("priceType") or {}).get("name") or ""}
        except api.MoySkladNotFound:
            logger.info("Kontragent %s o'chirilgan, qayta qidiriladi", saved["agent_id"])
    by_num = await _find_by_store_number(order)               # avval do'kon raqami («28» ↔ «T28 ТЕГЕН …»)
    if len(by_num) > 1:
        names = ", ".join(r.get("name", "?") for r in by_num[:5])
        raise ChainError(f"«{order.store}» (№{store_number(order.store)}) uchun bir nechta kontragent topildi: {names}. "
                         f"Keraklisining nomini o'zgartiring yoki ortiqchasini o'chiring.")
    if by_num:
        row = by_num[0]
        agent_id = api.entity_id(row)
        full = await api._request("GET", f"/entity/counterparty/{agent_id}")
        database.chain_store_set(key, agent_id, row.get("name", ""))
        return {"id": agent_id, "name": row.get("name", ""), "created": False,
                "price_type": (full.get("priceType") or {}).get("name") or ""}
    store_n, company_n = norm(order.store), norm(order.company)
    rows = await api.search_counterparty(order.store, limit=20)
    pat = re.compile(rf"(^| ){re.escape(store_n)}( |$)")
    cands = [r for r in rows if store_n and pat.search(norm(r.get("name")))]
    pref = [r for r in cands if company_n and company_n in norm(r.get("name"))]
    pick_from = pref or cands
    if len(pick_from) > 1:
        names = ", ".join(r.get("name", "?") for r in pick_from[:5])
        raise ChainError(f"«{order.store}» uchun bir nechta kontragent topildi: {names}. "
                         f"Keraklisining nomini o'zgartiring yoki ortiqchasini o'chiring.")
    if pick_from:
        row = pick_from[0]
        agent_id = api.entity_id(row)
        full = await api._request("GET", f"/entity/counterparty/{agent_id}")
        database.chain_store_set(key, agent_id, row.get("name", ""))
        return {"id": agent_id, "name": row.get("name", ""), "created": False,
                "price_type": (full.get("priceType") or {}).get("name") or ""}
    created = await api.create_counterparty(counterparty_name(order))
    agent_id = api.entity_id(created)
    database.chain_store_set(key, agent_id, created.get("name") or counterparty_name(order))
    logger.info("Zanjir kontragenti yaratildi: %s", counterparty_name(order))
    return {"id": agent_id, "name": created.get("name") or counterparty_name(order), "created": True, "price_type": ""}


def _barcode_match(rows: list[dict], bc: str) -> dict | None:
    for r in rows:
        for b in r.get("barcodes") or []:
            if bc in {str(v) for v in b.values()}:
                return r
    return None


async def _search_products_safe(**params) -> list[dict]:
    """Mahsulot qidiruvi; filtr/qidiruv xatosi butun zakazni to'xtatmasin (keyingi usulga o'tiladi). 429 ni api._request o'zi kutadi."""
    try:
        data = await api._request("GET", "/entity/product", params={"limit": 5, **params})
        return data.get("rows", [])
    except api.MoySkladNotFound:
        return []


_UNITS = {"гр", "г", "кг", "мл", "л", "шт", "литр", "gr", "kg", "ml"}


def name_matches(excel_name: str, ms_name: str) -> bool:
    """Zanjir nomi MoySklad nomi bilan bir xilmi? Harf registri, nuqta, ostki chiziq farqsiz; bitta farq ruxsat:
    ikkala nomning FAQAT birinchi so'zi (brend, masalan «UNIGEL») ortiqcha bo'lishi mumkin.
    «UNIGEL ПТИЧЬЕ МОЛОКО БАНАН 160 ГР.» == «Птичье молоко Банан 160 гр.»; «…КЛУБНИЧНЫЙ…» != «…БАНАН…»."""
    e, m = norm(excel_name).split(), norm(ms_name).split()
    if not e or not m:
        return False
    se, sm = set(e), set(m)
    extra_e, extra_m = se - sm, sm - se
    if not extra_e and not extra_m:
        return True
    if not extra_m and extra_e <= {e[0]}:
        return True
    return not extra_e and extra_m <= {m[0]}


def _name_queries(name: str) -> list[str]:
    """MoySklad qidiruvi uchun variantlar: to'liq nom, brendsiz, brendsiz va og'irliksiz («птичье молоко банан»)."""
    toks = name.split()
    brandless = toks[1:]
    core = [t for t in brandless if norm(t) not in _UNITS and not re.search(r"\d", t)]
    out = [name, name.rstrip(". "), " ".join(brandless), " ".join(core)]
    return [q for q in dict.fromkeys(q.strip() for q in out) if len(q) >= 3]


async def _by_name(name: str) -> dict | None:
    found: dict[str, dict] = {}
    for q in _name_queries(name):
        for r in await _search_products_safe(search=q, limit=30):
            if name_matches(name, r.get("name") or ""):
                found.setdefault(api.entity_id(r), r)
        if found:
            break
    if len(found) == 1:
        return next(iter(found.values()))
    exact = [r for r in found.values() if norm(r.get("name")) == norm(name)]
    return exact[0] if len(exact) == 1 else None             # bir nechta mos kelsa — taxmin qilmaymiz


async def _remembered(code: str) -> dict | None:
    saved = database.chain_product_get(code)
    if not saved:
        return None
    try:
        return await api._request("GET", f"/entity/product/{saved['product_id']}")
    except api.MoySkladNotFound:
        database.chain_product_delete(code)                      # mahsulot o'chirilgan — qayta qidiriladi
        return None


async def resolve_product(item: ChainItem) -> dict | None:
    """MoySklad mahsuloti. Tartib: 0) avval eslab qolingan moslik, 1) shtrixkod, 2) SKU (kod/artikul), 3) nom
    (brend so'zi farqi hisobga olinmaydi — name_matches). Nom bo'yicha topilsa shtrixkod eslab qolinadi: keyingi zakazlar (boshqa
    filiallar ham) darrov topadi. Topilmasa None."""
    code = item.barcode or item.sku.strip("_ ")
    ck = code or norm(item.name)
    if ck in _prod_cache:
        return _prod_cache[ck]
    row = await _remembered(code) if code else None
    if row is None and item.barcode:
        for params in ({"filter": f"barcode={item.barcode}"}, {"search": item.barcode}):
            rows = await _search_products_safe(**params)
            row = _barcode_match(rows, item.barcode) or (rows[0] if len(rows) == 1 else None)
            if row is not None:
                break
    sku = item.sku.strip("_ ")
    if row is None and sku:
        rows = await _search_products_safe(search=sku)
        row = next((r for r in rows if sku in (str(r.get("code") or ""), str(r.get("article") or ""))), None)
    if row is None:
        row = await _by_name(item.name.strip("_ ").strip())
        if row is not None and code:
            database.chain_product_set(code, api.entity_id(row), row.get("name") or "")
            logger.info("Zanjir mahsuloti nom bo'yicha moslandi: «%s» -> «%s» (%s eslab qolindi)", item.name, row.get("name"), code)
    if row is not None:
        _prod_cache[ck] = row
    return row


def _id_of(meta_href: str) -> str:
    return meta_href.rstrip("/").rsplit("/", 1)[-1].split("?")[0]


# ----------------------------------------------------------------------
# Asosiy oqim
# ----------------------------------------------------------------------
def _save(order: ChainOrder, key: str, res: Result, ms_order_id: str = "") -> None:
    fields = dict(store_key=key, store_name=order.store, status=res.status, ms_order_name=res.ms_order or None,
                  demand_name=res.demand or None, total=res.total,
                  payload=json.dumps(asdict(order), ensure_ascii=False),
                  note=(res.error or "; ".join(res.notes))[:500] or None)
    if ms_order_id:
        fields["ms_order_id"] = ms_order_id
    database.chain_order_save(order.order_no, **fields)


async def import_order(order: ChainOrder, auto_ship: bool | None = None) -> Result:
    """Zakazni rasmiylashtiradi. Hech qachon dublikat zakaz ochmaydi (zakaz raqami bo'yicha)."""
    auto_ship = config.CHAIN_AUTO_SHIP if auto_ship is None else auto_ship
    key = store_key(order.company, order.store)
    res = Result(status=ERROR, order_no=order.order_no, store=order.store)
    # Bir vaqtda ko'p fayl kelsa (16 ta do'kon) — zakazlar navbat bilan ishlanadi, MoySklad limitiga (429) urilmaslik uchun
    async with _lock("__queue__"), _lock(key):
        prev = database.chain_order_get(order.order_no)
        if prev and prev["status"] == SHIPPED:
            res.status, res.demand, res.ms_order = DUPLICATE, prev.get("demand_name") or "", prev.get("ms_order_name") or ""
            res.total = prev.get("total") or 0
            return res
        ms_order_id = (prev or {}).get("ms_order_id") or ""
        try:
            import makro_orders
            res.makro = makro_orders.is_makro(order)
            if res.makro:
                makro_orders.remember(order)                    # yangi artikul/filial bot bazasida saqlanadi
                cp = await makro_orders.resolve_counterparty(order)
                if cp is None:
                    res.status = NEED_STORE
                    res.error = f"Makro filiali «{order.store}» hali MoySklad kontragentiga bog'lanmagan"
                    return res
            else:
                cp = await resolve_counterparty(order)
            res.counterparty, res.created_cp, res.price_type = cp["name"], cp["created"], cp["price_type"]
            if not ms_order_id:
                if cp["created"]:
                    res.status = NEED_PRICES
                    res.error = "yangi kontragent yaratildi — narx turini sozlang"
                    return res
                if not cp["price_type"]:
                    res.status = NEED_PRICES
                    res.error = "kontragentga narx turi (Тип цен) belgilanmagan"
                    return res
                priced = await _price_items(order, cp["price_type"], res)
                if priced is None:
                    return res
                if auto_ship:                           # Feed Up kabi: zakaz pokupatelyasiz, to'g'ridan-to'g'ri otgruzka
                    await _create_demand(order, cp, priced, res)
                    return res
                ms_order_id = await _create_order(order, cp, priced, res)
            else:                                       # zakaz avval ochilgan (otgruzka chiqmagan) — faqat otgruzka
                res.ms_order = (prev or {}).get("ms_order_name") or ""
                res.total = (prev or {}).get("total") or 0
            await _ship(order, ms_order_id, res, auto_ship)
        except (ChainError, autoship.ShippingError, api.MoySkladError) as e:
            res.status = ORDERED if ms_order_id else ERROR
            res.error = str(e)
            logger.warning("Zanjir zakazi %s: %s", order.order_no, e)
        except Exception as e:                          # kutilmagan — baribir holatni saqlaymiz
            res.status = ORDERED if ms_order_id else ERROR
            res.error = f"Kutilmagan xato: {e}"
            logger.exception("Zanjir zakazi %s", order.order_no)
        finally:
            _save(order, key, res, ms_order_id)
    return res


async def _price_items(order: ChainOrder, price_type: str, res: Result) -> list[dict] | None:
    """Mahsulotlar va kontragent narx turi bo'yicha narxlar. Muammo bo'lsa res to'ldirilib None qaytadi."""
    import makro_orders
    makro = makro_orders.is_makro(order)
    priced, no_prod, no_price = [], [], []
    for it in order.items:
        if makro and makro_orders.is_off(it.sku):         # «Nofaol» — vaqtincha bizda yo'q: otgruzkaga qo'shilmaydi
            res.notes.append(f"⛔ bizda yo'q (nofaol), qo'shilmadi: {it.name} — {_n(it.qty)} dona")
            continue
        prod = await (makro_orders.resolve_product(it) if makro else resolve_product(it))
        if makro:
            res.notes += [f"🤖 bot o'zi bog'ladi: {n}" for n in makro_orders.take_auto_notes()]
        if prod is None:
            no_prod.append(f"{it.name.strip('_ ')} ({it.barcode or it.sku})")
            continue
        price = api.price_for_type(prod, price_type)
        label = prod.get("name") or it.name
        qty = it.qty
        if makro:                                   # Makro — dona; MoySklad'da korobka bo'lsa korobkaga aylantiriladi
            per = await makro_orders.unit_ratio(prod)
            if not per:
                no_prod.append(f"{label}: MoySklad'da korobka hisobida, 1 korobkada nechta dona — noma'lum (/quti bilan o'rgating)")
                continue
            qty = round(it.qty / per, 3)
            qty = int(qty) if float(qty).is_integer() else qty
        if price is None or price <= 0:
            no_price.append(label)
            continue
        priced.append({"product_id": api.entity_id(prod), "quantity": qty, "price": price,
                       "name": label, "qty": qty})
    if no_prod:
        res.status, res.missing_products = NEED_PRODUCTS, no_prod
        res.error = ("Makro artikullari MoySklad mahsulotiga hali bog'lanmagan" if makro
                     else "MoySklad'da topilmagan mahsulotlar bor")
        return None
    if no_price:
        res.status, res.missing_prices = NEED_PRICES, no_price
        res.error = f"«{price_type}» narx turi bo'yicha narx yo'q"
        return None
    if not priced:
        res.status, res.error = ERROR, "zakazdagi hamma mahsulot «Nofaol» — otgruzka yaratilmadi"
        return None
    res.lines = [{"name": p["name"], "qty": p["qty"], "price": p["price"], "sum": p["qty"] * p["price"]} for p in priced]
    res.total = sum(x["sum"] for x in res.lines)
    return priced


async def _org_for(order: ChainOrder, cp: dict) -> dict:
    """Tashkilot: Makro — fayldagi yetkazib beruvchi (OOO VERTUNO, MAKRO_ORG_KEYWORDS); boshqalar — autoship qoidasi."""
    import makro_orders
    if not makro_orders.is_makro(order):
        return await autoship.get_org("airport" if autoship.is_airport(cp["name"]) else "other")
    from draft_store import get_catalog
    orgs = await get_catalog("org")
    kws = makro_orders.org_keywords()
    hit = [o for o in orgs if any(k in (o["name"] or "").lower() for k in kws)]
    if len(hit) != 1:
        raise ChainError(f"Makro uchun tashkilot topilmadi («{'/'.join(kws)}»). Mavjud: {', '.join(o['name'] for o in orgs)}")
    return {"name": hit[0]["name"], **api.make_meta("organization", hit[0]["id"])}


async def _create_order(order: ChainOrder, cp: dict, priced: list[dict], res: Result) -> str:
    org = await _org_for(order, cp)
    store = await autoship.get_store()
    desc = _description(order)
    extra = {"deliveryPlannedMoment": f"{order.delivery_date} 12:00:00"} if order.delivery_date else None
    doc = await api.create_document("customerorder", _id_of(org["meta"]["href"]), _id_of(store["meta"]["href"]),
                                    [{k: p[k] for k in ("product_id", "quantity", "price")} for p in priced],
                                    agent_id=cp["id"], description=desc, extra=extra)
    order_id = doc.get("id") or api.entity_id(doc)
    database.announce_claim(order_id)           # «Yangi zakaz» xabari qaytarilmasin: natijani o'zimiz yozamiz
    res.ms_order = doc.get("name", "")
    res.status = ORDERED
    return order_id


def _description(order: ChainOrder, short: bool = False) -> str:
    """short=True — otgruzka izohi: FAQAT Makro uchun «Номер поставки»; Теген va boshqa Excel otgruzkalariga izoh yozilmaydi
    (foydalanuvchi so'radi, 2026-12-25). Zakaz izohi uzun qoladi («Excel zakaz №» — autoship.is_excel_order shu bo'yicha taniydi)."""
    import makro_orders
    if short:
        return makro_orders.delivery_no(order) if makro_orders.is_makro(order) else ""
    if makro_orders.is_makro(order):
        desc = f"Excel zakaz №{order.order_no} (Makro {order.store})"     # «Excel zakaz №» — autoship.is_excel_order uchun
        if order.order_date:
            desc += f" от {order.order_date}"
        if order.delivery_date:
            desc += f". Yetkazish: {order.delivery_date}"
        if order.note:
            desc += f". {order.note}"
        return desc
    desc = f"Excel zakaz №{order.order_no} ({counterparty_name(order)})"
    if order.delivery_date:
        desc += f". Yetkazish: {order.delivery_date}"
    if order.manager:
        desc += f". Menejer: {order.manager}"
    if order.note:
        desc += f". Izoh: {order.note}"
    return desc


async def _create_demand(order: ChainOrder, cp: dict, priced: list[dict], res: Result) -> None:
    """Zakaz pokupatelya ochmasdan otgruzka (Feed Up kabi): tashkilot qoidasi, Green life ombori,
    holat CHAIN_DEMAND_STATE («Договор»), «Тип оплаты» CHAIN_PAYMENT («Перечисление»), sana — zakaz kuni qoidasi."""
    from datetime import datetime, timedelta
    org = await _org_for(order, cp)
    store = await autoship.get_store()
    state_meta = await autoship.get_demand_state_meta(config.CHAIN_DEMAND_STATE or None)
    payment = await autoship.get_payment_attribute(config.CHAIN_PAYMENT or None)
    body = {
        "organization": {"meta": org["meta"]},
        "agent": api.make_meta("counterparty", cp["id"]),
        "store": {"meta": store["meta"]},
        "positions": api._build_positions([{k: p[k] for k in ("product_id", "quantity", "price")} for p in priced]),
        "applicable": True,
        "state": {"meta": state_meta},
    }
    if desc := _description(order, short=True):              # faqat Makro: «Номер поставки»; Теген — izohsiz
        body["description"] = desc
    if payment:
        body["attributes"] = [payment]
    moment = autoship.business_moment((datetime.utcnow() + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"))
    if moment:
        body["moment"] = moment
    demand = await autoship.post_demand(body)
    res.demand = demand.get("name", "?")
    res.status = SHIPPED


async def _ship(order: ChainOrder, ms_order_id: str, res: Result, auto_ship: bool) -> None:
    if not auto_ship:
        res.status = ORDERED
        res.notes.append("avto-otgruzka o'chirilgan (CHAIN_AUTO_SHIP=0)")
        return
    demand = await autoship.auto_ship_one(ms_order_id)
    if demand is None:
        res.status = ORDERED
        res.notes.append("otgruzka boshqa jarayon tomonidan band qilingan yoki o'tkazib yuborilgan")
        return
    res.demand = demand.get("name", "?")
    res.status = SHIPPED


async def retry(order_no: str, auto_ship: bool | None = None) -> Result | None:
    """Saqlangan zakazni qayta rasmiylashtiradi (narxlar sozlangach). Zakaz topilmasa None."""
    row = database.chain_order_get(order_no)
    if not row or not row.get("payload"):
        return None
    return await import_order(order_from_payload(row["payload"]), auto_ship)


async def retry_all(auto_ship: bool | None = None) -> list[Result]:
    out = []
    for row in database.chain_orders_list(RETRYABLE, limit=100):
        res = await retry(row["order_no"], auto_ship)
        if res:
            out.append(res)
    return out


# ----------------------------------------------------------------------
# ZIP: ko'p faylni bir yuborishda
# ----------------------------------------------------------------------
ZIP_MAX_FILES = 60
ZIP_MAX_FILE_BYTES = 5_000_000
ZIP_MAX_TOTAL_BYTES = 50_000_000


def extract_excel_files(data: bytes) -> tuple[list[tuple[str, bytes]], list[str]]:
    """ZIP ichidagi .xls/.xlsx fayllar [(nom, bayt)] va o'tkazib yuborilganlar haqida izohlar. Papkalar, __MACOSX, ~$ vaqtinchalik
    fayllar va boshqa turdagi fayllar e'tiborsiz; juda katta/ko'p fayl (zip-bomba) rad etiladi."""
    import io
    import zipfile
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ChainParseError("ZIP fayl ochilmadi (buzilgan yoki parol bilan himoyalangan)")
    files, notes, total = [], [], 0
    for info in zf.infolist():
        base = info.filename.rsplit("/", 1)[-1]
        if info.is_dir() or "__MACOSX" in info.filename or base.startswith(("~$", ".")):
            continue
        if not base.lower().endswith((".xls", ".xlsx")):
            notes.append(f"«{base}» — Excel emas, o'tkazib yuborildi")
            continue
        if info.file_size > ZIP_MAX_FILE_BYTES:
            notes.append(f"«{base}» — juda katta ({info.file_size // 1_000_000} MB), o'tkazib yuborildi")
            continue
        total += info.file_size
        if len(files) >= ZIP_MAX_FILES or total > ZIP_MAX_TOTAL_BYTES:
            raise ChainParseError(f"ZIP juda katta: {ZIP_MAX_FILES} tadan ko'p fayl yoki {ZIP_MAX_TOTAL_BYTES // 1_000_000} MB dan ortiq")
        try:
            files.append((base, zf.read(info)))
        except Exception:
            notes.append(f"«{base}» — o'qib bo'lmadi, o'tkazib yuborildi")
    if not files:
        raise ChainParseError("ZIP ichida .xls / .xlsx fayl topilmadi")
    return files, notes


async def import_many(files: list[tuple[str, bytes]], auto_ship: bool | None = None) -> tuple[list[Result], list[str]]:
    """Fayllarni ketma-ket qayta ishlaydi. Qaytaradi: (natijalar, o'qib bo'lmagan fayllar haqida izohlar).
    Bitta fayl xato bersa — qolganlari davom etadi."""
    results, problems, seen = [], [], set()
    for name, data in files:
        try:
            orders = parse_any(data)
        except ChainParseError as e:
            problems.append(f"«{name}» — {e}")
            continue
        for order in orders:
            if order.order_no in seen:
                problems.append(f"«{name}» — №{order.order_no} zakazi ikki marta uchradi, ikkinchisi o'tkazib yuborildi")
                continue
            seen.add(order.order_no)
            try:
                results.append(await import_order(order, auto_ship))
            except Exception as e:                               # kutilmagan xato bitta zakazni to'xtatadi, butun ZIPni emas
                logger.exception("ZIP: %s qayta ishlanmadi", name)
                results.append(Result(status=ERROR, order_no=order.order_no, store=order.store, error=str(e)))
    return results, problems


# ----------------------------------------------------------------------
# Telegram matni
# ----------------------------------------------------------------------
def _n(x) -> str:
    x = float(x or 0)
    return f"{int(x):,}".replace(",", " ") if x.is_integer() else f"{x:,.2f}".replace(",", " ")


def _e(x) -> str:
    return html.escape(str(x or ""))


def format_result(r: Result) -> str:
    head = f"📑 <b>Zakaz №{_e(r.order_no)}</b> — {_e(r.store)}"
    if r.counterparty:
        head += f"\n👤 Kontragent: <b>{_e(r.counterparty)}</b>"
    if r.status == DUPLICATE:
        return (f"{head}\n\n♻️ Bu zakaz avval qayta ishlangan"
                + (f": MoySklad zakaz №{_e(r.ms_order)}" if r.ms_order else "")
                + (f", otgruzka №{_e(r.demand)}" if r.demand else "") + ". Qayta ochilmadi.")
    if r.status == SHIPPED:
        body = "\n".join(f"  • {_e(x['name'])} — {_n(x['qty'])} × {_n(x['price'])}" for x in r.lines)
        done = (f"Zakaz №{_e(r.ms_order)} ochildi va otgruzka №{_e(r.demand)} yaratildi" if r.ms_order
                else f"Otgruzka №{_e(r.demand)} yaratildi")
        auto = [x for x in r.notes if x.startswith(("⛔", "🤖"))]
        return (f"{head}\n\n✅ <b>{done}</b>\n"
                + (f"{body}\n" if body else "") + f"💰 Jami: <b>{_n(r.total)} so'm</b>"
                + ("\n\n" + "\n".join(_e(x) for x in auto) + "\nNoto'g'ri bo'lsa: Mini App → Makro → Mahsulotlar." if auto else ""))
    if r.status == ORDERED:
        return (f"{head}\n\n🟡 Zakaz №{_e(r.ms_order)} ochildi, lekin <b>otgruzka yaratilmadi</b>"
                + (f":\n⚠️ {_e(r.error)}" if r.error else ".")
                + (f"\nℹ️ {_e('; '.join(r.notes))}" if r.notes else "")
                + "\n\nMuammoni tuzatgach «🔁 Qayta urinish» ni bosing (zakaz takror ochilmaydi).")
    if r.status == NEED_PRICES:
        if r.created_cp:
            return (f"{head}\n\n🆕 <b>Yangi kontragent yaratildi.</b> Zakaz hali ochilmadi.\n"
                    f"MoySklad'da kontragent kartochkasiga narx turini (<i>Тип цен</i>) belgilang va mahsulotlarda "
                    f"shu narx turi bo'yicha narx bo'lsin. Keyin «🔁 Qayta urinish» ni bosing — faylni qayta yuborish shart emas.")
        if r.missing_prices:
            lst = "\n".join(f"  • {_e(x)}" for x in r.missing_prices)
            return (f"{head}\n\n💲 «{_e(r.price_type)}» narx turi bo'yicha <b>narx yo'q</b>:\n{lst}\n\n"
                    f"MoySklad'da narxni qo'ying va «🔁 Qayta urinish» ni bosing.")
        return (f"{head}\n\n💲 Kontragentga <b>narx turi (Тип цен) belgilanmagan</b>. Belgilang va «🔁 Qayta urinish» ni bosing.")
    if r.status == NEED_STORE:
        return (f"{head}\n\n🏪 Makro filiali <b>{_e(r.store)}</b> qaysi MoySklad kontragenti ekanini bilmayman.\n"
                f"Pastdagi ro'yxatdan tanlang — tanlov eslab qolinadi (/makro da ko'rinadi), so'ng «🔁 Qayta urinish».")
    if r.status == NEED_PRODUCTS and r.makro:
        lst = "\n".join(f"  • {_e(x)}" for x in r.missing_products)
        return (f"{head}\n\n📦 Bu Makro artikullari MoySklad mahsulotiga hali <b>bog'lanmagan</b>:\n{lst}\n\n"
                f"«🔍 Mahsulotlarni solishtirish» ni bosing: bot o'xshashini taklif qiladi, siz tasdiqlaysiz yoki to'g'rilaysiz "
                f"(bir marta — keyin eslab qolinadi). So'ng «🔁 Qayta urinish».")
    if r.status == NEED_PRODUCTS:
        lst = "\n".join(f"  • {_e(x)}" for x in r.missing_products)
        return (f"{head}\n\n📦 MoySklad'da <b>topilmagan mahsulotlar</b>:\n{lst}\n\n"
                f"Mahsulot kartochkasiga shu shtrixkodni qo'shing (yoki nomini fayldagiday qiling), so'ng «🔁 Qayta urinish».")
    return f"{head}\n\n❌ Xato: {_e(r.error)}\n\nTuzatgach «🔁 Qayta urinish» ni bosing."


STATUS_LABEL = {SHIPPED: "✅ otgruzka bo'ldi", ORDERED: "🟡 otgruzka qilinmadi", NEED_PRICES: "💲 narx kutilmoqda",
                NEED_PRODUCTS: "📦 mahsulot topilmadi", NEED_STORE: "🏪 filial bog'lanmagan", ERROR: "❌ xato",
                DUPLICATE: "♻️ takror"}


def format_summary(results: list[Result], title: str = "🔁 <b>Qayta urinish:</b>", problems: list[str] | None = None) -> str:
    """«Hammasini qayta urinish» / ZIP natijasi: nechtasi bo'ldi, qolganlari nega kutmoqda."""
    if not results and not problems:
        return "ℹ️ Qayta urinadigan zakaz yo'q."
    done = [r for r in results if r.status == SHIPPED]
    dup = [r for r in results if r.status == DUPLICATE]
    left = [r for r in results if r.status not in (SHIPPED, DUPLICATE)]
    head = f"{title} {len(done)} ta otgruzka bo'ldi, {len(left)} ta kutmoqda"
    if dup:
        head += f", {len(dup)} ta avval qayta ishlangan"
    lines = [head]
    for r in done:
        auto = sum(1 for x in r.notes if x.startswith("🤖"))
        off = sum(1 for x in r.notes if x.startswith("⛔"))
        lines.append(f"  ✅ №{_e(r.order_no)} — {_e(r.store)} → otgruzka №{_e(r.demand)} ({_n(r.total)} so'm)"
                     + (f" · 🤖 {auto} ta artikulni bot o'zi bog'ladi" if auto else "")
                     + (f" · ⛔ {off} ta nofaol mahsulot qo'shilmadi" if off else ""))
    for r in dup:
        lines.append(f"  ♻️ №{_e(r.order_no)} — {_e(r.store)}: avval qayta ishlangan")
    for r in left:
        why = r.error or STATUS_LABEL.get(r.status, r.status)
        extra = ""
        if r.missing_prices:
            extra = f" ({_e(', '.join(r.missing_prices[:3]))})"
        elif r.missing_products:
            extra = f" ({_e(', '.join(r.missing_products[:3]))})"
        lines.append(f"  ⏳ №{_e(r.order_no)} — {_e(r.store)}: {_e(why)}{extra}")
    for pr in problems or []:
        lines.append(f"  ⚠️ {_e(pr)}")
    return "\n".join(lines)


def format_status(rows: list[dict]) -> str:
    """/zanjir: kutayotgan va oxirgi zakazlar ro'yxati (database.chain_orders qatorlari)."""
    pending = [r for r in rows if r["status"] in RETRYABLE]
    done = [r for r in rows if r["status"] == SHIPPED]
    out = ["📑 <b>Zanjir zakazlari</b> (Excel)\n",
           "Excel faylni (.xls / .xlsx) yoki ko'p faylni bitta ZIP qilib shu chatga yuboring — bot zakazlarni ochadi va otgruzka qiladi.\n"
           "Narx faqat MoySklad'dagi kontragentning narx turidan olinadi.\n"
           "🛒 Makro fayli (bir faylda bir nechta filial) ham shu yerga yuboriladi — filial/mahsulot mosliklari: /makro"]
    if pending:
        out.append(f"\n⏳ <b>Kutayotganlar ({len(pending)}):</b>")
        for r in pending[:15]:
            out.append(f"  • №{_e(r['order_no'])} — {_e(r.get('store_name'))}: {STATUS_LABEL.get(r['status'], r['status'])}")
    if done:
        out.append("\n✅ <b>Oxirgi otgruzkalar:</b>")
        for r in done[:5]:
            out.append(f"  • №{_e(r['order_no'])} — {_e(r.get('store_name'))} → №{_e(r.get('demand_name'))}")
    if not pending and not done:
        out.append("\nHali zakaz yo'q.")
    return "\n".join(out)
