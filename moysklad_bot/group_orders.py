"""
group_orders.py — Telegram guruhidagi yozishmalardan buyurtmani ajratib, MoySklad'da zakaz
(«Заказ покупателя») tayyorlaydi. Router emas: handlers/guruh.py ishlatadi.

Oqim:
  1. guruhdagi xabar (matn yoki rasm) -> worth_checking(): aniq buyurtma bo'lmagan qisqa gaplar AI'ga yuborilmaydi
  2. detect_*(): AI xabar buyurtmami yoki yo'qligini aytadi va kim / nima / qancha ekanini ajratadi
  3. build_draft(): kontragent va mahsulotlar MoySklad bilan moslashtiriladi (draft_store)
  4. auto_problems(): avtomatik yaratish uchun nima yetishmayotgani
  5. create_order(): MoySklad'da zakaz yaratiladi, yozgan odam -> kontragent eslab qolinadi
"""
import logging
import re

import ai
import config
import group_learn
from database import group_sender_get, group_sender_set, log, order_groups_all, save_document
from draft_store import _option, apply_defaults, create_draft, resolve_counterparty, resolve_items
from moysklad_api import MoySkladError, create_document, payment_attribute, search_products
from order_parser import _extract_json

logger = logging.getLogger(__name__)

ORDER_TYPE = "customerorder"
_MAX_TEXT = 4000

SYSTEM_PROMPT = (
    "Sen savdo kompaniyasining yordamchisisan. Senga mijozlar va agentlar yozishadigan Telegram guruhidan "
    "bitta xabar beriladi (o'zbek, rus yoki aralash tilda, lotin yoki kirill yozuvida, rasm ham bo'lishi mumkin). "
    "Vazifang: bu xabar YANGI BUYURTMA (kimdir mahsulotni ma'lum miqdorda olmoqchi) ekanini aniqlash va "
    "buyurtma bo'lsa uni ajratish.\n\n"
    "FAQAT quyidagi JSON formatida javob ber, boshqa hech narsa yozma:\n"
    "{\n"
    '  "is_order": true yoki false,\n'
    '  "counterparty": "do\'kon yoki mijoz nomi (xabarda yozilgan bo\'lsa), aks holda bo\'sh satr",\n'
    '  "counterparty_ms": "katalogdagi aniq kontragent nomi yoki bo\'sh satr",\n'
    '  "items": [{"name": "mahsulot nomi xabardagidek", "ms_name": "katalogdagi aniq nom yoki bo\'sh satr", '
    '"quantity": son, "unit": "dona/quti/kg/..."}],\n'
    '  "comment": "manzil, yetkazish vaqti, to\'lov kabi qo\'shimcha ma\'lumot yoki bo\'sh satr"\n'
    "}\n\n"
    "Qoidalar:\n"
    "- is_order faqat xabarda aniq mahsulot va uni olish istagi bo'lsa true. Salomlashish, savol "
    "(narxi qancha? bormi?), rahmat, to'lov yoki yetkazilgani haqida xabar, reklama — false.\n"
    "- Miqdor yozilmagan bo'lsa quantity 1.\n"
    "- quantity har doim son (\"ikkita\" -> 2, \"5ta\" -> 5).\n"
    "- Mahsulot nomini o'zgartirma va tarjima qilma, xabardagidek yoz.\n"
    "- is_order false bo'lsa items bo'sh ro'yxat bo'lsin.\n"
    "- Bir xabarda bir nechta mahsulot bo'lishi mumkin (har qatorda yoki vergul bilan): har birini alohida item qil.\n"
    "- «Пломбир 10», «10 Пломбир», «Пломбир - 10 ta», «Пломбир х10» — hammasi quantity 10.\n"
    "- Korobka/quti/ящик/коробка deyilsa unit shu bo'lsin; aks holda unit bo'sh satr yoki «dona».\n"
    "- Do'kon/tochka nomi xabar boshida yoki oxirida alohida qatorda yozilishi mumkin — uni counterparty ga yoz.\n"
    "- Rasm bo'lsa: undagi qo'lda yoki bosma yozilgan ro'yxatni o'qi (chek, daftar, skrinshot)."
)

