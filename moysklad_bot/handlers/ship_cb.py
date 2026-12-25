"""
handlers/ship_cb.py — avto-otgruzka: tasdiqlash tugmalari va webhook buyruqlari.

  ship_ok:<order_id>  — ✅ otgruzka yaratish
  ship_no:<order_id>  — ❌ rad etish
  /webhook, /webhook_on, /webhook_off — MoySklad webhook'ini boshqarish
"""
import html
import logging

from aiogram import Router, F
from aiogram.filters import Command, CommandObject
from aiogram.types import Message, CallbackQuery, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

import autoship
import config
import database
import moysklad_api as api
from .common import IsAdmin

logger = logging.getLogger(__name__)
router = Router()


def ship_kb(order_id: str):
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Otgruzka qilish", callback_data=f"ship_ok:{order_id}")
    kb.button(text="❌ Rad etish", callback_data=f"ship_no:{order_id}")
    if config.WEBAPP_URL:
        kb.button(text="📱 Ilovada ochish",
                  web_app=WebAppInfo(url=f"{config.WEBAPP_URL}/?order={order_id}"))
        kb.adjust(2, 1)
    else:
        kb.adjust(2)
    return kb.as_markup()


def new_order_kb(order_id: str, auto: bool = False):
    """Yangi zakaz xabari tugmalari: bir bosishda otgruzka («Собран» ga o'tib) + ilovada ochish."""
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Otgruzka qilish", callback_data=f"ship_new:{order_id}")
    if auto:
        kb.button(text="⏸ To'xtatish (avtomatik emas)", callback_data=f"ship_hold:{order_id}")
    if config.WEBAPP_URL:
        kb.button(text="✏️ Ochish / o'zgartirish",
                  web_app=WebAppInfo(url=f"{config.WEBAPP_URL}/?order={order_id}"))
    kb.adjust(1)
    return kb.as_markup()


async def _finish(callback: CallbackQuery, extra: str, markup=None) -> None:
    base = callback.message.html_text or ""
    try:
        await callback.message.edit_text(f"{base}\n\n{extra}", reply_markup=markup)
    except Exception:
        await callback.message.answer(extra, reply_markup=markup)


async def auto_report(bot, text: str, order_id: str | None = None) -> None:
    """Avto-otgruzka xatosi haqida adminlarga xabar."""
    if bot is None:
        return
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text, reply_markup=new_order_kb(order_id) if order_id else None)
        except Exception:
            logger.exception("Adminga (%s) xabar yuborib bo'lmadi", admin_id)


@router.callback_query(F.data.startswith("ship_hold:"), IsAdmin())
async def cb_ship_hold(callback: CallbackQuery):
    """Avtomatik otgruzkani to'xtatadi: zakaz faqat qo'lda otgruzka qilinadi."""
    order_id = callback.data.split(":", 1)[1]
    rec = database.ship_get(order_id)
    if rec and rec["status"] == "done":
        await callback.answer("Bu buyurtma allaqachon otgruzka qilingan.", show_alert=True)
        return
    if rec is None:
        database.ship_claim(order_id)
    database.ship_set_status(order_id, "held")
    await callback.answer("To'xtatildi")
    text = (callback.message.html_text or "").split("\n\n🤖")[0]
    try:
        await callback.message.edit_text(f"{text}\n\n⏸ Avtomatik otgruzka to'xtatildi — o'zingiz bosasiz.", reply_markup=new_order_kb(order_id))
    except Exception:
        await callback.message.answer("⏸ Avtomatik otgruzka to'xtatildi.")


