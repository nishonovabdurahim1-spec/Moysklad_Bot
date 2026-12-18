"""handlers/viloyat_chat.py — viloyat yuk xati RASMI chatda: lug'at bo'yicha o'qish, tushunmaganini qadamma-qadam o'rgatish.

Oldin chatdagi har qanday rasm umumiy buyurtma oqimiga tushardi: qisqa nomlar («КОШИК КИЧ») MoySklad'dan to'g'ridan-to'g'ri
izlanar va topilmay, HAR BIR tovar uchun «o'tkazib yuborasizmi?» deb so'rardi. Endi:
  1. rasm yuk xati sifatida o'qiladi (waybill) va viloyat lug'ati (viloyat.preview) bilan moslashtiriladi;
  2. lug'atda bor tovarlar so'ralmaydi — narx va soni bilan tayyor turadi;
  3. faqat tushunilmaganlar so'raladi: o'xshashini tanlaysiz yoki MoySklad tovarini yozib o'rgatasiz (lug'atga saqlanadi,
     keyingi safar so'ralmaydi);
  4. yuk xati bo'lmasa — oddiy buyurtma oqimi o'zgarishsiz ishlaydi (try_handle False qaytaradi).
"""
import logging
import time
import uuid

from aiogram import F, Router
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

import database
import feedup
import moysklad_api as api
import viloyat
import viloyat_doc
import waybill

from .common import IsAdmin, choice_kb, esc, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

_SESS: dict[str, dict] = {}        # sid -> yuk xati seansi
_AWAIT: dict[int, dict] = {}       # user_id -> kutilayotgan matnli javob (tovar nomi / son / kontragent)
_TTL = 6 * 3600
_AWAIT_TTL = 30 * 60
_PER_CHOICES = (1, 2, 3, 5, 6, 10, 12)


def _n(x) -> str:
    x = float(x or 0)
    return str(int(x)) if x.is_integer() else f"{x:,.2f}".rstrip("0").rstrip(".")


def _doc_card(group: str, d: dict) -> str:
    """Yaratilgan nakladnoy haqida to'liq ma'lumot: raqam, sana, tashkilot, ombor, holat, to'lov, tovarlar."""
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone(timedelta(hours=5))).strftime("%d.%m.%Y")
    out = [f"✅ <b>№ {esc(d['name'])}</b>" + (" — 🍰 konditor" if group == "kond" else "")]
    if d.get("date"):
        out.append(f"📅 {esc(d['date'])}" + ("" if d["date"].startswith(today) else f"  ⚠️ bugun emas (bugun {today}) — yuk xatidagi sana"))
    if d.get("org") or d.get("store"):
        out.append(f"🏢 {esc(d.get('org', ''))} · 📦 {esc(d.get('store', ''))}")
    if d.get("state") or d.get("payment"):
        out.append("🏷 " + " · ".join(esc(x) for x in (d.get("state"), d.get("payment")) if x))
    for it in d.get("items", []):
        out.append(f"• {esc(it['name'])} — {_n(it['qty'])} × {_n(it['price'])} = {_n(it['sum'])}")
    out.append(f"💰 Jami: <b>{_n(d['sum'])}</b> so'm ({d['n']} qator)")
    out.append("🔎 MoySklad'da qidirish: raqami yoki kontragent nomi bo'yicha.")
    return "\n".join(out)


def _name_of(raw: str) -> str:
    ln = feedup.parse_lines(raw)
    return ln[0]["name"] if ln else raw


def _purge() -> None:
    now = time.time()
    for k in [k for k, s in _SESS.items() if now - s["created"] > _TTL]:
        del _SESS[k]
    for u in [u for u, a in _AWAIT.items() if now - a["t"] > _AWAIT_TTL]:
        del _AWAIT[u]


def _remember_branch(s: dict, agent_name: str) -> None:
    """Filial -> kontragent moslikni lug'atga yozadi: keyingi safar (masalan «НАВОИЙ» -> «Кокон Навои») so'ralmaydi."""
    alias = (s.get("branch0") or "").strip()
    if not alias or not agent_name:
        return
    database.vil_branch_set(alias, agent_name)
    viloyat.clear_cache()
    s["note"] = f"🧠 Eslab qoldim: {alias} → {agent_name}"


