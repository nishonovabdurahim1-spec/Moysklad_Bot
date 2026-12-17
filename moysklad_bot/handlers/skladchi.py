"""handlers/skladchi.py — skladchi profilini sozlash (faqat adminlar).

/skladchi                 — hozirgi sozlama va yordam
/skladchi qosh 123456789  — skladchi qo'shish (ID: u botga /start yozsa, bot ID sini ko'rsatadi)
/skladchi ochir 123456789 — olib tashlash
/skladchi guruh Хозтовары — ko'rinadigan mahsulot guruhi(lar)i (vergul bilan); «guruh» o'zi — MoySklad guruhlari ro'yxati
/skladchi ombor Asosiy    — ko'rinadigan ombor(lar) nomi (qismi); «ombor -» — barcha omborlar
"""
import html

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

import moysklad_api as api
import sklad
from draft_store import get_catalog

from .common import IsAdmin

router = Router()
router.message.filter(IsAdmin())

HELP = (
    "<b>Sozlash:</b>\n"
    "<code>/skladchi qosh 123456789</code> — skladchi qo'shish\n"
    "<code>/skladchi ochir 123456789</code> — olib tashlash\n"
    "<code>/skladchi guruh Хозтовары</code> — qaysi mahsulot guruhini ko'radi (bir nechta bo'lsa vergul bilan)\n"
    "<code>/skladchi guruh</code> — MoySklad'dagi guruhlar ro'yxati\n"
    "<code>/skladchi ombor Asosiy</code> — qaysi omborni ko'radi (<code>/skladchi ombor -</code> — hammasi)\n\n"
    "ID ni bilish: skladchi botga /start yozsin — bot unga ID sini ko'rsatadi."
)


def _esc(x) -> str:
    return html.escape(str(x), quote=False)


async def _status() -> str:
    ids = sorted(sklad.ids())
    groups, rules = sklad.groups(), sklad.store_rules()
    try:
        stores = [s["name"] for s in sklad.allowed_stores(await get_catalog("store"))]
    except api.MoySkladError:
        stores = []
    lines = ["🧹 <b>Skladchi profili</b>",
             "Mini App'da faqat «Sanash» (tugaganini 0 qiladi) va «Abarot» ni ko'radi. Narx, qarz, zakazlar yopiq.", "",
             "👤 Skladchilar: " + (", ".join(f"<code>{i}</code>" for i in ids) if ids else "— hali yo'q"),
             "📂 Guruh: " + (_esc(", ".join(groups)) if groups else "⚠️ berilmagan — barcha mahsulotlar ko'rinadi"),
             "🏬 Ombor: " + (_esc(", ".join(stores)) if rules and stores else
                            f"⚠️ «{_esc(', '.join(rules))}» ga mos ombor topilmadi" if rules else "barcha omborlar"),
             "", HELP]
    return "\n".join(lines)


@router.message(Command("skladchi"))
async def cmd_skladchi(message: Message, command: CommandObject):
    args = (command.args or "").strip()
    if not args:
        await message.answer(await _status())
        return
    sub, _, rest = args.partition(" ")
    sub, rest = sub.lower().replace("'", "").replace("‘", "").replace("’", ""), rest.strip()

    if sub in ("qosh", "qoshish", "add"):
        if not rest.lstrip("-").isdigit():
            await message.answer("ID raqam bo'lishi kerak, masalan: <code>/skladchi qosh 123456789</code>")
            return
        uid = int(rest)
        import config
        if uid in config.ADMIN_IDS or uid in config.WORKER_IDS:
            await message.answer("Bu ID admin yoki Viloyat ishchisi — skladchi qilib bo'lmaydi.")
            return
        sklad.add_id(uid)
        await message.answer(f"✅ <code>{uid}</code> skladchi bo'ldi. U botga /start yozib, «Ilovani ochish» ni bossin.\n\n"
                             + await _status())
        return

    if sub in ("ochir", "ochirish", "del"):
        if not rest.lstrip("-").isdigit():
            await message.answer("ID raqam bo'lishi kerak, masalan: <code>/skladchi ochir 123456789</code>")
            return
        sklad.remove_id(int(rest))
        await message.answer(f"🗑 <code>{int(rest)}</code> endi skladchi emas.")
        return

    if sub == "guruh":
        if not rest:
            try:
                names = await sklad.top_folders()
            except api.MoySkladError as e:
                await message.answer(f"⚠️ MoySklad guruhlari olinmadi: {_esc(e)}")
                return
            await message.answer("📂 <b>MoySklad'dagi asosiy guruhlar:</b>\n" + ("\n".join("• " + _esc(n) for n in names[:80]) or "— yo'q")
                                 + "\n\nTanlash: <code>/skladchi guruh NOM</code>")
            return
        wanted = [x.strip() for x in rest.split(",") if x.strip()]
        try:
            found = await sklad.matching_folders(wanted)
        except api.MoySkladError as e:
            await message.answer(f"⚠️ MoySklad guruhlari olinmadi: {_esc(e)}")
            return
        if not found:
            await message.answer(f"⚠️ «{_esc(rest)}» nomli guruh MoySklad'da topilmadi. Ro'yxat: <code>/skladchi guruh</code>")
            return
        sklad.set_groups(wanted)
        await message.answer("✅ Guruh saqlandi. Mos keldi: " + _esc(", ".join(f["path"] for f in found[:10])) + "\n\n" + await _status())
        return

    if sub == "ombor":
        if rest in ("-", "hammasi", "barchasi"):
            sklad.set_stores([])
            await message.answer("✅ Endi barcha omborlar ko'rinadi.\n\n" + await _status())
            return
        rules = [x.strip() for x in rest.split(",") if x.strip()]
        try:
            stores = await get_catalog("store")
        except api.MoySkladError as e:
            await message.answer(f"⚠️ Omborlar olinmadi: {_esc(e)}")
            return
        if not rules or not sklad.allowed_stores(stores, rules):
            await message.answer("⚠️ Bunday ombor topilmadi. Omborlar: " + _esc(", ".join(s["name"] for s in stores)))
            return
        sklad.set_stores(rules)
        await message.answer("✅ Ombor saqlandi.\n\n" + await _status())
        return

    await message.answer(HELP)
