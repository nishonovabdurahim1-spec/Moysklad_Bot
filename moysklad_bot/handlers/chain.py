"""handlers/chain.py — zanjir (Excel) zakazlari: fayl yuborilsa zakaz ochiladi va otgruzka qilinadi.

Mantiq chain_orders.py da (aiogram'siz); bu yerda faqat Telegram: fayl qabul qilish, natija xabari, «🔁 Qayta urinish».
"""
import logging

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import chain_orders
import database
import makro_orders
from database import log
from .common import IsAdmin, esc, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_MAX_BYTES = 5_000_000


class IsExcelDoc(BaseFilter):
    """Hujjat .xls / .xlsx bo'lsa."""
    async def __call__(self, message: Message) -> bool:
        doc = message.document
        return bool(doc and (doc.file_name or "").lower().endswith((".xls", ".xlsx")))


class IsZipDoc(BaseFilter):
    """Hujjat .zip bo'lsa (ichida ko'p Excel zakaz)."""
    async def __call__(self, message: Message) -> bool:
        doc = message.document
        return bool(doc and (doc.file_name or "").lower().endswith(".zip"))


def _chunks(text: str, limit: int = 3800) -> list[str]:
    """Telegram 4096 belgi chegarasi: uzun xabarni qatorlar bo'yicha bo'ladi."""
    out, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    return out + ([cur] if cur else [])


def _kb(res: chain_orders.Result):
    if res.status not in chain_orders.RETRYABLE:
        return None
    kb = InlineKeyboardBuilder()
    if res.makro and res.status == chain_orders.NEED_PRODUCTS:
        kb.button(text="🔍 Mahsulotlarni solishtirish", callback_data="mkc")
    kb.button(text="🔁 Qayta urinish", callback_data=f"chn:r:{res.order_no}")
    kb.adjust(1)
    return kb.as_markup()


def _status_kb(rows: list[dict]):
    if not any(r["status"] in chain_orders.RETRYABLE for r in rows):
        return None
    kb = InlineKeyboardBuilder()
    kb.button(text="🔁 Hammasini qayta urinish", callback_data="chn:all")
    return kb.as_markup()


async def _show_status(message: Message) -> None:
    rows = database.chain_orders_list(limit=40)
    await message.answer(chain_orders.format_status(rows), reply_markup=_status_kb(rows))


async def _send_result(message: Message, res: chain_orders.Result) -> None:
    """Bitta zakaz natijasi; Makro filiali bog'lanmagan bo'lsa — filial tanlash tugmalari bilan."""
    if res.makro and res.status == chain_orders.NEED_STORE:
        await message.answer(chain_orders.format_result(res),
                             reply_markup=await _store_kb(makro_orders.store_code(res.store), res.order_no))
        return
    await message.answer(chain_orders.format_result(res), reply_markup=_kb(res))


@router.message(F.document, IsExcelDoc())
async def on_excel_order(message: Message, bot: Bot):
    """Zanjirdan kelgan Excel zakaz -> kontragent -> narx -> zakaz -> otgruzka. Makro faylida bir nechta filial bo'lishi mumkin."""
    doc = message.document
    if (doc.file_size or 0) > _MAX_BYTES:
        await message.answer("⚠️ Fayl juda katta (5 MB dan kichik bo'lishi kerak).")
        return
    try:
        await bot.send_chat_action(message.chat.id, "typing")
        file = await bot.get_file(doc.file_id)
        buf = await bot.download_file(file.file_path)
        data = buf.read()
    except Exception as e:
        logger.exception("Excel faylni yuklab bo'lmadi")
        await message.answer(f"⚠️ Faylni yuklab bo'lmadi: {esc(e)}")
        return
    try:
        orders = chain_orders.parse_any(data)
    except chain_orders.ChainParseError as e:
        await message.answer(f"⚠️ «{esc(doc.file_name)}»: {esc(e)}")
        return
    if len(orders) == 1:
        order = orders[0]
        log(message.from_user.id, "chain_file", {"order_no": order.order_no, "store": order.store, "items": len(order.items)})
        res = await chain_orders.import_order(order)
        log(message.from_user.id, "chain_result", {"order_no": order.order_no, "status": res.status})
        await _send_result(message, res)
        if res.makro and res.status == chain_orders.NEED_PRODUCTS:
            await _send_compare(message)
        return
    progress = await message.answer(f"⏳ Faylda {len(orders)} ta zakaz (filial) bor, birin-ketin ishlanmoqda...")
    log(message.from_user.id, "chain_file", {"orders": [o.order_no for o in orders], "makro": makro_orders.is_makro(orders[0])})
    results = []
    for order in orders:
        try:
            results.append(await chain_orders.import_order(order))
        except Exception as e:                                   # bitta zakaz xatosi qolganlarini to'xtatmasin
            logger.exception("Excel zakaz %s", order.order_no)
            results.append(chain_orders.Result(status=chain_orders.ERROR, order_no=order.order_no, store=order.store, error=str(e)))
        log(message.from_user.id, "chain_result", {"order_no": order.order_no, "status": results[-1].status})
    await _send_batch(message, results, f"📦 <b>«{esc(doc.file_name)}» ({len(orders)} ta zakaz):</b>", progress)