def _set_await(user_id: int, sid: str, stage: str, **extra) -> None:
    _AWAIT[user_id] = {"sid": sid, "stage": stage, "t": time.time(), **extra}


# ----------------------------------------------------------------------
# Kirish: zakaz.py rasmni shu yerga beradi
# ----------------------------------------------------------------------
async def try_handle(message: Message, image_b64: str, media_type: str) -> bool:
    """Rasm yuk xati bo'lsa — viloyat oqimini boshlaydi va True qaytaradi; aks holda False (oddiy oqim davom etadi)."""
    try:
        wb = await waybill.read(image_b64, media_type)
    except Exception:
        logger.info("Rasm yuk xati sifatida o'qilmadi — oddiy buyurtma oqimiga o'tiladi", exc_info=True)
        return False
    try:
        res = await viloyat.preview(wb["branch"], wb["text"])
    except Exception:
        logger.exception("Viloyat tahlili bajarilmadi — oddiy oqimga o'tiladi")
        return False
    lines = res["lines"]
    known = sum(1 for ln in lines if ln["status"] in ("ok", "maybe", "bad"))
    if not lines or (known / len(lines) < 0.4 and not res["agent"]):
        return False        # lug'atga o'xshamaydi — bu oddiy buyurtma
    _purge()
    sid = uuid.uuid4().hex[:8]
    _SESS[sid] = {"user": message.from_user.id, "created": time.time(), "branch": wb["branch"], "date": wb["date"],
                  "text": wb["text"], "branch0": wb["branch"], "learn": False, "note": "", "picks": {}, "skipped": set(),
                  "agent_id": None, "done": {}, "busy": False,
                  "warnings": wb.get("warnings") or []}
    _AWAIT.pop(message.from_user.id, None)
    await message.answer(f"📋 Yuk xati o'qildi: {len(lines)} qator. Tekshirayapman…")
    await _send(message, sid)
    return True