# Miqdorga ishora qiluvchi so'zlar (raqamsiz buyurtmalar uchun): «ikkita cola», «bitta quti»...
_QTY_WORDS = re.compile(
    r"\d|\b(bitta|ikkita|uchta|to'rtta|tortta|beshta|oltita|yettita|sakkizta|to'qqizta|o'nta|ta|dona|quti|"
    r"blok|pachka|kg|kilo|litr|yashik|korobka|shtuk|"
    r"одну|один|две|два|три|пять|шт|штук|коробк\w*|ящик\w*|пачк\w*|блок\w*|кг|литр\w*|"
    r"zakaz\w*|заказ\w*|buyurtma\w*|буюртма\w*|kerak|керак|нужн\w*|надо)\b",
    re.IGNORECASE,
)


# ----------------------------------------------------------------------
# Qaysi guruhlar kuzatiladi
# ----------------------------------------------------------------------
def watched_chats() -> set[int]:
    """.env dagi GROUP_ORDER_CHATS + /guruh_tanlash bilan bazaga yozilganlar."""
    try:
        saved = {g["chat_id"] for g in order_groups_all()}
    except Exception:
        logger.exception("Guruhlar ro'yxatini bazadan o'qib bo'lmadi")
        saved = set()
    return set(config.GROUP_ORDER_CHATS) | saved


# ----------------------------------------------------------------------
# AI tahlili
# ----------------------------------------------------------------------
def worth_checking(text: str) -> bool:
    """Matn AI'ga yuborishga arziydimi (pul tejash). Juda qisqa yoki miqdorsiz gaplar o'tkazib yuboriladi."""
    text = (text or "").strip()
    if len(text) < 3 or text.startswith("/"):
        return False
    if not config.GROUP_PREFILTER:
        return True
    return bool(_QTY_WORDS.search(text))


def _normalize(data: dict) -> dict:
    items = data.get("items")
    items = [i for i in items if isinstance(i, dict) and str(i.get("name") or "").strip()] \
        if isinstance(items, list) else []
    is_order = data.get("is_order")
    if isinstance(is_order, str):
        is_order = is_order.strip().lower() in ("true", "1", "yes", "ha")
    return {
        "is_order": bool(is_order) and bool(items),
        "counterparty": str(data.get("counterparty") or "").strip(),
        "counterparty_ms": str(data.get("counterparty_ms") or "").strip(),
        "items": items,
        "comment": str(data.get("comment") or "").strip(),
    }


async def _ask(content: list) -> dict:
    """AI javobi JSON bo'lmasa bir marta qayta so'raladi; yana bo'lmasa AIError (adminga aytiladi —
    avval bunday javob jimgina «buyurtma emas» deb tashlab yuborilardi)."""
    text = ""
    system = SYSTEM_PROMPT + await group_learn.catalog_prompt()
    for attempt in range(2):
        text = await ai.ask(system, content, max_tokens=2500)   # AIError ko'tarishi mumkin
        try:
            return _normalize(_extract_json(text))
        except (ValueError, AttributeError, TypeError) as e:
            logger.warning("Guruh xabari: AI javobini o'qib bo'lmadi (%d): %s | %s", attempt + 1, e, text[:300])
            content = content + [{"type": "text", "text": "Javobing JSON emas edi. FAQAT bitta JSON obyekt qaytar."}]
    if text.strip() and "{" not in text:                 # oddiy gap bilan javob berdi («bu buyurtma emas»)
        return {"is_order": False, "counterparty": "", "items": [], "comment": ""}
    raise ai.AIError("AI bo'sh yoki chala javob qaytardi. /ai_test bilan AI'ni tekshiring.")


async def detect_text(text: str, sender: str = "") -> dict:
    """Matn. Bir odamning ketma-ket xabarlari bitta matnga qo'shilib keladi (har biri yangi qatordan)."""
    body = f"Yozgan: {sender}\n\n{text[:_MAX_TEXT]}" if sender else text[:_MAX_TEXT]
    return await _ask([{"type": "text", "text": f"Guruhdagi xabar:\n\n{body}"}])


async def detect_images(images: list[tuple[str, str]], caption: str = "", sender: str = "") -> dict:
    """Bir odam ketma-ket tashlagan bir nechta rasm (+ matnlari) — bitta buyurtma sifatida."""
    note = f"Guruhga yuborilgan {len(images)} ta rasm (bitta odamdan, bitta buyurtma bo'lishi mumkin)."
    if sender:
        note += f" Yozgan: {sender}."
    if caption.strip():
        note += f"\nRasm(lar) bilan yozilgan matn:\n{caption.strip()[:_MAX_TEXT]}"
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": mt, "data": b64}} for b64, mt in images[:6]]
    return await _ask(blocks + [{"type": "text", "text": note}])