async def _send_batch(message: Message, results: list, title: str, progress: Message | None = None,
                      problems: list[str] | None = None) -> None:
    """Bir nechta zakaz natijasi: umumiy xulosa, so'ng Makro filial tanlash va mahsulot solishtirish xabarlari."""
    text = chain_orders.format_summary(results, title=title, problems=problems)
    parts = _chunks(text)
    rows = [{"status": r.status} for r in results]
    for i, part in enumerate(parts):
        kb = _status_kb(rows) if i == len(parts) - 1 else None
        if i == 0 and progress is not None:
            await safe_edit(progress, part, kb)
        else:
            await message.answer(part, reply_markup=kb)
    asked = set()
    for r in results:
        if r.makro and r.status == chain_orders.NEED_STORE:
            code = makro_orders.store_code(r.store)
            if code in asked:
                continue
            asked.add(code)
            await message.answer(f"🏪 Makro filiali <b>{esc(r.store)}</b> — MoySklad'dagi qaysi kontragent? "
                                 f"Tanlov eslab qolinadi.", reply_markup=await _store_kb(code, r.order_no))
    if any(r.makro and r.status == chain_orders.NEED_PRODUCTS for r in results):
        await _send_compare(message)


@router.message(F.document, IsZipDoc())
async def on_zip_orders(message: Message, bot: Bot):
    """ZIP ichidagi hamma Excel zakazlar: ketma-ket qayta ishlanadi, oxirida bitta umumiy xabar."""
    doc = message.document
    if (doc.file_size or 0) > chain_orders.ZIP_MAX_TOTAL_BYTES:
        await message.answer("⚠️ ZIP juda katta (50 MB dan kichik bo'lishi kerak).")
        return
    try:
        await bot.send_chat_action(message.chat.id, "typing")
        file = await bot.get_file(doc.file_id)
        buf = await bot.download_file(file.file_path)
        files, skipped = chain_orders.extract_excel_files(buf.read())
    except chain_orders.ChainParseError as e:
        await message.answer(f"⚠️ «{esc(doc.file_name)}»: {esc(e)}")
        return
    except Exception as e:
        logger.exception("ZIP yuklanmadi")
        await message.answer(f"⚠️ ZIP ni yuklab bo'lmadi: {esc(e)}")
        return
    progress = await message.answer(f"⏳ ZIP ichida {len(files)} ta zakaz fayli topildi, birin-ketin ishlanmoqda...")
    log(message.from_user.id, "chain_zip", {"files": len(files)})
    results, problems = await chain_orders.import_many(files)
    for r in results:
        log(message.from_user.id, "chain_result", {"order_no": r.order_no, "status": r.status})
    await _send_batch(message, results, f"📦 <b>ZIP ({len(files)} fayl):</b>", progress, skipped + problems)


@router.callback_query(F.data.startswith("chn:r:"))
async def cb_retry(callback: CallbackQuery):
    order_no = callback.data.split(":", 2)[2]
    await callback.answer("Qayta urinilmoqda...")
    res = await chain_orders.retry(order_no)
    if res is None:
        await callback.message.answer(f"⚠️ №{esc(order_no)} zakazi topilmadi — Excel faylni qayta yuboring.")
        return
    if res.makro and res.status == chain_orders.NEED_STORE:
        await safe_edit(callback.message, chain_orders.format_result(res),
                        await _store_kb(makro_orders.store_code(res.store), res.order_no))
        return
    await safe_edit(callback.message, chain_orders.format_result(res), _kb(res))


@router.callback_query(F.data == "chn:all")
async def cb_retry_all(callback: CallbackQuery):
    await callback.answer("Hammasi qayta urinilmoqda...")
    results = await chain_orders.retry_all()
    await _send_batch(callback.message, results, "🔁 <b>Qayta urinish:</b>")


@router.message(Command("zanjir"))
async def cmd_chain(message: Message):
    await _show_status(message)


@router.callback_query(F.data == "chain:menu")
async def cb_chain_menu(callback: CallbackQuery):
    await callback.answer()
    await _show_status(callback.message)