# ----------------------------------------------------------------------
# Ko'rinish
# ----------------------------------------------------------------------
async def _view(sid: str, user_id: int) -> tuple[str, object]:
    s = _SESS[sid]
    res = await viloyat.preview(s["branch"], s["text"], s["picks"], s["agent_id"])
    s["res"] = res
    if s["learn"] and res["agent"]:      # kontragentni foydalanuvchi o'zi yozgan va endi topildi — eslab qolamiz
        s["learn"] = False
        _remember_branch(s, res["agent"]["name"])
    lines = res["lines"]
    live = [(i, ln) for i, ln in enumerate(lines) if ln["raw"] not in s["skipped"]]
    ok = [ln for _, ln in live if ln["status"] == "ok"]
    problems = [(i, ln) for i, ln in live if ln["status"] != "ok"]

    head = ["📋 <b>Viloyat nakladnoyi</b>", f"🏷 Filial: <b>{esc(s['branch'] or '—')}</b>"]
    if s["date"]:
        head.append(f"📅 Sana: {esc(s['date'])}")
    agent = res["agent"]
    head.append(f"🏪 Kontragent: <b>{esc(agent['name'])}</b>" if agent else "🏪 Kontragent: ⚠️ aniqlanmadi")
    if s["note"]:
        head.append(esc(s["note"]))
        s["note"] = ""
    if s["warnings"]:
        head += ["", "⚠️ <b>Rasmni o'qishda e'tibor bering:</b>"] + [f"• {esc(w)}" for w in s["warnings"][:3]]

    body = []
    for ln in ok:
        for p in ln["products"]:
            body.append(f"• {esc(p['name'])}: {_n(p['qty'])} × {_n(p['price'])} = {_n(p['sum'])}")
    shown, size = [], 0
    for row in body:
        size += len(row) + 1
        if size > 2600:
            shown.append(f"… va yana {len(body) - len(shown)} ta qator")
            break
        shown.append(row)
    parts = ["\n".join(head)]
    if shown:
        parts.append(f"✅ <b>Tayyor: {len(ok)} qator</b>\n" + "\n".join(shown) + f"\n💰 Jami: <b>{_n(res['total'])}</b> so'm")
    if s["skipped"]:
        parts.append(f"⏭ Tashlab ketilgan: {len(s['skipped'])} ta")
    zero = [p["name"] for ln in ok for p in ln["products"] if not p["price"]]
    if zero:
        parts.append("⚠️ Narxi 0: " + ", ".join(esc(z) for z in zero[:5]))

    opts: list[tuple[str, str]] = []
    if not agent:
        cands = res["agents"]
        if cands:
            parts.append("❓ Qaysi kontragent? Tanlang yoki nomini yozing:")
            opts += [(f"🏪 {c['name']}", f"va:{sid}:{k}") for k, c in enumerate(cands[:6])]
        else:
            parts.append(f"❓ «{esc(s['branch'])}» bo'yicha kontragent topilmadi.\n"
                         "Kontragent nomini yozing — to'liq bo'lmasa ham bo'ladi (masalan, bitta so'zi), "
                         "bot o'xshashlarini tugma qilib chiqaradi.")
        _set_await(user_id, sid, "agent")
    elif problems:
        i, ln = problems[0]
        name = _name_of(ln["raw"])
        more = f" (yana {len(problems) - 1} ta kutmoqda)" if len(problems) > 1 else ""
        if ln["status"] == "maybe":
            parts.append(f"❓ <b>«{esc(name)}»</b> ({_n(ln['qty'])}) — qaysi tovar?{more}")
            opts += [(f"{c['alias']} ({c['score'] * 100:.0f}%)", f"vp:{sid}:{i}:{k}") for k, c in enumerate(ln["candidates"][:5])]
            opts.append(("➕ Boshqa tovar (o'zim yozaman)", f"vt:{sid}:{i}"))
            _AWAIT.pop(user_id, None)
        elif ln["status"] == "noqty":
            parts.append(f"❓ <b>«{esc(name)}»</b> — miqdori o'qilmadi.{more}")
        else:
            why = "lug'atda yo'q" if ln["status"] == "none" else esc(ln.get("error") or "MoySklad tovari topilmadi")
            parts.append(f"❓ <b>«{esc(name)}»</b> ({_n(ln['qty'])}) — {why}.{more}\n"
                         f"MoySklad'dagi tovar nomini yozing (yoki bir qismini) — men izlayman va eslab qolaman.")
            _set_await(user_id, sid, "product", raw=ln["raw"], alias=name)
        opts.append(("⏭ Tashlab ketish", f"vs:{sid}:{i}"))
    elif ok:
        parts.append("Hammasi aniq. Yaratamizmi?")
        opts.append((f"✅ Nakladnoy yaratish ({len(ok)} qator)", f"vc:{sid}"))
        _AWAIT.pop(user_id, None)
    else:
        parts.append("Yaratiladigan qator qolmadi.")
        _AWAIT.pop(user_id, None)
    opts.append(("✏️ O'qilgan matnni tahrirlash", f"ve:{sid}"))
    opts.append(("❌ Bekor qilish", f"vx:{sid}"))
    return "\n\n".join(parts), choice_kb(opts)


async def _send(message: Message, sid: str) -> None:
    text, kb = await _view(sid, _SESS[sid]["user"])
    await message.answer(text, reply_markup=kb)


async def _edit(callback: CallbackQuery, sid: str) -> None:
    text, kb = await _view(sid, callback.from_user.id)
    await safe_edit(callback.message, text, kb)


def _sess(callback: CallbackQuery, sid: str) -> dict | None:
    s = _SESS.get(sid)
    if not s or s["user"] != callback.from_user.id:
        return None
    return s


# ----------------------------------------------------------------------
# Tugmalar
# ----------------------------------------------------------------------
@router.callback_query(F.data.startswith("va:"))
async def cb_agent(callback: CallbackQuery):
    _, sid, k = callback.data.split(":")
    s = _sess(callback, sid)
    cands = (s or {}).get("res", {}).get("agents") or []
    if not s or not k.isdigit() or int(k) >= len(cands):
        await callback.answer("Muddati o'tdi, rasmni qayta yuboring.", show_alert=True)
        return
    s["agent_id"] = cands[int(k)]["id"]
    _remember_branch(s, cands[int(k)]["name"])
    await callback.answer("Tanlandi ✅")
    # Qayta tekshirish ~10 soniya oladi: eski tugmalarni darrov olib tashlaymiz, aks holda ish tugagandek ko'rinadi
    await safe_edit(callback.message, f"🏪 Kontragent tanlandi: <b>{esc(cands[int(k)]['name'])}</b>\n"
                                      "⏳ Nakladnoy tekshirilmoqda… Keyin «✅ Nakladnoy yaratish» tugmasi chiqadi.")
    await _edit(callback, sid)


