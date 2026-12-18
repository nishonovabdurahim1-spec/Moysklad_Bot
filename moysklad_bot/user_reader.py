"""
user_reader.py — tanlangan Telegram guruhlarini SIZNING shaxsiy profilingiz (yoki profillaringiz) orqali
FAQAT O'QIYDI (Telethon).

Bot guruhga qo'shilmaydi. Buning o'rniga bot jarayoni ichida profilingiz bilan ulanadi va tanlangan
guruhlardagi YANGI xabarlarni handlers/guruh.py ga beradi. Bu modul guruhga hech narsa yozmaydi,
xabarlarni «o'qildi» qilmaydi, hech kimni qo'shmaydi.

Sozlamalar (.env / Render Environment):
  TG_API_ID, TG_API_HASH — my.telegram.org → API development tools (barcha profillar uchun bitta)
  TG_SESSION              — 1-profil, telegram_login.py chiqaradigan satr
  TG_SESSION_2, TG_SESSION_3 — ixtiyoriy: 2- va 3-profil (telegram_login.py ni boshqa raqam bilan)
Har bir TG_SESSION* profilga TO'LIQ kirish kaliti: hech kimga bermang, kodga/GitHub'ga yozmang,
faqat Render Environment'da saqlang.

Ikki profil bitta guruhda bo'lsa, bitta xabar ikki marta tekshirilmaydi.
"""
import asyncio
import base64
import logging
from collections import OrderedDict

import config

logger = logging.getLogger(__name__)

_RETRY_DELAYS = (5, 15, 60, 300)
_profiles: dict[int, dict] = {}     # raqam -> {"state", "error", "client", "me_id", "name"}
_seen: "OrderedDict[tuple, None]" = OrderedDict()   # profillararo takrorlanishni oldini olish
_SEEN_MAX = 3000


def sessions() -> list[tuple[int, str]]:
    """[(1, TG_SESSION), (2, TG_SESSION_2), ...] — faqat berilganlari."""
    raw = [config.TG_SESSION, getattr(config, "TG_SESSION_2", ""), getattr(config, "TG_SESSION_3", "")]
    return [(i, s) for i, s in enumerate(raw, start=1) if s]


def configured() -> bool:
    return bool(config.TG_API_ID and config.TG_API_HASH and sessions())


def statuses() -> list[dict]:
    """Har bir profil holati: [{"n", "state", "error", "name"}]."""
    if not configured():
        return []
    out = []
    for n, _ in sessions():
        p = _profiles.get(n, {})
        out.append({"n": n, "state": p.get("state", "connecting"), "error": p.get("error", ""),
                    "name": p.get("name", "")})
    return out


def status() -> dict:
    """Umumiy holat: kamida bittasi ulangan bo'lsa ok."""
    sts = statuses()
    if not sts:
        return {"state": "off", "error": ""}
    for want in ("ok", "connecting", "error", "unauthorized"):
        for s in sts:
            if s["state"] == want:
                return {"state": want, "error": s["error"]}
    return {"state": sts[0]["state"], "error": sts[0]["error"]}


def _my_ids() -> set:
    return {p["me_id"] for p in _profiles.values() if p.get("me_id")}


def _sender_name(sender) -> str:
    if sender is None:
        return "?"
    name = " ".join(x for x in (getattr(sender, "first_name", None), getattr(sender, "last_name", None)) if x)
    name = name or getattr(sender, "title", None) or ""
    if not name and getattr(sender, "username", None):
        name = "@" + sender.username
    return name or str(getattr(sender, "id", "?"))


def _first_time(event, chat_id, sid) -> bool:
    """Ikki profil bitta guruhda bo'lsa, xabar ikkala profilga ham keladi (oddiy guruhda ID lari ham har xil)."""
    msg = getattr(event, "message", None)
    date = getattr(msg, "date", None) or getattr(event, "date", None)
    ts = int(date.timestamp()) if date else getattr(msg, "id", 0)
    key = (chat_id, sid, ts, (event.raw_text or "")[:200], bool(event.photo))
    if key in _seen:
        return False
    _seen[key] = None
    while len(_seen) > _SEEN_MAX:
        _seen.popitem(last=False)
    return True


async def _on_message(event, bot) -> None:
    """Telethon NewMessage hodisasi -> guruh.process_*. Faqat o'qish."""
    from handlers import guruh
    import group_orders

    import kirim

    chat_id = event.chat_id
    if chat_id in kirim.watched_chats():                   # Snabjeniya: nakladnoy rasmlari -> Оприходование
        await _on_invoice(event, bot)
        return
    if chat_id not in group_orders.watched_chats():
        return
    sender = await event.get_sender()
    if sender is None or getattr(sender, "bot", False):
        return
    sid = getattr(sender, "id", None)
    if sid in _my_ids():                                   # ulangan profillaringizning o'z xabarlari
        return
    if config.GROUP_SKIP_STAFF and sid in (config.ADMIN_IDS | config.WORKER_IDS):
        return
    if not _first_time(event, chat_id, sid):
        return
    chat = await event.get_chat()
    gm = guruh.GroupMsg(
        chat_id=chat_id, chat_title=getattr(chat, "title", "") or str(chat_id),
        chat_username=getattr(chat, "username", None), message_id=event.message.id,
        sender_id=sid, sender_name=_sender_name(sender), text=event.raw_text or "",
    )
    if event.photo:
        data = await event.download_media(file=bytes)
        if not data or len(data) > 4_500_000:
            return
        await guruh.process_image(bot, gm, base64.b64encode(data).decode(), "image/jpeg")
    elif gm.text:
        await guruh.process_text(bot, gm)