# ----------------------------------------------------------------------
# Makro: filial (kod) -> kontragent, artikul -> mahsulot
# ----------------------------------------------------------------------
MAKRO_HELP = (
    "🏪 <b>Filial bog'lash:</b> <code>/makro_filial M063 = Макро - Экопарк</code>\n"
    "📦 <b>Mahsulot bog'lash:</b> <code>/makro_mahsulot 1000121914 = MoySklad'dagi nomi</code>\n"
    "🔍 <b>Solishtirish:</b> /makro_tekshir — bog'lanmagan artikullar va bot takliflari\n"
    "🗑 <b>O'chirish:</b> <code>/makro_ochir M063</code> yoki <code>/makro_ochir 1000121914</code>\n\n"
    "Makro Excel faylini shu chatga yuboring — har filial uchun alohida otgruzka yaratiladi. "
    "Narx MoySklad'dagi kontragent narx turidan olinadi (fayldagi «Цена нетто» emas)."
)


def _short(s: str, n: int = 48) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


async def _store_kb(code: str, order_no: str = ""):
    """Makro kontragentlari tugmalari: «mks:<kod>:<kontragent id>»."""
    kb = InlineKeyboardBuilder()
    try:
        agents = await makro_orders.makro_agents()
    except Exception:
        logger.exception("Makro kontragentlari olinmadi")
        agents = []
    taken = {s["agent_id"]: s["code"] for s in makro_orders.stores()}
    for a in agents:
        label = a["name"] + (f" ({taken[a['id']]})" if a["id"] in taken else "")
        kb.button(text=_short(label, 40), callback_data=f"mks:{code}:{a['id']}")
    if order_no:
        kb.button(text="🔁 Qayta urinish", callback_data=f"chn:r:{order_no}")
    kb.adjust(2)
    return kb.as_markup()


async def compare_view() -> tuple[str, object]:
    """Bog'lanmagan Makro artikullari, har biriga bot taklifi; tugmalar: hammasini tasdiqlash, bittasini tanlash."""
    items = makro_orders.unmapped_items()
    kb = InlineKeyboardBuilder()
    if not items:
        kb.button(text="🔁 Kutayotgan zakazlarni qayta urinish", callback_data="chn:all")
        return ("✅ Kutayotgan Makro zakazlarida bog'lanmagan artikul yo'q.\n"
                "Hamma moslik: /makro"), kb.as_markup()
    lines, good = [f"🔍 <b>Makro artikullari ↔ MoySklad</b> ({len(items)} ta bog'lanmagan)\n"], 0
    for i, it in enumerate(items, 1):
        try:
            cands = await makro_orders.candidates(it)
        except Exception as e:
            logger.exception("Mahsulot katalogi olinmadi")
            return f"⚠️ MoySklad mahsulotlari olinmadi: {esc(e)}", None
        top = makro_orders.best(cands)
        if top:
            good += 1
            sug = f"→ <b>{esc(top['name'])}</b> ({round(top['score'] * 100)}%)"
        elif cands:
            sug = f"→ ❓ aniq emas, ehtimol: {esc(cands[0]['name'])} ({round(cands[0]['score'] * 100)}%)"
        else:
            sug = "→ ❓ o'xshashi topilmadi"
        lines.append(f"{i}. <code>{esc(it.sku)}</code> {esc(it.name)}\n    {sug}")
        kb.button(text=f"✏️ {i}", callback_data=f"mke:{it.sku}")
    lines.append("\n✅ — taklifni hammasini bir bosishda tasdiqlash; ✏️ N — o'sha qatorni o'zingiz tanlash. "
                 "Tasdiqlangan moslik eslab qolinadi. So'ng «🔁 Qayta urinish».")
    kb.adjust(5)
    extra = InlineKeyboardBuilder()
    if good:
        extra.button(text=f"✅ Takliflarni tasdiqlash ({good} ta)", callback_data="mka")
    extra.button(text="🔁 Kutayotganlarni qayta urinish", callback_data="chn:all")
    extra.adjust(1)
    kb.attach(extra)
    return "\n".join(lines), kb.as_markup()


async def _send_compare(message: Message) -> None:
    text, kb = await compare_view()
    for i, part in enumerate(_chunks(text)):
        await message.answer(part, reply_markup=kb if i == len(_chunks(text)) - 1 else None)