async def mark_shipped(bot, order_id: str, name, state: str | None = None, auto: bool = False,
                       adjust: list[str] | None = None, edited: bool = False, notes: list[str] | None = None) -> None:
    """Zakaz otgruzka qilingach (yoki otgruzka ilovada o'zgartirilgach) adminlardagi «Yangi zakaz» xabarlarini yangilaydi:
    otgruzka mazmuni (mahsulot × miqdor × narx, jami) + «✏️ O'zgartirish» va 🧾 Nakladnoy tugmalari."""
    if bot is None:
        return
    summary = None
    try:
        summary = await autoship.shipment_summary(order_id)
    except Exception as e:
        logger.debug("Otgruzka mazmunini olib bo'lmadi: %s", e)
    if summary:
        name = summary[0]
    head = ("✏️ <b>Otgruzka №%s o'zgartirildi</b>" if edited else f"{'🤖 ' if auto else ''}✅ <b>Otgruzka №%s yaratildi</b>") % html.escape(str(name))
    extra = head + (f" — holati «{html.escape(state or config.SHIP_DEMAND_STATE)}»." if not edited else "")
    if summary:
        extra += "\n" + summary[1]
    if adjust and not edited:
        extra += "\n📏 Standartga to'g'rilandi:\n" + "\n".join(f"  • {html.escape(x)}" for x in adjust[:20])
    if notes and not edited:
        extra += "\n📝 Izoh bo'yicha:\n" + "\n".join(f"  • {html.escape(x)}" for x in notes[:20])
    kb = shipped_kb(order_id)
    sent = 0
    for m in database.announce_msgs(order_id):
        try:
            await bot.edit_message_text(f"{m['text']}\n\n{extra}", chat_id=m["chat_id"], message_id=m["message_id"],
                                        reply_markup=None if m["chat_id"] in config.WORKER_IDS else kb)      # ishchiga tugmalar ko'rsatilmaydi
            sent += 1
        except Exception as e:                      # "message is not modified" yoki xabar o'chirilgan — muhim emas
            logger.debug("Xabarni yangilab bo'lmadi: %s", e)
    if auto and not database.announce_msgs(order_id):      # e'lon xabari yo'q bo'lsa ham adminlar bilsin
        for admin_id in config.ADMIN_IDS:
            try:
                await bot.send_message(admin_id, extra, reply_markup=kb)
            except Exception:
                logger.exception("Adminga (%s) xabar yuborib bo'lmadi", admin_id)


def shipped_kb(order_id: str):
    """Otgruzka qilingan zakaz xabari tugmalari: nakladnoy PDF + ilovada ochib o'zgartirish."""
    kb = InlineKeyboardBuilder()
    kb.button(text="🧾 Nakladnoy (PDF)", callback_data=f"inv:{order_id}")
    if config.WEBAPP_URL:
        kb.button(text="✏️ Otgruzkani o'zgartirish",
                  web_app=WebAppInfo(url=f"{config.WEBAPP_URL}/?order={order_id}"))
    kb.adjust(1)
    return kb.as_markup()


def invoice_kb(order_id: str):
    kb = InlineKeyboardBuilder()
    kb.button(text="🧾 Nakladnoy (PDF)", callback_data=f"inv:{order_id}")
    return kb.as_markup()


@router.callback_query(F.data.startswith("inv:"), IsAdmin())
async def cb_invoice(callback: CallbackQuery):
    """Nakladnoy PDF ni shu chatga yuboradi."""
    import invoice
    from aiogram.types import BufferedInputFile
    order_id = callback.data.split(":", 1)[1]
    await callback.answer("⏳ Nakladnoy tayyorlanmoqda...")
    try:
        pdf, name = await invoice.build_invoice(order_id)
    except Exception as e:
        logger.exception("Nakladnoy yasab bo'lmadi")
        await callback.message.answer(f"❌ Nakladnoy tayyorlanmadi: {html.escape(str(e))}")
        return
    await callback.message.answer_document(BufferedInputFile(pdf, filename=name), caption=f"🧾 {name[:-4].replace('_', ' ')}")
    database.log(callback.from_user.id, "invoice_sent", {"order": order_id})