async def detect_image(image_b64: str, media_type: str, caption: str = "", sender: str = "") -> dict:
    note = "Guruhga yuborilgan rasm."
    if sender:
        note += f" Yozgan: {sender}."
    if caption.strip():
        note += f"\nRasm izohi:\n{caption.strip()[:_MAX_TEXT]}"
    return await _ask([
        {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_b64}},
        {"type": "text", "text": note},
    ])


# ----------------------------------------------------------------------
# Qoralama
# ----------------------------------------------------------------------
async def build_draft(parsed: dict, *, sender_id: int | None, sender_name: str,
                      source: str, original: str) -> tuple[str, dict]:
    """AI natijasidan zakaz qoralamasini yasaydi. Kontragent tartibi:
    xabardagi nom -> shu odam uchun eslab qolingan kontragent -> yozgan odamning ismi."""
    draft_id, draft = create_draft(ORDER_TYPE)
    owner = next(iter(sorted(config.GROUP_NOTIFY_IDS or config.ADMIN_IDS)), 0)
    await apply_defaults(draft, owner)
    draft["group_sender_id"] = sender_id
    draft["group_source"] = source

    name = parsed.get("counterparty") or ""
    draft["group_cp_text"] = name
    learned_cp = group_learn.lookup_counterparty(name) if name else None
    found = False
    if learned_cp:
        draft["counterparty_id"], draft["counterparty_name"] = learned_cp["id"], learned_cp["name"]
        found = True
    elif parsed.get("counterparty_ms"):
        found = await resolve_counterparty(draft, parsed["counterparty_ms"])
    if not found and name:
        found = await resolve_counterparty(draft, name)
    if not found:
        known = group_sender_get(sender_id) if sender_id else None
        if known:
            draft["counterparty_id"], draft["counterparty_name"] = known["agent_id"], known["agent_name"]
        elif not name and sender_name:
            await resolve_counterparty(draft, sender_name)
    await resolve_learned(draft, parsed.get("items") or [])

    note = [x for x in (parsed.get("comment") or "", f"Telegram: {source}") if x]
    snippet = " ".join((original or "").split())[:300]
    if snippet:
        note.append(f"Xabar: {snippet}")
    draft["comment"] = "\n".join(note)
    return draft_id, draft


async def resolve_learned(draft: dict, raw_items: list[dict]) -> None:
    """Mahsulotlarni moslaydi: 1) siz o'rgatgan lug'at, 2) AI katalogdan tanlagan aniq nom, 3) MoySklad qidiruvi.
    Topilmaganlarga katalogdan o'xshash nomlar variant qilib qo'shiladi."""
    prepared, origin = [], {}
    for raw in raw_items:
        q = str(raw.get("name") or "").strip()
        if not q:
            continue
        alias = group_learn.lookup(q)
        ms = str(raw.get("ms_name") or "").strip()
        if alias:
            chosen = alias["name"]
        elif ms and await group_learn.in_catalog(ms):
            chosen = ms
        else:
            chosen = q
        origin[chosen] = q
        prepared.append({**raw, "name": chosen})
    await resolve_items(draft, prepared)
    draft["learned"] = sum(1 for raw in raw_items if group_learn.lookup(str(raw.get("name") or "")))
    for u in draft.get("unresolved", []):
        u["search"] = u["query"]
        u["query"] = origin.get(u["query"], u["query"])
        if len(u["options"]) < 3:
            await _add_suggestions(u)


_SUG_CACHE: dict[str, tuple[float, list[dict]]] = {}
_SUG_TTL = 600


async def _add_suggestions(u: dict) -> None:
    """Katalogdan o'xshashlar (ko'pi bilan 3 tasi MoySklad'dan narxi bilan olinadi; 10 daqiqa kesh — bir xil nom
    takror kelsa MoySklad'ga qayta so'rov yuborilmaydi)."""
    import time as _t
    key = group_learn.akey(u["query"])
    hit = _SUG_CACHE.get(key)
    if hit and _t.time() - hit[0] < _SUG_TTL:
        have = {o["product_id"] for o in u["options"]}
        u["options"] += [o for o in hit[1] if o["product_id"] not in have][:max(0, 5 - len(u["options"]))]
        return
    before = len(u["options"])
    await _fetch_suggestions(u)
    _SUG_CACHE[key] = (_t.time(), u["options"][before:])
    while len(_SUG_CACHE) > 300:
        _SUG_CACHE.pop(next(iter(_SUG_CACHE)))


