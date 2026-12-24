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

Ishonchlilik (telefonda internet uzilib-ulanganda Telegram yangilanishlari jim to'xtab qolishi mumkin):
  - har GROUP_POLL_SEC soniyada (standart 60) kuzatilayotgan guruhlardagi yangi xabarlar o'zi tekshiriladi,
    yangilanish kelmay qolgan bo'lsa ham xabar o'tkazib yuborilmaydi;
  - oxirgi o'qilgan xabar raqami bazada saqlanadi: bot qayta ishga tushsa, oradagi (GROUP_CATCHUP_HOURS,
    standart 6 soat ichidagi) xabarlar ham o'qiladi;
  - tekshiruv ishlamasa ulanish yangidan o'rnatiladi;
  - profil uzilsa / seans eskirsa adminga BOT orqali xabar boradi (handlers/guruh.reader_alert).
"""
import asyncio
import base64
import logging
import time
from collections import OrderedDict

import config

logger = logging.getLogger(__name__)

_RETRY_DELAYS = (5, 15, 60, 300)
_profiles: dict[int, dict] = {}     # raqam -> {"state", "error", "client", "me_id", "name"}
_seen: "OrderedDict[tuple, None]" = OrderedDict()   # profillararo takrorlanishni oldini olish
_SEEN_MAX = 3000
_MAX_IMAGE = 4_500_000
POLL_LIMIT = 50                     # bitta tekshiruvda bitta guruhdan ko'pi bilan shuncha xabar
_last_id: dict[tuple[int, int], int] = {}    # (profil, guruh) -> oxirgi ko'rilgan xabar raqami
_chat_seen_at: dict[int, float] = {}        # guruh -> oxirgi xabar kelgan vaqt (holat uchun)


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
                    "name": p.get("name", ""), "last_check": p.get("last_check"), "last_event": p.get("last_event")})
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
        _chat_seen_at[chat_id] = time.time()
        await _on_invoice(event, bot)                      # o'zingiz tashlagan nakladnoy ham o'qiladi
        return
    if chat_id not in group_orders.watched_chats():
        return
    _chat_seen_at[chat_id] = time.time()
    if getattr(event, "out", False):                       # o'zingiz yozgan xabar buyurtma emas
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
        data, media = await _download_image(event, "image/jpeg", bot, gm)
        if data:
            await guruh.process_image(bot, gm, base64.b64encode(data).decode(), media)
    elif _audio_of(event):
        text = await _voice_text(event, bot, gm)
        if text:
            gm.text = (f"{gm.text}\n" if gm.text else "") + text
            await guruh.process_text(bot, gm)
    elif gm.text:
        await guruh.process_text(bot, gm)


async def _on_edit(event, bot) -> None:
    """Zakaz guruhidagi xabar tahrirlandi -> guruh.process_edit (faqat matn; o'qish)."""
    from handlers import guruh
    import group_orders

    chat_id = event.chat_id
    if chat_id not in group_orders.watched_chats() or getattr(event, "out", False):
        return
    sender = await event.get_sender()
    if sender is None or getattr(sender, "bot", False):
        return
    sid = getattr(sender, "id", None)
    if sid in _my_ids() or (config.GROUP_SKIP_STAFF and sid in (config.ADMIN_IDS | config.WORKER_IDS)):
        return
    chat = await event.get_chat()
    gm = guruh.GroupMsg(
        chat_id=chat_id, chat_title=getattr(chat, "title", "") or str(chat_id),
        chat_username=getattr(chat, "username", None), message_id=event.message.id,
        sender_id=sid, sender_name=_sender_name(sender), text=event.raw_text or "",
    )
    await guruh.process_edit(bot, gm)


_MAX_AUDIO = 15_000_000


def _audio_of(event) -> str | None:
    """Ovozli xabar yoki audio fayl bo'lsa uning turi."""
    doc = getattr(event, "voice", None) or getattr(event, "audio", None)
    if not doc:
        return None
    return getattr(doc, "mime_type", "") or "audio/ogg"


async def _voice_text(event, bot, gm) -> str | None:
    """Ovozli zakazni matnga aylantiradi. Kalit yo'q yoki xato bo'lsa adminga aytadi (6 soatda bir marta)."""
    import ai
    from handlers import guruh
    mime = _audio_of(event)
    try:
        data = await event.download_media(file=bytes)
    except Exception as e:
        logger.warning("Ovozli xabarni yuklab bo'lmadi: %s", e)
        return None
    if not data or len(data) > _MAX_AUDIO:
        return None
    try:
        text = await ai.transcribe(data, mime)
    except ai.AIError as e:
        logger.warning("Ovozli xabar o'qilmadi: %s", e)
        await guruh.reader_alert(bot, f"🎤 <b>Guruhda ovozli xabar keldi, o'qib bo'lmadi</b>\n👥 {guruh.esc(gm.chat_title)} · "
                                      f"✍️ {guruh.esc(gm.sender_name)}\n{guruh.esc(e)}", key="voice", gm=gm, throttle=6 * 3600)
        return None
    guruh.stat("voice")
    return f"[ovozli xabar] {text}" if text else None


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
    chat = await event.get_chat()
    gm = guruh.GroupMsg(
        chat_id=event.chat_id, chat_title=getattr(chat, "title", "") or str(event.chat_id),
        chat_username=getattr(chat, "username", None), message_id=event.message.id,
        sender_id=sid, sender_name=_sender_name(sender), text=event.raw_text or "",
    )
    data, media = await _download_image(event, media, bot, gm)
    if data:
        await kirim_h.process_image(bot, gm, base64.b64encode(data).decode(), media)


def _shrink(data: bytes, limit: int = _MAX_IMAGE) -> bytes | None:
    """Katta rasmni kichraytiradi (Pillow bo'lsa). Bo'lmasa None."""
    try:
        import io

        from PIL import Image
    except ImportError:
        return None
    try:
        img = Image.open(io.BytesIO(data))
        img = img.convert("RGB")
        for side in (2560, 2000, 1600, 1280):
            im = img.copy()
            im.thumbnail((side, side))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
            if buf.tell() <= limit:
                return buf.getvalue()
    except Exception:
        logger.exception("Rasmni kichraytirib bo'lmadi")
    return None


async def _download_image(event, media: str, bot, gm) -> tuple[bytes | None, str]:
    """Rasmni yuklab oladi. Juda katta bo'lsa kichraytiradi, bo'lmasa adminga aytadi (jim tashlab yubormaydi)."""
    from handlers import guruh
    try:
        data = await event.download_media(file=bytes)
    except Exception as e:
        logger.warning("Guruh rasmini yuklab bo'lmadi (%s, %s): %s", gm.chat_title, gm.message_id, e)
        await guruh.reader_alert(bot, f"⚠️ <b>Guruhdagi rasmni yuklab bo'lmadi</b>\n👥 {guruh.esc(gm.chat_title)} · "
                                      f"✍️ {guruh.esc(gm.sender_name)}\n{guruh.esc(e)}", key="download", gm=gm)
        return None, media
    if not data:
        return None, media
    if len(data) > _MAX_IMAGE:
        small = _shrink(data)
        if small:
            return small, "image/jpeg"
        logger.warning("Rasm juda katta (%.1f MB), o'qilmadi: %s, %s", len(data) / 1e6, gm.chat_title, gm.message_id)
        await guruh.reader_alert(bot, f"⚠️ <b>Rasm juda katta, o'qilmadi</b> ({len(data) / 1e6:.1f} MB)\n"
                                      f"👥 {guruh.esc(gm.chat_title)} · ✍️ {guruh.esc(gm.sender_name)}\n"
                                      "Rasmni fayl emas, oddiy rasm (siqilgan) qilib tashlashni so'rang.", key="big", gm=gm)
        return None, media
    return data, media


_groups_cache: tuple[float, list[dict]] | None = None
_GROUPS_TTL = 300


async def list_groups(limit: int | None = None, refresh: bool = False) -> list[dict]:
    """Ulangan profillardagi BARCHA guruhlar (arxivdagilar ham) va kanallar: [{id, title, kind}], takrorlarsiz,
    eng so'nggi faollari birinchi. 5 daqiqa keshda (tugma bosilganda qayta o'qilmasin)."""
    global _groups_cache
    if not refresh and limit is None and _groups_cache and time.time() - _groups_cache[0] < _GROUPS_TTL:
        return _groups_cache[1]
    clients = [p["client"] for _, p in sorted(_profiles.items()) if p.get("state") == "ok" and p.get("client")]
    if not clients:
        raise RuntimeError("Shaxsiy profil ulanmagan.")
    groups, channels, ids = [], [], set()
    for client in clients:
        async for d in client.iter_dialogs(limit=limit):
            if d.id in ids:
                continue
            if d.is_group:
                ids.add(d.id)
                groups.append({"id": d.id, "title": d.name or str(d.id), "kind": "group"})
            elif getattr(d, "is_channel", False):
                ids.add(d.id)
                channels.append({"id": d.id, "title": d.name or str(d.id), "kind": "channel"})
    out = groups + channels
    if limit is None:
        _groups_cache = (time.time(), out)
    return out


async def run(bot) -> None:
    """Bot ishlab turgan vaqt davomida barcha profillarni ulab turadi (uzilsa qayta ulanadi)."""
    _profiles.clear()
    if not configured():
        logger.info("Shaxsiy profil o'quvchisi o'chiq (TG_API_ID / TG_API_HASH / TG_SESSION berilmagan).")
        return
    try:
        import importlib
        importlib.import_module("telethon")                # o'rnatilganini tekshirish
    except ImportError as e:
        for n, _ in sessions():
            _profiles[n] = {"state": "error", "error": f"telethon o'rnatilmagan: {e}"}
        logger.error("Shaxsiy profil o'quvchisi ishlamaydi: telethon o'rnatilmagan (%s). pip install telethon", e)
        await _alert_state(bot, 1, "error", f"telethon kutubxonasi o'rnatilmagan ({e}). Telefonda: pip install telethon")
        return
    tasks = [asyncio.create_task(_run_one(n, s, bot)) for n, s in sessions()]
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()


async def _alert_state(bot, n: int, state: str, error: str = "") -> None:
    """Profil holati o'zgarsa adminga bot orqali aytadi: uzilish (bir marta), qayta ulanish (uzilish aytilgan bo'lsa)."""
    from handlers import guruh
    p = _profiles.setdefault(n, {})
    who = f" ({guruh.esc(p.get('name'))})" if p.get("name") else ""
    if state == "ok":
        if p.get("alerted"):
            p["alerted"] = False
            await guruh.reader_alert(bot, f"✅ <b>{n}-profil{who} qayta ulandi</b> — guruh zakazlari va Snabjeniya yana o'qilmoqda.",
                                     key=f"up{n}", throttle=0)
        return
    if p.get("alerted") == state:
        return
    p["alerted"] = state
    title = "seans ishlamayapti" if state == "unauthorized" else "ulanishda xato"
    env = "TG_SESSION" if n == 1 else f"TG_SESSION_{n}"
    hint = (f"telegram_login.py {n} bilan yangi seans oling va .env dagi {env} ni almashtiring."
            if state == "unauthorized" else "Bot o'zi qayta ulanishga urinmoqda. Holat: /oqish")
    await guruh.reader_alert(bot, f"⚠️ <b>{n}-profil{who}: {title}</b>\nGuruh zakazlari va Snabjeniya nakladnoylari "
                                  f"hozir o'qilmayapti.\n{guruh.esc(error)}\n{hint}", key=f"down{n}", throttle=0)


class _MsgEvent:
    """get_messages() qaytargan Message ni NewMessage hodisasiga o'xshatadi (_on_message uchun)."""

    def __init__(self, msg):
        self._m = msg
        self.message = msg
        self.chat_id = msg.chat_id
        self.raw_text = msg.raw_text
        self.photo = msg.photo
        self.document = getattr(msg, "document", None)
        self.voice = getattr(msg, "voice", None)
        self.audio = getattr(msg, "audio", None)
        self.out = getattr(msg, "out", False)
        self.date = getattr(msg, "date", None)

    async def get_sender(self):
        return await self._m.get_sender()

    async def get_chat(self):
        return await self._m.get_chat()

    async def download_media(self, *a, **kw):
        return await self._m.download_media(*a, **kw)


def watched() -> set[int]:
    import group_orders
    import kirim
    return set(group_orders.watched_chats()) | set(kirim.watched_chats())


def _meta_key(n: int, chat_id: int) -> str:
    return f"tg_last:{n}:{chat_id}"


def _note_seen(n: int, chat_id: int, msg_id: int) -> None:
    """Oxirgi ko'rilgan xabar raqamini eslab qoladi (bazada ham — qayta ishga tushganda oradagilar o'qiladi)."""
    key = (n, chat_id)
    if msg_id <= _last_id.get(key, 0):
        return
    _last_id[key] = msg_id
    try:
        import database
        database.vil_meta_set(_meta_key(n, chat_id), str(msg_id))
    except Exception:
        logger.exception("Oxirgi xabar raqamini saqlab bo'lmadi")


def _stored_last(n: int, chat_id: int) -> int | None:
    try:
        import database
        v = database.vil_meta_get(_meta_key(n, chat_id))
        return int(v) if v else None
    except Exception:
        return None


_NET_ERRORS = (ConnectionError, OSError, asyncio.TimeoutError)  # noqa: UP041 (Python < 3.11)


async def _fetch(client, chat_id: int, **kw) -> list | None:
    """Guruhdan xabarlar. Profil guruhda bo'lmasa yoki Telegram rad etsa None (boshqa guruhlar tekshirilaveradi).
    Tarmoq xatosi ko'tariladi."""
    for attempt in range(2):
        try:
            return list(await client.get_messages(chat_id, **kw))
        except _NET_ERRORS:
            raise
        except ValueError:                                 # guruh hali profil keshida yo'q
            if attempt == 0 and hasattr(client, "get_dialogs"):
                try:
                    await client.get_dialogs(limit=None)
                except _NET_ERRORS:
                    raise
                except Exception:
                    logger.warning("Guruhlar ro'yxatini yangilab bo'lmadi", exc_info=True)
                continue
            return None
        except Exception as e:
            logger.warning("Guruh %s ni o'qib bo'lmadi: %s", chat_id, e)
            return None
    return None


async def poll_once(n: int, client, bot) -> int:
    """Kuzatilayotgan har bir guruhda oxirgi ko'rilgandan keyingi xabarlarni o'qiydi.
    Telegram yangilanishi kelmay qolgan xabarlar shu yerda ushlanadi. Nechta yangi xabar topilganini qaytaradi.
    Ulanish xatosi ko'tariladi (chaqiruvchi qayta ulaydi)."""
    found = 0
    cutoff = time.time() - config.GROUP_CATCHUP_HOURS * 3600
    for chat_id in sorted(watched()):
        key = (n, chat_id)
        last = _last_id.get(key)
        if last is None:
            last = _stored_last(n, chat_id)
            if last is None:                               # birinchi marta: eski xabarlar o'qilmaydi
                msgs = await _fetch(client, chat_id, limit=1)
                if msgs is None:
                    continue
                if msgs:
                    _note_seen(n, chat_id, msgs[0].id)
                else:
                    _last_id[key] = 0
                continue
            _last_id[key] = last
        msgs = await _fetch(client, chat_id, min_id=last, limit=POLL_LIMIT)
        for msg in sorted(msgs or [], key=lambda m: m.id):
            if msg.id <= _last_id.get(key, 0):
                continue
            _note_seen(n, chat_id, msg.id)
            date = getattr(msg, "date", None)
            if date and date.timestamp() < cutoff:         # juda eski (bot uzoq o'chiq turgan) — o'tkazib yuboriladi
                continue
            found += 1
            await _safe(_on_message(_MsgEvent(msg), bot))
    return found


async def _watch(n: int, client, bot) -> None:
    """Ulangan profil uchun: har GROUP_POLL_SEC da yangi xabarlarni tekshiradi. Tekshiruv ketma-ket ishlamasa
    ulanishni uzadi — _run_one qayta ulaydi (telefonda internet uzilib-ulanganda yangilanishlar to'xtab qolmasin)."""
    p = _profiles.setdefault(n, {})
    fails = 0
    while True:
        await asyncio.sleep(config.GROUP_POLL_SEC)
        try:
            if not client.is_connected():
                raise ConnectionError("ulanish uzilgan")
            got = await asyncio.wait_for(poll_once(n, client, bot), timeout=max(60, config.GROUP_POLL_SEC * 2))
            p["last_check"] = time.time()
            fails = 0
            if got:
                logger.info("%d-profil: tekshiruvda %d ta yangi xabar topildi", n, got)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            fails += 1
            logger.warning("%d-profil: guruhlarni tekshirib bo'lmadi (%d): %s", n, fails, e)
            if fails >= 3:
                logger.error("%d-profil: ulanish ishlamayapti, qayta ulanadi", n)
                await client.disconnect()
                return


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
            await _alert_state(bot, n, "unauthorized", p["error"])
            return
        client = TelegramClient(session, config.TG_API_ID, config.TG_API_HASH,
                                device_model="MoySklad buyurtma o'quvchi", receive_updates=True,
                                connection_retries=None, auto_reconnect=True)
        watch = None
        try:
            await client.connect()
            if not await client.is_user_authorized():
                p.update(state="unauthorized", error=f"{env} eskirgan yoki bekor qilingan")
                logger.error("%d-profil: %s ishlamayapti. telegram_login.py ni qayta ishga tushiring.", n, env)
                await client.disconnect()
                await _alert_state(bot, n, "unauthorized", p["error"])
                return

            async def handler(event):
                p["last_event"] = time.time()
                msg = getattr(event, "message", None)
                if getattr(msg, "id", None) and event.chat_id in watched():
                    _note_seen(n, event.chat_id, msg.id)
                await _safe(_on_message(event, bot))
            client.add_event_handler(handler, events.NewMessage())   # o'zingiz yozgani ham (faqat Snabjeniya uchun)

            async def edit_handler(event):
                await _safe(_on_edit(event, bot))
            client.add_event_handler(edit_handler, events.MessageEdited())
            me = await client.get_me()
            p.update(state="ok", error="", client=client, me_id=getattr(me, "id", None),
                     name=_sender_name(me))
            attempt = 0
            logger.info("%d-profil ulandi (id %s), guruhlar o'qilmoqda.", n, getattr(me, "id", "?"))
            await _alert_state(bot, n, "ok")
            try:                                           # guruhlar keshga olinadi, so'ng bot o'chiq paytdagi xabarlar
                await client.get_dialogs(limit=None)
                await poll_once(n, client, bot)
                p["last_check"] = time.time()
            except Exception as e:
                logger.warning("%d-profil: birinchi tekshiruv ishlamadi: %s", n, e)
            watch = asyncio.create_task(_watch(n, client, bot))
            await client.run_until_disconnected()
        except asyncio.CancelledError:
            await client.disconnect()
            raise
        except Exception as e:
            p.update(state="error", error=str(e)[:200])
            logger.exception("%d-profil o'quvchisida xato", n)
        finally:
            p["client"] = None
            if watch:
                watch.cancel()
        if p.get("state") == "ok":
            p.update(state="error", error="ulanish uzildi, qayta ulanmoqda")
        attempt += 1
        if attempt >= 3:                                   # bir-ikki uzilish odatiy; ketma-ket bo'lsa aytiladi
            await _alert_state(bot, n, "error", p.get("error", ""))
        delay = _RETRY_DELAYS[min(attempt - 1, len(_RETRY_DELAYS) - 1)]
        await asyncio.sleep(delay)


async def _safe(coro) -> None:
    try:
        await coro
    except Exception:
        logger.exception("Guruh xabarini qayta ishlashda xato")