@router.callback_query(F.data.startswith(("ship_ok:", "ship_new:")), IsAdmin())
async def cb_ship_ok(callback: CallbackQuery):
    promote = callback.data.startswith("ship_new:")      # yangi zakaz: avtomatik «Собран» ga o'tadi
    order_id = callback.data.split(":", 1)[1]

    async with autoship.order_lock(order_id):
        rec = database.ship_get(order_id)
        if rec and rec["status"] == "done":
            await callback.answer("Bu buyurtma allaqachon otgruzka qilingan.", show_alert=True)
            await mark_shipped(getattr(callback, "bot", None), order_id, rec.get("demand_name") or "?")   # eskirgan xabarni tuzatamiz
            return
        await callback.answer("⏳ Otgruzka yaratilmoqda...")
        try:
            demand = await autoship.create_shipment(order_id, promote=promote)
        except autoship.ShippingSkip as skip:
            text = ("Bu buyurtmaga allaqachon otgruzka bog'langan." if skip.reason == "has_demand"
                    else f"Buyurtma endi «{html.escape(config.SHIP_TRIGGER_STATE)}» holatida emas — otgruzka qilinmadi.")
            await _finish(callback, f"ℹ️ {text}")
            return
        except (autoship.ShippingError, api.MoySkladError) as e:
            await callback.message.answer(f"❌ Otgruzka yaratilmadi:\n{html.escape(str(e))}")
            return
        except Exception as e:
            logger.exception("Otgruzka yaratishda kutilmagan xato")
            await callback.message.answer(f"❌ Kutilmagan xato: {html.escape(str(e))}")
            return

        name = demand.get("name", "?")
        if rec is None:
            database.ship_claim(order_id)
        database.ship_set_status(order_id, "done", name)
        database.log(callback.from_user.id, "shipment_created", {"order": order_id, "demand": name})
        adj = demand.get("_adjustments") or []
        notes = demand.get("_notes") or []
        await _finish(
            callback,
            f"✅ <b>Otgruzka №{html.escape(str(name))} yaratildi</b> — holati «{html.escape(demand.get('_state') or config.SHIP_DEMAND_STATE)}»."
            + ("\n📏 Standartga to'g'rilandi:\n" + "\n".join(f"  • {html.escape(x)}" for x in adj[:20]) if adj else "")
            + ("\n📝 Izoh bo'yicha:\n" + "\n".join(f"  • {html.escape(x)}" for x in notes[:20]) if notes else ""),
            markup=invoice_kb(order_id),
        )
        await mark_shipped(getattr(callback, "bot", None), order_id, name, demand.get("_state"), adjust=adj, notes=notes)          # boshqa adminlardagi nusxalar ham yangilanadi


@router.callback_query(F.data.startswith("ship_no:"), IsAdmin())
async def cb_ship_no(callback: CallbackQuery):
    order_id = callback.data.split(":", 1)[1]
    rec = database.ship_get(order_id)
    if rec and rec["status"] == "done":
        await callback.answer("Bu buyurtma allaqachon otgruzka qilingan.", show_alert=True)
        return
    if rec is None:
        database.ship_claim(order_id)
    database.ship_set_status(order_id, "rejected")
    await callback.answer("Rad etildi")
    await _finish(callback, "❌ Rad etildi — otgruzka yaratilmadi.")


# ----------------------------------------------------------------------
# Webhook boshqaruvi
# ----------------------------------------------------------------------
def _webhook_url() -> str:
    return f"{config.WEBAPP_URL}/ms-webhook?secret={config.WEBHOOK_SECRET}"


def _mask(url: str) -> str:
    return url.replace(config.WEBHOOK_SECRET, "***") if config.WEBHOOK_SECRET else url


def _ours(row: dict) -> bool:
    return bool(config.WEBAPP_URL) and (row.get("url") or "").startswith(f"{config.WEBAPP_URL}/ms-webhook")


