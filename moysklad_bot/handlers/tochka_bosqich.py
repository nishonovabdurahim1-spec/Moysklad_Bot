"""handlers/tochka_bosqich.py — «Точка» qarzini bosqichma-bosqich tartibga solish (faqat adminlar).

Tartib:  /tochka_hisobot -> /tochka_bolish -> /tochka_ortiqcha -> /tochka_taqsimlash -> /tochka_yopish
         (xato bo'lsa: /tochka_qaytarish — faqat «yopish» yaratgan ПКОlarni o'chiradi)
Har bir yozuvchi bosqich avval rejani (soni, summasi, CSV) ko'rsatadi va faqat «✅ Bajarish» bosilgandan keyin ishlaydi;
o'chirish bor bosqichlarda ikkinchi tasdiq so'raladi. Bosilganda MoySklad qayta o'qiladi: reja o'zgargan bo'lsa,
hech narsa qilinmaydi va yangi reja ko'rsatiladi.
Qo'shimcha: sana (2026-01-01) — faqat shu sanadan beri; /tochka_yopish hammasi — qarzga qaramay hammasi.
/tochka_tarix — amallar logi va o'chirilgan/o'zgartirilgan hujjatlar nusxasi. /tochka_kunlik on|off — ertalabki xulosa.
"""
import html
import logging
import time
import uuid

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           InputMediaDocument, Message)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import database
import moysklad_api as api
import tochka_close as tc

from .common import IsAdmin, safe_edit

logger = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

esc = html.escape
_S: dict[str, dict] = {}
_TTL = 3 * 3600
STEP_TITLES = {"bolish": "1️⃣ Bo'lish", "ortiqcha": "2️⃣ Ortiqcha", "taqsimlash": "3️⃣ Taqsimlash", "yopish": "4️⃣ Yopish",
               "qaytarish": "↩️ Qaytarish"}
NEXT = {"bolish": "ortiqcha", "ortiqcha": "taqsimlash", "taqsimlash": "yopish"}
BUSY = "⏳ Boshqa «Точка» ishi bajarilmoqda. Tugashini kuting."


def _kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for row in rows:
        kb.row(*[InlineKeyboardButton(text=t, callback_data=d) for t, d in row])
    return kb.as_markup()


def _purge() -> None:
    now = time.time()
    for k in [k for k, s in _S.items() if now - s["created"] > _TTL]:
        del _S[k]


def _new_sess(user_id: int, **kw) -> dict:
    _purge()
    sid = uuid.uuid4().hex[:8]
    _S[sid] = {"sid": sid, "user": user_id, "created": time.time(), "busy": False, "done": False, **kw}
    return _S[sid]


def _sess(cb: CallbackQuery, sid: str) -> dict | None:
    s = _S.get(sid)
    return s if s and s["user"] == cb.from_user.id else None


def _args(command: CommandObject | None) -> tuple[str, bool, str | None]:
    """-> (sana, hammasini, xato). «2026-01-01», «hammasi» qabul qilinadi."""
    dan, hammasini = tc.DEFAULT_DAN, False
    for t in ((command.args or "") if command else "").split():
        t = t.strip().lower().lstrip("-")
        if t in ("hammasi", "hammasini", "all"):
            hammasini = True
        elif tc.valid_dan(t):
            dan = t
        else:
            return dan, hammasini, f"Tushunmadim: «{esc(t)}». Sana shunday yoziladi: 2026-01-01"
    return dan, hammasini, None


def _progress(msg: Message, head: str):
    last = {"t": 0.0}

    async def say(text: str) -> None:
        if time.time() - last["t"] < 3:
            return
        last["t"] = time.time()
        await safe_edit(msg, f"{head}\n<i>{esc(text)}...</i>")
    return say


async def _send_files(message: Message, files: list[tuple[str, bytes]]) -> None:
    docs = [BufferedInputFile(data, filename=name) for name, data in files]
    if not docs:
        return
    if len(docs) == 1:
        await message.answer_document(docs[0])
        return
    for i in range(0, len(docs), 10):
        await message.answer_media_group([InputMediaDocument(media=d) for d in docs[i:i + 10]])