@router.callback_query(F.data.startswith("vp:"))
async def cb_pick(callback: CallbackQuery):
    _, sid, i, k = callback.data.split(":")
    s = _sess(callback, sid)
    try:
        ln = s["res"]["lines"][int(i)]
        alias = ln["candidates"][int(k)]["alias"]
    except (TypeError, KeyError, IndexError, ValueError):
        await callback.answer("Muddati o'tdi, rasmni qayta yuboring.", show_alert=True)
        return
    s["picks"][ln["raw"]] = alias
    # Tanlovni lug'atga yozamiz: keyingi safar shu yozuv (masalan rasmdan «КОНЧИК КИЧ» deb o'qilgan) so'ralmaydi
    name = _name_of(ln["raw"])
    src = next((a for a in database.vil_items_all() if a["alias"] == alias), None)
    if src and src.get("product") and viloyat.key(name) != viloyat.key(alias):
        _save_alias(name, src["product"], float(src.get("per") or 1))
        s["note"] = f"🧠 Eslab qoldim: {name} → {src['product']}"
    await callback.answer("Tanlandi ✅")
    await _edit(callback, sid)


@router.callback_query(F.data.startswith("vs:"))
async def cb_skip(callback: CallbackQuery):
    _, sid, i = callback.data.split(":")
    s = _sess(callback, sid)
    try:
        if i == "-1":       # o'rgatish paytidagi «Tashlab ketish»: hozir so'ralayotgan qator
            aw = _AWAIT.get(callback.from_user.id)
            raw = aw["raw"] if aw and aw["sid"] == sid else None
            if raw is None:
                raise KeyError(i)
        else:
            raw = s["res"]["lines"][int(i)]["raw"]
        s["skipped"].add(raw)
    except (TypeError, KeyError, IndexError, ValueError):
        await callback.answer("Muddati o'tdi, rasmni qayta yuboring.", show_alert=True)
        return
    await callback.answer("Tashlab ketildi")
    await _edit(callback, sid)


@router.callback_query(F.data.startswith("vt:"))
async def cb_teach(callback: CallbackQuery):
    """«Boshqa tovar»: foydalanuvchi MoySklad tovar nomini yozadi."""
    _, sid, i = callback.data.split(":")
    s = _sess(callback, sid)
    try:
        ln = s["res"]["lines"][int(i)]
    except (TypeError, KeyError, IndexError, ValueError):
        await callback.answer("Muddati o'tdi, rasmni qayta yuboring.", show_alert=True)
        return
    name = _name_of(ln["raw"])
    _set_await(callback.from_user.id, sid, "product", raw=ln["raw"], alias=name)
    await callback.answer()
    await callback.message.answer(f"✍️ «{esc(name)}» uchun MoySklad'dagi tovar nomini yozing (yoki bir qismini).")


@router.callback_query(F.data.startswith("vq:"))
async def cb_product(callback: CallbackQuery):
    """Qidiruv natijasidan tovar tanlandi -> «1 dona = nechta?» deb so'raladi."""
    _, sid, k = callback.data.split(":")
    aw = _AWAIT.get(callback.from_user.id)
    if not aw or aw["sid"] != sid or aw.get("stage") != "choose" or not k.isdigit() or int(k) >= len(aw["options"]):
        await callback.answer("Muddati o'tdi, qaytadan boshlang.", show_alert=True)
        return
    prod = aw["options"][int(k)]
    _set_await(callback.from_user.id, sid, "per", raw=aw["raw"], alias=aw["alias"], product=prod["name"])
    await callback.answer()
    kb = choice_kb([(str(n), f"vn:{sid}:{n}") for n in _PER_CHOICES] + [("⏭ Tashlab ketish", f"vs:{sid}:-1")])
    await safe_edit(callback.message,
                    f"📦 Tanlandi: <b>{esc(prod['name'])}</b>\n\n«{esc(aw['alias'])}» yuk xatida 1 ga teng bo'lsa, "
                    f"MoySklad'da nechta bo'ladi? (odatda 1; masalan 1 quti = 3 dona bo'lsa — 3).\nTugmani bosing yoki sonni yozing.", kb)