@router.message(Command("otgruzka_qayta"), IsAdmin())
async def cmd_ship_retry(message: Message, command: CommandObject | None = None):
    """MoySklad band bo'lgani (429) tufayli tayyorlanmagan otgruzkalar.
    /otgruzka_qayta <id> ... — shu zakazlar darrov qayta tekshiriladi.
    /otgruzka_qayta — avval RO'YXAT ko'rsatiladi (navbat + so'nggi 2 kunda «Собран» bo'lib otgruzkasi yo'qlar),
    tugma bosilgandan keyingina tekshiriladi. Otgruzka baribir har bir zakazning o'z tasdiqlash tugmasi bilan yaratiladi."""
    from webapp import ship_api
    ids = [x for x in ((command.args if command else "") or "").replace(",", " ").split() if len(x) >= 30]
    if ids:
        await _run_retry(message, ids)
        return
    queue = [r["order_id"] for r in ship_api.retry_list()]
    found: list[dict] = []
    try:
        found = await autoship.collected_without_demand(days=2)
    except Exception as e:
        await message.answer(f"⚠️ «Собран» zakazlarni o'qib bo'lmadi: {html.escape(str(e))}")
    known = {o["id"] for o in found}
    todo = [o["id"] for o in found] + [q for q in queue if q not in known]
    if not todo:
        await message.answer("✅ Tayyorlanmay qolgan otgruzka yo'q (navbat bo'sh, so'nggi 2 kunda «Собран» da "
                             "otgruzkasiz zakaz ham yo'q).")
        return
    _RETRY_PICK[message.chat.id] = todo
    lines = [f"🔁 Qayta tekshiriladigan zakazlar: {len(todo)} ta\n"]
    for o in found[:25]:
        lines.append(f"• №{html.escape(o['name'])} — {html.escape(o['agent'])}, {html.escape(o['moment'])}, "
                     f"{o['sum']:,.0f} so'm".replace(",", " "))
    extra = [q for q in queue if q not in known]
    if extra:
        lines.append(f"• navbatdan yana {len(extra)} ta (MoySklad o'qib bo'lmagan)")
    if len(found) > 25:
        lines.append(f"… va yana {len(found) - 25} ta")
    lines.append("\nTugmani bossangiz, har biri uchun tasdiqlash xabari keladi. Otgruzka faqat o'sha xabardagi "
                 "tugma bilan yaratiladi.")
    kb = InlineKeyboardBuilder()
    kb.button(text=f"✅ Tekshirish ({len(todo)} ta)", callback_data="srq:go")
    kb.button(text="❌ Bekor", callback_data="srq:no")
    kb.adjust(2)
    await message.answer("\n".join(lines), reply_markup=kb.as_markup())


_RETRY_PICK: dict[int, list[str]] = {}


@router.callback_query(F.data.startswith("srq:"), IsAdmin())
async def cb_ship_retry(callback: CallbackQuery):
    todo = _RETRY_PICK.pop(callback.message.chat.id, None)
    if callback.data == "srq:no" or not todo:
        await callback.message.edit_text("Bekor qilindi." if callback.data == "srq:no"
                                         else "Ro'yxat eskirgan, /otgruzka_qayta ni qayta yuboring.")
        await callback.answer()
        return
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Tekshirilmoqda…")
    await _run_retry(callback.message, todo)


async def _run_retry(message: Message, todo: list[str]) -> None:
    from webapp import ship_api
    await message.answer(f"🔁 {len(todo)} ta zakaz qayta tekshirilmoqda… Natija alohida xabar bo'lib keladi.")
    await ship_api.retry_orders(message.bot, todo)
    left = [r for r in ship_api.retry_list() if r["order_id"] in todo]
    if left:
        await message.answer(f"⏳ Hali tekshirib bo'lmadi: {len(left)} ta. MoySklad band — bot o'zi har 15 daqiqada yana urinadi.")
    else:
        await message.answer("✅ Hammasi tekshirildi.")


@router.message(Command("shablonlar"), IsAdmin())
async def cmd_templates(message: Message):
    """Nakladnoy uchun MoySklad chop etish shakllari ro'yxati (INVOICE_TEMPLATE shundan tanlanadi)."""
    try:
        rows = await api.list_print_templates("demand")
    except api.MoySkladError as e:
        await message.answer(f"⚠️ {html.escape(str(e))}")
        return
    lines = [f"<b>🖨 Otgruzka chop etish shakllari</b>\nHozirgi: <code>{html.escape(config.INVOICE_TEMPLATE)}</code>\n"]
    for r in sorted(rows, key=lambda t: not t.get("custom")):
        lines.append(f"{'⭐ o‘zingizniki' if r.get('custom') else '•'} <code>{html.escape(r['name'])}</code>")
    lines.append("\nKerakli nomni Render'da <code>INVOICE_TEMPLATE</code> ga yozing.")
    await message.answer("\n".join(lines))


@router.message(Command("webhook"), IsAdmin())
async def cmd_webhook(message: Message):
    try:
        rows = await api.list_webhooks()
    except api.MoySkladError as e:
        await message.answer(f"⚠️ {html.escape(str(e))}")
        return
    if not rows:
        await message.answer("MoySklad'da webhook yo'q. Yoqish uchun: /webhook_on")
        return
    lines = ["<b>🔗 MoySklad webhook'lari:</b>"]
    for r in rows:
        mark = "✅" if _ours(r) else "•"
        lines.append(f"{mark} {r.get('entityType')} / {r.get('action')} — "
                     f"{'yoqilgan' if r.get('enabled', True) else 'o‘chirilgan'}\n"
                     f"   <code>{html.escape(_mask(r.get('url', '')))}</code>")
    await message.answer("\n".join(lines))