@router.callback_query(F.data.startswith("mks:"))
async def cb_makro_store(callback: CallbackQuery):
    _, code, agent_id = callback.data.split(":", 2)
    agents = {a["id"]: a["name"] for a in await makro_orders.makro_agents()}
    if agent_id not in agents:
        await callback.answer("Bu kontragent topilmadi", show_alert=True)
        return
    makro_orders.set_store(code, agent_id, agents[agent_id])
    log(callback.from_user.id, "makro_store", {"code": code, "agent": agents[agent_id]})
    await callback.answer("Saqlandi")
    kb = InlineKeyboardBuilder()
    kb.button(text="🔁 Kutayotganlarni qayta urinish", callback_data="chn:all")
    await safe_edit(callback.message, f"✅ Makro <b>{esc(code)}</b> → <b>{esc(agents[agent_id])}</b> (eslab qolindi).",
                    kb.as_markup())


@router.callback_query(F.data == "mkc")
async def cb_makro_compare(callback: CallbackQuery):
    await callback.answer()
    await _send_compare(callback.message)


@router.callback_query(F.data == "mka")
async def cb_makro_accept_all(callback: CallbackQuery):
    await callback.answer("Tasdiqlanmoqda...")
    saved = []
    for it in makro_orders.unmapped_items():
        top = makro_orders.best(await makro_orders.candidates(it))
        if top:
            makro_orders.set_product(it.sku, top["id"], top["name"], it.name)
            saved.append(f"  • <code>{esc(it.sku)}</code> → {esc(top['name'])}")
    log(callback.from_user.id, "makro_products", {"saved": len(saved)})
    text, kb = await compare_view()
    head = f"✅ {len(saved)} ta artikul bog'landi:\n" + "\n".join(saved) + "\n\n" if saved else ""
    parts = _chunks(head + text)
    await safe_edit(callback.message, parts[0], kb if len(parts) == 1 else None)
    for i, part in enumerate(parts[1:], 1):
        await callback.message.answer(part, reply_markup=kb if i == len(parts) - 1 else None)


@router.callback_query(F.data.startswith("mke:"))
async def cb_makro_edit(callback: CallbackQuery):
    art = callback.data.split(":", 1)[1]
    await callback.answer()
    it = makro_orders.item_by_art(art)
    if it is None:
        await callback.message.answer(f"Artikul {esc(art)} kutayotgan zakazlarda yo'q.")
        return
    cands = await makro_orders.candidates(it, limit=8)
    kb = InlineKeyboardBuilder()
    for c in cands:
        kb.button(text=_short(f"{c['name']} · {round(c['score'] * 100)}%", 60), callback_data=f"mkp:{art}:{c['id']}")
    kb.adjust(1)
    await callback.message.answer(
        f"📦 <code>{esc(art)}</code> <b>{esc(it.name)}</b>\nMoySklad'dagi qaysi mahsulot?"
        + ("" if cands else "\n❓ O'xshashi topilmadi.")
        + f"\n\nRo'yxatda yo'q bo'lsa, nomini yozing:\n<code>/makro_mahsulot {esc(art)} = MoySklad'dagi nomi</code>",
        reply_markup=kb.as_markup() if cands else None)


@router.callback_query(F.data.startswith("mkp:"))
async def cb_makro_pick(callback: CallbackQuery):
    _, art, pid = callback.data.split(":", 2)
    cat = {p["id"]: p["name"] for p in await makro_orders.catalog()}
    if pid not in cat:
        await callback.answer("Mahsulot topilmadi", show_alert=True)
        return
    it = makro_orders.item_by_art(art)
    makro_orders.set_product(art, pid, cat[pid], it.name if it else "")
    log(callback.from_user.id, "makro_product", {"art": art, "product": cat[pid]})
    await callback.answer("Saqlandi")
    left = len(makro_orders.unmapped_items())
    kb = InlineKeyboardBuilder()
    if left:
        kb.button(text=f"🔍 Qolganlari ({left} ta)", callback_data="mkc")
    kb.button(text="🔁 Kutayotganlarni qayta urinish", callback_data="chn:all")
    kb.adjust(1)
    await safe_edit(callback.message, f"✅ <code>{esc(art)}</code> {esc(it.name if it else '')} → <b>{esc(cat[pid])}</b>",
                    kb.as_markup())


def _split_eq(arg: str | None) -> tuple[str, str] | None:
    if not arg or "=" not in arg:
        return None
    k, v = arg.split("=", 1)
    return (k.strip(), v.strip()) if k.strip() and v.strip() else None