def _live_note() -> str:
    return "" if config.DEBT_LIVE else "\n\n🧪 <b>Sinov rejimi (DEBT_LIVE=0):</b> tasdiqlansa ham MoySklad'da hech narsa o'zgarmaydi."


# ----------------------------------------------------------------------
# Hisobot
# ----------------------------------------------------------------------
async def _hisobot(message: Message, user_id: int, dan: str) -> None:
    if tc.lock.locked():
        await message.answer(BUSY)
        return
    head = "⏳ MoySklad'dan o'qilmoqda (bir necha daqiqa olishi mumkin)"
    wait = await message.answer(head)
    try:
        async with tc.lock:
            rep = tc.hisobot(await tc.load(dan, _progress(wait, head)))
    except (tc.TochkaCloseError, api.MoySkladError) as e:
        await safe_edit(wait, f"⚠️ MoySklad'dan o'qib bo'lmadi: {esc(str(e))}")
        return
    s = rep["summary"]
    sess = _new_sess(user_id, kind="hisobot", dan=dan)
    counts = {"bolish": s["lumps"], "ortiqcha": s["ortiqcha"], "taqsimlash": s["taqsim"], "yopish": s["yopish"],
              "qaytarish": s["qaytarish"]}
    rows = [[(f"{STEP_TITLES[k]} ({n})", f"tzs:{k}:{sess['sid']}")] for k, n in counts.items() if n]
    rows.append([("🔄 Yangilash", f"tzh:{sess['sid']}")])
    await safe_edit(wait, tc.summary_text(s), _kb(rows))
    await _send_files(message, rep["files"])


@router.message(Command("tochka_hisobot"))
async def cmd_hisobot(message: Message, command: CommandObject):
    dan, _, err = _args(command)
    if err:
        await message.answer(err)
        return
    await _hisobot(message, message.from_user.id, dan)


@router.callback_query(F.data.startswith("tzh:"))
async def cb_refresh(cb: CallbackQuery):
    s = _sess(cb, cb.data.split(":")[1])
    await cb.answer()
    await _hisobot(cb.message, cb.from_user.id, s["dan"] if s else tc.DEFAULT_DAN)


# ----------------------------------------------------------------------
# Bosqich rejasi
# ----------------------------------------------------------------------
async def _show_plan(message: Message, user_id: int, step: str, dan: str, hammasini: bool, prefix: str = "") -> None:
    if tc.lock.locked():
        await message.answer(BUSY)
        return
    head = f"⏳ {STEP_TITLES[step]}: reja tuzilmoqda"
    wait = await message.answer(head)
    try:
        async with tc.lock:
            plan = tc.step_plan(await tc.load(dan, _progress(wait, head)), step, hammasini)
    except (tc.TochkaCloseError, api.MoySkladError) as e:
        await safe_edit(wait, f"⚠️ MoySklad'dan o'qib bo'lmadi: {esc(str(e))}")
        return
    await _plan_message(wait, message, user_id, plan, dan, hammasini, prefix)


async def _plan_message(wait: Message, message: Message, user_id: int, plan: dict, dan: str, hammasini: bool,
                        prefix: str = "") -> None:
    step = plan["step"]
    if not plan["count"]:
        await safe_edit(wait, prefix + f"{STEP_TITLES[step]}: bajariladigan ish yo'q ✅\n\n{plan['text']}")
        if step == "ortiqcha" and "qo'lda" in plan["text"]:
            await _send_files(message, [plan["file"]])
        return
    s = _new_sess(user_id, kind="plan", step=step, dan=dan, hammasini=hammasini, sig=plan["sig"], deletes=plan["deletes"],
                  count=plan["count"], total=plan["total"], second=False)
    await safe_edit(wait, prefix + plan["text"] + _live_note() + "\n\nRo'yxat pastdagi faylda. Bajaraymi?",
                    _kb([[("✅ Bajarish", f"tzo:{s['sid']}")], [("❌ Bekor", f"tzx:{s['sid']}")]]))
    await _send_files(message, [plan["file"]])