@router.message(Command("webhook_on"), IsAdmin())
async def cmd_webhook_on(message: Message):
    if not config.WEBAPP_URL or not config.WEBHOOK_SECRET:
        await message.answer(
            "⚠️ Avval Render → Environment ga shularni qo'shing:\n"
            "• <code>WEBHOOK_SECRET</code> — harf va raqamlardan iborat uzun maxfiy so'z\n"
            "• <code>WEBAPP_URL</code> — masalan <code>https://moysklad-bot.onrender.com</code> "
            "(Render odatda o'zi beradi)\n"
            "So'ng botni qayta ishga tushirib, yana /webhook_on yuboring."
        )
        return
    url = _webhook_url()
    try:
        existing = await api.list_webhooks()
        done = []
        for action in ("UPDATE", "CREATE"):
            if any(r.get("url") == url and r.get("action") == action
                   and r.get("entityType") == "customerorder" for r in existing):
                done.append(f"{action} (allaqachon bor)")
                continue
            await api.create_webhook(url, action, "customerorder")
            done.append(f"{action} ✅")
    except api.MoySkladError as e:
        await message.answer(f"❌ Webhook yoqilmadi:\n{html.escape(str(e))}")
        return
    await message.answer("🔗 Webhook yoqildi (buyurtmalar): " + ", ".join(done) +
                         f"\nManzil: <code>{html.escape(_mask(url))}</code>")


@router.message(Command("webhook_off"), IsAdmin())
async def cmd_webhook_off(message: Message):
    try:
        rows = [r for r in await api.list_webhooks() if _ours(r)]
        for r in rows:
            await api.delete_webhook(r["meta"]["href"].rsplit("/", 1)[-1])
    except api.MoySkladError as e:
        await message.answer(f"❌ {html.escape(str(e))}")
        return
    await message.answer(f"🔌 O'chirildi: {len(rows)} ta webhook. Avto-otgruzka to'xtadi.")


# ----------------------------------------------------------------------
# Manzil o'zgarganda webhook'ni avtomatik ko'chirish
# ----------------------------------------------------------------------
async def sync_webhooks() -> str:
    """Bot manzili (WEBAPP_URL) o'zgargan bo'lsa, MoySklad webhook'larini yangi manzilga ko'chiradi.

    Faqat bizning maxfiy so'zimiz (WEBHOOK_SECRET) yozilgan webhook'larga tegadi va faqat ular avval
    yoqilgan bo'lsa ishlaydi (/webhook_off qilingan bo'lsa, hech narsa yoqilmaydi). Masalan, server
    ko'chganda yoki Cloudflare tunneli yangi manzil berganda eski manzildagi webhook'lar o'rniga yangisi qo'yiladi.
    Qaytaradi: nima qilinganini qisqa matn (log uchun).
    """
    if not config.WEBAPP_URL or not config.WEBHOOK_SECRET:
        return "o'tkazib yuborildi (WEBAPP_URL yoki WEBHOOK_SECRET yo'q)"
    marker = f"/ms-webhook?secret={config.WEBHOOK_SECRET}"
    rows = await api.list_webhooks()
    mine = [r for r in rows if marker in (r.get("url") or "")]
    if not mine:
        return "o'tkazib yuborildi (webhook yoqilmagan)"
    url = _webhook_url()
    stale = [r for r in mine if r.get("url") != url]
    if not stale:
        return "manzil o'zgarmagan"
    created = 0
    for action in ("UPDATE", "CREATE"):
        if any(r.get("url") == url and r.get("action") == action
               and r.get("entityType") == "customerorder" for r in mine):
            continue
        await api.create_webhook(url, action, "customerorder")
        created += 1
    for r in stale:
        await api.delete_webhook(r["meta"]["href"].rsplit("/", 1)[-1])
    return f"yangi manzilga ko'chirildi: {created} ta yaratildi, {len(stale)} ta eskisi o'chirildi"