async def _fetch_suggestions(u: dict) -> None:
    have = {o["product_id"] for o in u["options"]}
    for cand in (await group_learn.suggestions(u["query"]))[:3]:
        if cand["id"] in have or len(u["options"]) >= 5:
            continue
        try:
            rows = await search_products(cand["name"], limit=5)
        except MoySkladError:
            continue
        row = next((r for r in rows if (r.get("name") or "").strip().lower() == cand["name"].strip().lower()), None)
        if row:
            opt = _option(row)
            if opt["product_id"] not in have:
                u["options"].append(opt)
                have.add(opt["product_id"])


def auto_problems(draft: dict) -> list[str]:
    """Zakazni so'ramasdan yaratish uchun nima yetishmayapti (bo'sh ro'yxat = hammasi tayyor)."""
    problems = []
    if draft["unresolved"]:
        problems.append("ba'zi mahsulotlar aniq topilmadi: " + ", ".join(u["query"] for u in draft["unresolved"]))
    if not draft["items"]:
        problems.append("birorta mahsulot topilmadi")
    if not draft.get("counterparty_id"):
        problems.append("kontragent aniqlanmadi")
    if not draft.get("organization_id") or not draft.get("store_id"):
        problems.append("tashkilot yoki ombor tanlanmagan")
    if draft.get("payment_attr") and draft.get("payment_required") and not draft.get("payment_meta"):
        problems.append("«Тип оплаты» tanlanmagan")
    return problems


# ----------------------------------------------------------------------
# Zakaz yaratish
# ----------------------------------------------------------------------
async def _state_meta() -> dict | None:
    if not config.GROUP_ORDER_STATE:
        return None
    import autoship
    try:
        href = await autoship._order_state_href(config.GROUP_ORDER_STATE)
    except Exception as e:
        logger.warning("Guruh zakazi: «%s» holati topilmadi, standart holat qo'yiladi: %s", config.GROUP_ORDER_STATE, e)
        return None
    return {"href": href, "type": "state", "mediaType": "application/json"}


def remember_sender(draft: dict) -> None:
    """Zakaz yaratilgach: guruhda yozgan odam -> kontragent (keyingi safar nomini yozmasa ham topiladi)."""
    uid = draft.get("group_sender_id")
    if draft.get("counterparty_id") and draft.get("group_cp_text"):
        try:
            group_learn.learn_counterparty(draft["group_cp_text"], draft["counterparty_id"], draft.get("counterparty_name") or "")
        except Exception:
            logger.exception("Tochka nomini eslab qolib bo'lmadi")
    if uid and draft.get("counterparty_id"):
        try:
            group_sender_set(uid, draft["counterparty_id"], draft.get("counterparty_name") or "")
        except Exception:
            logger.exception("Kontragentni eslab qolib bo'lmadi")


async def create_order(draft: dict) -> dict:
    """Qoralamadan MoySklad'da zakaz yaratadi. MoySkladError ko'tarishi mumkin."""
    items = [{"product_id": it["product_id"], "quantity": it["quantity"], "price": it.get("price")}
             for it in draft["items"]]
    attributes = None
    if draft.get("payment_attr") and draft.get("payment_meta"):
        attributes = [payment_attribute(draft["payment_attr"], draft["payment_meta"])]
    result = await create_document(
        doc_type=ORDER_TYPE,
        organization_id=draft["organization_id"],
        store_id=draft["store_id"],
        items=items,
        agent_id=draft.get("counterparty_id"),
        description=draft.get("comment", ""),
        attributes=attributes,
        state_meta=await _state_meta(),
    )
    remember_sender(draft)
    try:
        save_document(
            draft.get("user_id") or 0, ORDER_TYPE, result.get("id", ""), result.get("name", "?"),
            user_name="Telegram guruh", source="group",
            counterparty=draft.get("counterparty_name") or "",
            total=sum((it.get("price") or 0) * it["quantity"] for it in draft["items"]),
            org_name=draft.get("organization_name") or "", store_name=draft.get("store_name") or "",
        )
        log(draft.get("user_id") or 0, "group_order_created", {"name": result.get("name"), "src": draft.get("group_source")})
    except Exception:
        logger.exception("Tarixga yozib bo'lmadi (zakaz MoySklad'da yaratilgan: %s)", result.get("name"))
    return result