def _step_cmd(step: str):
    async def handler(message: Message, command: CommandObject):
        dan, hammasini, err = _args(command)
        if err:
            await message.answer(err)
            return
        if hammasini and step != "yopish":
            await message.answer("«hammasi» faqat /tochka_yopish uchun.")
            return
        await _show_plan(message, message.from_user.id, step, dan, hammasini)
    return handler


for _step in tc.STEPS:
    router.message.register(_step_cmd(_step), Command(f"tochka_{_step}"))


@router.callback_query(F.data.startswith("tzs:"))
async def cb_step(cb: CallbackQuery):
    _, step, sid = cb.data.split(":")
    s = _sess(cb, sid)
    if step not in tc.STEPS:
        await cb.answer()
        return
    await cb.answer()
    await _show_plan(cb.message, cb.from_user.id, step, s["dan"] if s else tc.DEFAULT_DAN, False)


@router.callback_query(F.data.startswith("tzx:"))
async def cb_cancel(cb: CallbackQuery):
    s = _sess(cb, cb.data.split(":")[1])
    if s and s["busy"]:
        await cb.answer("⏳ Bajarilmoqda.")
        return
    _S.pop(cb.data.split(":")[1], None)
    await cb.answer()
    await safe_edit(cb.message, "❌ Bekor qilindi. MoySklad'da hech narsa o'zgarmadi.")


@router.callback_query(F.data.startswith("tzo:"))
async def cb_ok(cb: CallbackQuery):
    sid = cb.data.split(":")[1]
    s = _sess(cb, sid)
    if not s or s.get("kind") != "plan" or s["done"]:
        await cb.answer("Seans eskirgan. Buyruqni qaytadan bering.", show_alert=True)
        return
    if s["busy"]:
        await cb.answer("⏳ Bajarilmoqda.")
        return
    if s["deletes"] and config.DEBT_LIVE:                   # o'chirish bor — ikkinchi tasdiq
        s["second"] = True
        await cb.answer()
        await safe_edit(cb.message, f"⚠️ <b>Ikkinchi tasdiq</b>\n\n{STEP_TITLES[s['step']]}: MoySklad'da <b>{s['deletes']} ta ПКО "
                                    f"o'chiriladi</b>. Har birining nusxasi bot bazasida saqlanadi (/tochka_tarix).\n\nRostdan o'chiraymi?",
                        _kb([[("🗑 Ha, o'chirib bajarish", f"tzg:{sid}")], [("❌ Yo'q", f"tzx:{sid}")]]))
        return
    await _execute(cb, s)


@router.callback_query(F.data.startswith("tzg:"))
async def cb_go(cb: CallbackQuery):
    s = _sess(cb, cb.data.split(":")[1])
    if not s or s.get("kind") != "plan" or s["done"] or not s["second"]:
        await cb.answer("Seans eskirgan. Buyruqni qaytadan bering.", show_alert=True)
        return
    if s["busy"]:
        await cb.answer("⏳ Bajarilmoqda.")
        return
    await _execute(cb, s)


def _result_text(R: tc.Run, plan: dict) -> str:
    title = STEP_TITLES[R.step]
    if not R.live:
        return (f"🧪 <b>Sinov rejimi (DEBT_LIVE=0)</b>: {title} — {plan['count']} ta amal, {tc.money(plan['total'])} so'm "
                "bajarilar edi. Hech narsa o'zgarmadi.")
    lines = [("⚠️" if R.problems or R.stopped else "✅") + f" <b>{title}</b> " + ("to'xtadi" if R.stopped else "tugadi")]
    if R.created:
        lines.append(f"🆕 Yaratildi: {len(R.created)} ta ПКО, jami {tc.money(sum(c['sum'] for c in R.created))} so'm")
    if R.deleted:
        lines.append(f"🗑 O'chirildi: {len(R.deleted)} ta ПКО")
    if R.changed:
        lines.append(f"✏️ O'zgartirildi: {len(R.changed)} ta hujjat")
    if R.skipped:
        lines.append(f"⏭ O'tkazildi: {len(R.skipped)} ta — " + esc(", ".join(R.skipped[:8])) + (" …" if len(R.skipped) > 8 else ""))
    for p in R.problems[:8]:
        lines.append("❗ " + esc(p))
    if R.step in NEXT and not R.stopped:
        lines += ["", f"Keyingi qadam: /tochka_{NEXT[R.step]}"]
    elif R.step == "yopish" and not R.stopped:
        lines += ["", "Tekshirish uchun: /tochka_hisobot · xato bo'lsa: /tochka_qaytarish"]
    return "\n".join(lines)


