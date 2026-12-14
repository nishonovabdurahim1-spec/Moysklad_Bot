"""
user_reader.py — tanlangan Telegram guruhini SIZNING shaxsiy profilingiz orqali FAQAT O'QIYDI (Telethon).

Bot guruhga qo'shilmaydi. Buning o'rniga bot jarayoni ichida sizning profilingiz bilan ulanadi va
tanlangan guruhlardagi YANGI xabarlarni handlers/guruh.py ga beradi. Bu modul guruhga hech narsa
yozmaydi, xabarlarni «o'qildi» qilmaydi, hech kimni qo'shmaydi.

Sozlamalar (.env / Render Environment), hammasi bo'lsagina ishga tushadi:
  TG_API_ID, TG_API_HASH — my.telegram.org → API development tools
  TG_SESSION              — telegram_login.py chiqaradigan satr. Bu profilingizga TO'LIQ kirish kaliti:
                            hech kimga bermang, kodga/GitHub'ga yozmang, faqat Render Environment'da saqlang.
"""
import asyncio
import base64
import logging

import config

logger = logging.getLogger(__name__)

_client = None                      # telethon.TelegramClient (ulangandan keyin)
_status = {"state": "off", "error": ""}   # off | connecting | ok | unauthorized | error
_RETRY_DELAYS = (5, 15, 60, 300)


def configured() -> bool:
    return bool(config.TG_API_ID and config.TG_API_HASH and config.TG_SESSION)


def status() -> dict:
    return dict(_status)


def _sender_name(sender) -> str:
    if sender is None:
        return "?"
    name = " ".join(x for x in (getattr(sender, "first_name", None), getattr(sender, "last_name", None)) if x)
    name = name or getattr(sender, "title", None) or ""
    if not name and getattr(sender, "username", None):
        name = "@" + sender.username
    return name or str(getattr(sender, "id", "?"))


async def _on_message(event, bot) -> None:
    """Telethon NewMessage hodisasi -> guruh.process_*. Faqat o'qish."""
    from handlers import guruh
    import group_orders

    chat_id = event.chat_id
    if chat_id not in group_orders.watched_chats():
        return
    sender = await event.get_sender()
    if sender is None or getattr(sender, "bot", False):
        return
    sid = getattr(sender, "id", None)
    if config.GROUP_SKIP_STAFF and sid in (config.ADMIN_IDS | config.WORKER_IDS):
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


async def list_groups(limit: int = 300) -> list[dict]:
    """Profilingizdagi guruhlar: [{id, title}] (eng so'nggi faollari birinchi)."""
    if _client is None or _status["state"] != "ok":
        raise RuntimeError("Shaxsiy profil ulanmagan.")
    out = []
    async for d in _client.iter_dialogs(limit=limit):
        if d.is_group:
            out.append({"id": d.id, "title": d.name or str(d.id)})
    return out


async def run(bot) -> None:
    """Bot ishlab turgan vaqt davomida profilni ulab turadi (uzilsa qayta ulanadi)."""
    global _client
    if not configured():
        _status.update(state="off", error="")
        logger.info("Shaxsiy profil o'quvchisi o'chiq (TG_API_ID / TG_API_HASH / TG_SESSION berilmagan).")
        return
    from telethon import TelegramClient, events
    from telethon.sessions import StringSession

    attempt = 0
    while True:
        _status.update(state="connecting", error="")
        try:
            session = StringSession(config.TG_SESSION)
        except Exception:
            _status.update(state="unauthorized", error="TG_SESSION noto'g'ri nusxalangan")
            logger.error("Shaxsiy profil: TG_SESSION noto'g'ri. telegram_login.py chiqargan satrni to'liq qo'ying.")
            return
        client = TelegramClient(session, config.TG_API_ID, config.TG_API_HASH,
                                device_model="MoySklad buyurtma o'quvchi", receive_updates=True)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                _status.update(state="unauthorized", error="TG_SESSION eskirgan yoki bekor qilingan")
                logger.error("Shaxsiy profil: TG_SESSION ishlamayapti. telegram_login.py ni qayta ishga tushiring.")
                await client.disconnect()
                return
            async def handler(event):
                await _safe(_on_message(event, bot))
            client.add_event_handler(handler, events.NewMessage(incoming=True))
            _client = client
            me = await client.get_me()
            _status.update(state="ok", error="")
            attempt = 0
            logger.info("Shaxsiy profil ulandi (id %s), guruhlar o'qilmoqda.", getattr(me, "id", "?"))
            await client.run_until_disconnected()
        except asyncio.CancelledError:
            await client.disconnect()
            raise
        except Exception as e:
            _status.update(state="error", error=str(e)[:200])
            logger.exception("Shaxsiy profil o'quvchisida xato")
        finally:
            _client = None
        delay = _RETRY_DELAYS[min(attempt, len(_RETRY_DELAYS) - 1)]
        attempt += 1
        await asyncio.sleep(delay)


async def _safe(coro) -> None:
    try:
        await coro
    except Exception:
        logger.exception("Guruh xabarini qayta ishlashda xato")