def _save_alias(alias: str, product: str, per: float) -> None:
    old = next((a for a in database.vil_items_all() if viloyat.key(a["alias"]) == viloyat.key(alias)), None)
    database.vil_item_set(old["alias"] if old else alias, product, per, old["price"] if old else None,
                          old.get("note") if old else None, viloyat.group_of_products(product))
    viloyat.clear_cache()


@router.callback_query(F.data.startswith("vn:"))
async def cb_per(callback: CallbackQuery):
    _, sid, n = callback.data.split(":")
    aw = _AWAIT.get(callback.from_user.id)
    if not aw or aw["sid"] != sid or aw.get("stage") != "per" or not _SESS.get(sid):
        await callback.answer("Muddati o'tdi, qaytadan boshlang.", show_alert=True)
        return
    _save_alias(aw["alias"], aw["product"], float(n))
    _AWAIT.pop(callback.from_user.id, None)
    await callback.answer("Eslab qoldim ✅")
    await safe_edit(callback.message, f"🧠 Eslab qoldim: «{esc(aw['alias'])}» → {esc(aw['product'])} (×{n})")
    await _send(callback.message, sid)


@router.callback_query(F.data.startswith("ve:"))
async def cb_edit(callback: CallbackQuery):
    """Rasmdan noto'g'ri o'qilgan nom/sonni foydalanuvchi o'zi to'g'rilaydi: matnni tahrirlab qaytaradi."""
    sid = callback.data.split(":", 1)[1]
    s = _sess(callback, sid)
    if not s:
        await callback.answer("Muddati o'tdi, rasmni qayta yuboring.", show_alert=True)
        return
    _set_await(callback.from_user.id, sid, "edit")
    await callback.answer()
    await callback.message.answer("✏️ Rasmdan o'qilgan matn (har qatorda «nom son»). Xatosini to'g'rilab, <b>to'liq matnni</b> qaytarib yuboring:\n\n"
                                  f"<code>{esc(s['text'])}</code>")


@router.callback_query(F.data.startswith("vx:"))
async def cb_cancel(callback: CallbackQuery):
    sid = callback.data.split(":", 1)[1]
    if _sess(callback, sid):
        _SESS.pop(sid, None)
    _AWAIT.pop(callback.from_user.id, None)
    await safe_edit(callback.message, "❌ Bekor qilindi.")
    await callback.answer()


@router.callback_query(F.data.startswith("vc:"))
async def cb_create(callback: CallbackQuery):
    sid = callback.data.split(":", 1)[1]
    s = _sess(callback, sid)
    if not s or "res" not in s:
        await callback.answer("Muddati o'tdi, rasmni qayta yuboring.", show_alert=True)
        return
    if s["busy"]:
        await callback.answer("⏳ Yaratilmoqda, kuting...")
        return
    res = s["res"]
    if not res["agent"]:
        await callback.answer("Avval kontragentni tanlang.", show_alert=True)
        return
    live = [ln for ln in res["lines"] if ln["raw"] not in s["skipped"]]
    if any(ln["status"] != "ok" for ln in live):
        await callback.answer("Hali hal qilinmagan qatorlar bor.", show_alert=True)
        return
    s["busy"] = True            # await dan OLDIN — ikkinchi bosish o'tib ketmasin
    await callback.answer("⏳ Yaratilmoqda...")
    errors = []
    try:
        for g in ("vil", "kond"):
            lines = [ln for ln in live if ln["grp"] == g]
            if not lines or g in s["done"]:
                continue
            try:
                s["done"][g] = await viloyat_doc.create_group(g, lines, res["agent"], s["date"], callback.from_user.id,
                                                              getattr(callback.from_user, "full_name", "") or str(callback.from_user.id))
            except viloyat_doc.DocError as e:
                errors.append(f"{'Konditor' if g == 'kond' else 'Oddiy'} tovarlar: {e}")
            except Exception as e:
                logger.exception("Viloyat hujjatini yaratishda xato")
                errors.append(f"{'Konditor' if g == 'kond' else 'Oddiy'} tovarlar: {e}")
    finally:
        s["busy"] = False
    lines_out = [_doc_card(g, d) for g, d in s["done"].items()]
    if errors:
        lines_out += ["", "❌ Yaratilmadi:"] + [f"• {esc(e)}" for e in errors] + ["", "Qayta bosib urinib ko'rishingiz mumkin (yaratilgani takrorlanmaydi)."]
        text, kb = await _view(sid, callback.from_user.id)
        await callback.message.answer("\n".join(lines_out))
        await safe_edit(callback.message, text, kb)
        return
    _SESS.pop(sid, None)
    await safe_edit(callback.message, "🎉 <b>Nakladnoy yaratildi!</b>\n🏪 " + esc(res["agent"]["name"]) + "\n\n" + "\n\n".join(lines_out))