async def makro_overview() -> str:
    st = makro_orders.stores()
    pr = makro_orders.products()
    out = ["🛒 <b>Makro</b> (Excel zakazlar)\n", f"🏪 <b>Filiallar</b> ({len(st)} ta bog'langan):"]
    out += [f"  • <code>{esc(s['code'])}</code> → {esc(s['agent_name'])}" for s in st] or ["  hali yo'q"]
    pend = makro_orders.unmapped_stores()
    if pend:
        out.append("  ⏳ bog'lanmagan: " + ", ".join(esc(x) for x in pend))
    try:
        ids = {p["id"] for p in await makro_orders.catalog()}
    except Exception:
        ids = None
    out.append(f"\n📦 <b>Mahsulotlar</b> ({len(pr)} ta tasdiqlangan):")
    for p in pr:
        warn = " ⚠️ MoySklad'da yo'q (o'chirilgan/arxiv)" if ids is not None and p["product_id"] not in ids else ""
        warn += " ⛔ nofaol" if p.get("off") else ""
        mk = f" {esc(_short(p['makro_name'], 40))}" if p["makro_name"] else ""
        out.append(f"  • <code>{esc(p['art'])}</code>{mk} → {esc(p['product_name'])}{warn}")
    if not pr:
        out.append("  hali yo'q")
    left = makro_orders.unmapped_items()
    if left:
        out.append(f"  ⏳ bog'lanmagan: {len(left)} ta — /makro_tekshir")
    return "\n".join(out) + "\n\n" + MAKRO_HELP


@router.message(Command("makro", "macro"))
async def cmd_makro(message: Message):
    text = await makro_overview()
    kb = InlineKeyboardBuilder()
    kb.button(text="🔍 Mahsulotlarni solishtirish", callback_data="mkc")
    parts = _chunks(text)
    for i, part in enumerate(parts):
        await message.answer(part, reply_markup=kb.as_markup() if i == len(parts) - 1 else None)


@router.message(Command("makro_tekshir"))
async def cmd_makro_check(message: Message):
    await _send_compare(message)


@router.message(Command("makro_filial"))
async def cmd_makro_filial(message: Message, command: CommandObject):
    kv = _split_eq(command.args)
    code = makro_orders.store_code(kv[0]) if kv else ""
    if not kv or not code:
        await message.answer("Yozing: <code>/makro_filial M063 = Макро - Экопарк</code>")
        return
    agents = await makro_orders.makro_agents()
    want = " ".join(kv[1].lower().replace("ё", "е").split())
    hit = [a for a in agents if " ".join(a["name"].lower().replace("ё", "е").split()) == want]
    if not hit:
        hit = [a for a in agents if makro_orders.fold(a["name"]) == makro_orders.fold(kv[1])]
    if len(hit) != 1:
        await message.answer(f"«{esc(kv[1])}» Makro kontragentlari orasida topilmadi. Tanlang:",
                             reply_markup=await _store_kb(code))
        return
    makro_orders.set_store(code, hit[0]["id"], hit[0]["name"])
    log(message.from_user.id, "makro_store", {"code": code, "agent": hit[0]["name"]})
    await message.answer(f"✅ Makro <b>{esc(code)}</b> → <b>{esc(hit[0]['name'])}</b>")


@router.message(Command("makro_mahsulot"))
async def cmd_makro_product(message: Message, command: CommandObject):
    kv = _split_eq(command.args)
    if not kv or not kv[0].isdigit():
        await message.answer("Yozing: <code>/makro_mahsulot 1000121914 = MoySklad'dagi nomi</code>")
        return
    art, name = kv
    found = await makro_orders.find_product_by_name(name)
    if len(found) == 1:
        it = makro_orders.item_by_art(art)
        makro_orders.set_product(art, found[0]["id"], found[0]["name"], it.name if it else "")
        log(message.from_user.id, "makro_product", {"art": art, "product": found[0]["name"]})
        await message.answer(f"✅ <code>{esc(art)}</code> → <b>{esc(found[0]['name'])}</b>")
        return
    if not found:
        await message.answer(f"«{esc(name)}» MoySklad'da topilmadi. Nomining bir qismini yozib ko'ring.")
        return
    kb = InlineKeyboardBuilder()
    for p in found:
        kb.button(text=_short(p["name"], 60), callback_data=f"mkp:{art}:{p['id']}")
    kb.adjust(1)
    await message.answer(f"«{esc(name)}» bo'yicha {len(found)} ta mahsulot — qaysi biri?", reply_markup=kb.as_markup())


@router.message(Command("makro_ochir"))
async def cmd_makro_delete(message: Message, command: CommandObject):
    key = (command.args or "").strip()
    if not key:
        await message.answer("Yozing: <code>/makro_ochir M063</code> yoki <code>/makro_ochir 1000121914</code>")
        return
    gone = makro_orders.delete(key)
    await message.answer(f"🗑 {esc(gone)} o'chirildi." if gone else f"«{esc(key)}» topilmadi.")