def _image_of(event) -> str | None:
    """Rasm bo'lsa uning turi: oddiy rasm yoki rasm-fayl (JPG/PNG/WEBP)."""
    if event.photo:
        return "image/jpeg"
    mime = getattr(getattr(event, "document", None), "mime_type", "") or ""
    return mime if mime in ("image/jpeg", "image/png", "image/webp") else None


async def _on_invoice(event, bot) -> None:
    """Snabjeniya guruhi: har kim (xodimlar ham) tashlagan rasm nakladnoy sifatida tekshiriladi. Matn e'tiborsiz."""
    from handlers import guruh, kirim as kirim_h

    media = _image_of(event)
    if not media:
        return
    sender = await event.get_sender()
    if sender is not None and getattr(sender, "bot", False):
        return
    sid = getattr(sender, "id", None)
    if not _first_time(event, event.chat_id, sid):
        return
    data = await event.download_media(file=bytes)
    if not data or len(data) > 4_500_000:
        return
    chat = await event.get_chat()
    gm = guruh.GroupMsg(
        chat_id=event.chat_id, chat_title=getattr(chat, "title", "") or str(event.chat_id),
        chat_username=getattr(chat, "username", None), message_id=event.message.id,
        sender_id=sid, sender_name=_sender_name(sender), text=event.raw_text or "",
    )
    await kirim_h.process_image(bot, gm, base64.b64encode(data).decode(), media)


async def list_groups(limit: int = 300) -> list[dict]:
    """Ulangan profillardagi guruhlar: [{id, title}], takrorlarsiz (eng so'nggi faollari birinchi)."""
    clients = [p["client"] for _, p in sorted(_profiles.items()) if p.get("state") == "ok" and p.get("client")]
    if not clients:
        raise RuntimeError("Shaxsiy profil ulanmagan.")
    out, ids = [], set()
    for client in clients:
        async for d in client.iter_dialogs(limit=limit):
            if d.is_group and d.id not in ids:
                ids.add(d.id)
                out.append({"id": d.id, "title": d.name or str(d.id)})
    return out


async def run(bot) -> None:
    """Bot ishlab turgan vaqt davomida barcha profillarni ulab turadi (uzilsa qayta ulanadi)."""
    _profiles.clear()
    if not configured():
        logger.info("Shaxsiy profil o'quvchisi o'chiq (TG_API_ID / TG_API_HASH / TG_SESSION berilmagan).")
        return
    tasks = [asyncio.create_task(_run_one(n, s, bot)) for n, s in sessions()]
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()


async def _run_one(n: int, session_str: str, bot) -> None:
    from telethon import TelegramClient, events
    from telethon.sessions import StringSession

    p = _profiles.setdefault(n, {})
    env = "TG_SESSION" if n == 1 else f"TG_SESSION_{n}"
    attempt = 0
    while True:
        p.update(state="connecting", error="", client=None)
        try:
            session = StringSession(session_str)
        except Exception:
            p.update(state="unauthorized", error=f"{env} noto'g'ri nusxalangan")
            logger.error("%d-profil: %s noto'g'ri. telegram_login.py chiqargan satrni to'liq qo'ying.", n, env)
            return
        client = TelegramClient(session, config.TG_API_ID, config.TG_API_HASH,
                                device_model="MoySklad buyurtma o'quvchi", receive_updates=True)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                p.update(state="unauthorized", error=f"{env} eskirgan yoki bekor qilingan")
                logger.error("%d-profil: %s ishlamayapti. telegram_login.py ni qayta ishga tushiring.", n, env)
                await client.disconnect()
                return

            async def handler(event):
                await _safe(_on_message(event, bot))
            client.add_event_handler(handler, events.NewMessage(incoming=True))
            me = await client.get_me()
            p.update(state="ok", error="", client=client, me_id=getattr(me, "id", None),
                     name=_sender_name(me))
            attempt = 0
            logger.info("%d-profil ulandi (id %s), guruhlar o'qilmoqda.", n, getattr(me, "id", "?"))
            await client.run_until_disconnected()
        except asyncio.CancelledError:
            await client.disconnect()
            raise
        except Exception as e:
            p.update(state="error", error=str(e)[:200])
            logger.exception("%d-profil o'quvchisida xato", n)
        finally:
            p["client"] = None
        delay = _RETRY_DELAYS[min(attempt, len(_RETRY_DELAYS) - 1)]
        attempt += 1
        await asyncio.sleep(delay)


async def _safe(coro) -> None:
    try:
        await coro
    except Exception:
        logger.exception("Guruh xabarini qayta ishlashda xato")