# ----------------------------------------------------------------------
# Matnli javoblar (tovar nomi / son / kontragent) — faqat o'rgatish paytida ishlaydi
# ----------------------------------------------------------------------
class _Awaiting(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        aw = _AWAIT.get(message.from_user.id) if message.from_user else None
        return bool(aw and time.time() - aw["t"] <= _AWAIT_TTL)


@router.message(F.text & ~F.text.startswith("/"), _Awaiting())
async def on_answer(message: Message):
    user_id = message.from_user.id
    aw = _AWAIT.get(user_id)           # filtr o'tgach, parallel xabar holatni o'chirib ulgurishi mumkin — KeyError bo'lmasin
    if not aw:
        await message.answer("Muddati o'tdi, yuk xati rasmini qayta yuboring.")
        return
    full = (message.text or "").strip()
    sid, stage, text = aw["sid"], aw["stage"], full[:120]
    if sid not in _SESS:
        _AWAIT.pop(user_id, None)
        await message.answer("Muddati o'tdi, yuk xati rasmini qayta yuboring.")
        return
    if stage == "edit":
        s = _SESS[sid]
        s["text"], s["picks"], s["skipped"] = full[:4000], {}, set()
        _AWAIT.pop(user_id, None)
        await _send(message, sid)
    elif stage == "agent":
        _SESS[sid]["branch"], _SESS[sid]["agent_id"], _SESS[sid]["learn"] = text, None, True
        await _send(message, sid)
    elif stage in ("product", "choose"):
        try:
            rows = [r for r in await api.search_products(text, limit=8) if not r.get("archived")]
        except api.MoySkladError as e:
            await message.answer(f"⚠️ MoySklad'dan qidirib bo'lmadi: {esc(e)}")
            return
        if not rows:
            await message.answer(f"«{esc(text)}» topilmadi. Boshqacha yozing (nomning qisqaroq qismini) yoki «Tashlab ketish» ni bosing.")
            return
        options = [{"name": r.get("name", "?")} for r in rows[:6]]
        _set_await(user_id, sid, "choose", raw=aw["raw"], alias=aw["alias"], options=options)
        kb = choice_kb([(o["name"], f"vq:{sid}:{k}") for k, o in enumerate(options)] + [("⏭ Tashlab ketish", f"vs:{sid}:-1")])
        await message.answer(f"«{esc(aw['alias'])}» qaysi tovar? Tanlang (yoki boshqacha yozing):", reply_markup=kb)
    elif stage == "per":
        try:
            per = float(text.replace(",", "."))
        except ValueError:
            await message.answer("Son yozing (masalan 1 yoki 3), yoki tugmani bosing.")
            return
        if not 0 < per <= 10000:
            await message.answer("Son 0 dan katta bo'lishi kerak.")
            return
        _save_alias(aw["alias"], aw["product"], per)
        _AWAIT.pop(user_id, None)
        await message.answer(f"🧠 Eslab qoldim: «{esc(aw['alias'])}» → {esc(aw['product'])} (×{_n(per)})")
        await _send(message, sid)