async def _execute(cb: CallbackQuery, s: dict) -> None:
    if tc.lock.locked():
        await cb.answer(BUSY, show_alert=True)
        return
    s["busy"] = True                                        # await dan OLDIN — ikkinchi bosish o'tib ketmasin
    await cb.answer("⏳ Boshlandi")
    head = f"⏳ {STEP_TITLES[s['step']]}: MoySklad qayta tekshirilmoqda va bajarilmoqda"
    await safe_edit(cb.message, head)
    try:
        async with tc.lock:
            R, plan = await tc.execute(s["step"], dan=s["dan"], hammasini=s["hammasini"], sig=s["sig"], run_id=s["sid"],
                                       user_id=cb.from_user.id, progress=_progress(cb.message, head))
    except (tc.TochkaCloseError, api.MoySkladError) as e:
        s["busy"] = False
        await safe_edit(cb.message, f"❌ {esc(str(e))}\n\nNatijani /tochka_hisobot bilan tekshiring, keyin qayta urinib ko'ring.")
        return
    except Exception as e:
        s["busy"] = False
        logger.exception("«Точка» bosqichida kutilmagan xato")
        await safe_edit(cb.message, f"❌ Kutilmagan xato: {esc(str(e))}\n\nNatijani /tochka_hisobot bilan tekshiring.")
        return
    s["busy"], s["done"] = False, True
    _S.pop(s["sid"], None)
    if R is None:                                           # reja o'zgargan — hech narsa qilinmadi
        await safe_edit(cb.message, "ℹ️ MoySklad'dagi holat reja ko'rsatilgandan beri o'zgardi, hech narsa qilinmadi. "
                                    "Yangi reja quyida.")
        wait = await cb.message.answer("⏳")
        await _plan_message(wait, cb.message, cb.from_user.id, plan, s["dan"], s["hammasini"])
        return
    database.log(cb.from_user.id, f"tochka_{s['step']}", {"run": s["sid"], "done": R.done, "created": len(R.created),
                                                        "deleted": len(R.deleted), "problems": R.problems[:5]})
    await safe_edit(cb.message, _result_text(R, plan))


# ----------------------------------------------------------------------
# Tarix va kunlik xulosa
# ----------------------------------------------------------------------
@router.message(Command("tochka_tarix"))
async def cmd_tarix(message: Message):
    await message.answer("📜 «Точка» bosqichlari: amallar logi va o'chirilgan/o'zgartirilgan hujjatlarning to'liq nusxasi.")
    await _send_files(message, [("tochka_amallar_log.csv", tc.actions_csv()), ("tochka_zaxira_PKO.json", tc.backups_json())])


@router.message(Command("tochka_kunlik"))
async def cmd_kunlik(message: Message, command: CommandObject):
    a = (command.args or "").strip().lower()
    if a in ("on", "yoq", "yoqish", "1"):
        tc.set_daily(True)
    elif a in ("off", "ochir", "o'chir", "0"):
        tc.set_daily(False)
    at = config.TOCHKA_CLOSE_REPORT_AT
    state = "yoqilgan ✅" if tc.daily_enabled() else "o'chiq"
    await message.answer(f"🕘 «Точка» ertalabki xulosasi: <b>{state}</b>" + (f" (har kuni {esc(at)}, faqat ish bo'lsa)" if at else "")
                         + "\nFaqat o'qiladi, hech narsa yozilmaydi.\nYoqish: /tochka_kunlik on · o'chirish: /tochka_kunlik off")
