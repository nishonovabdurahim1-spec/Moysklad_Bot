"""backup.py — bazani (bot.db) Telegramga zaxiralash va qayta tiklash.

Render'ning bepul rejasida disk doimiy emas: har yangi deploy bazani o'chiradi, shunda qo'lda to'ldirgan viloyat lug'ati,
filiallar, standartlar, izoh lug'ati va boshqa sozlamalar yo'qoladi. Shu sababli har kuni (BACKUP_AT) baza adminlarga
fayl qilib yuboriladi; deploy'dan keyin fayl javobiga /tiklash yozilsa, hammasi joyiga qaytadi.
"""
from __future__ import annotations

import asyncio
import gzip
import logging
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

import config

logger = logging.getLogger(__name__)
TASHKENT = timezone(timedelta(hours=5))
_MUST_HAVE = {"logs", "user_settings"}          # haqiqiy bot bazasi ekanini bildiruvchi jadvallar


class BackupError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato."""


def snapshot_bytes() -> tuple[str, bytes]:
    """Bazaning izchil nusxasi (gzip) -> (fayl nomi, baytlar). Ishlayotgan bazaga xalaqit bermaydi (SQLite backup API)."""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(config.DB_PATH)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        with open(tmp, "rb") as f:
            raw = f.read()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    name = "bot_" + datetime.now(TASHKENT).strftime("%Y%m%d_%H%M") + ".db.gz"
    return name, gzip.compress(raw)


def _tables(path: str) -> set[str]:
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        con.close()


def restore_bytes(data: bytes) -> dict:
    """Zaxira faylidan (.db yoki .db.gz) bazani to'liq tiklaydi. -> {"tables": soni, "rows": {jadval: qator}}"""
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except OSError as e:
            raise BackupError("Fayl buzilgan (gzip ochilmadi).") from e
    if data[:15] != b"SQLite format 3":
        raise BackupError("Bu bot zaxira fayli emas (SQLite emas).")
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        try:
            tables = _tables(tmp)
            con = sqlite3.connect(tmp)
            try:
                ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            raise BackupError("Fayl buzilgan (SQLite o'qiy olmadi).") from e
        if ok != "ok":
            raise BackupError("Zaxira fayli buzilgan (integrity_check).")
        if not _MUST_HAVE <= tables:
            raise BackupError("Bu bot zaxira fayli emas (kerakli jadvallar yo'q).")
        src = sqlite3.connect(tmp)
        dst = sqlite3.connect(config.DB_PATH)
        try:
            src.backup(dst)                     # joriy bazani butunlay almashtiradi
        finally:
            dst.close()
            src.close()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    import database
    database.init_db()                          # eski zaxirada bo'lmagan yangi jadvallar qo'shiladi
    _clear_caches()
    con = sqlite3.connect(config.DB_PATH)
    try:
        rows = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                for t in ("vil_items", "vil_branches", "standards", "comment_aliases") if t in tables}
    finally:
        con.close()
    return {"tables": len(tables), "rows": rows}


def _clear_caches() -> None:
    try:
        import viloyat
        viloyat.clear_cache()
    except Exception:
        logger.exception("viloyat keshi tozalanmadi")
    try:
        import draft_store
        draft_store.clear_caches()
    except Exception:
        logger.exception("draft_store keshi tozalanmadi")


def looks_fresh() -> bool:
    """Baza yangi/bo'sh (masalan Render yangi deploy qilgan)? Ya'ni hech qanday log va viloyat yozuvi yo'q."""
    try:
        con = sqlite3.connect(config.DB_PATH)
        try:
            def n(t):
                try:
                    return con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                except sqlite3.DatabaseError:
                    return 0
            return n("logs") == 0 and n("vil_items") == 0 and n("vil_branches") == 0
        finally:
            con.close()
    except sqlite3.DatabaseError:
        return True


def next_run(now: datetime | None = None) -> datetime | None:
    try:
        hh, mm = (int(x) for x in config.BACKUP_AT.split(":"))
        now = now or datetime.now(TASHKENT)
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except ValueError:
        return None
    return t if t > now else t + timedelta(days=1)


async def send_to_admins(bot, caption: str = "") -> int:
    """Zaxirani barcha adminlarga yuboradi. -> muvaffaqiyatli yuborilganlar soni"""
    from aiogram.types import BufferedInputFile
    name, data = await asyncio.to_thread(snapshot_bytes)
    sent = 0
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.send_document(admin_id, BufferedInputFile(data, filename=name),
                                    caption=caption or f"💾 Baza zaxirasi ({name}). Deploy'dan keyin shu faylga javob qilib /tiklash yozing.")
            sent += 1
        except Exception:
            logger.exception("Zaxirani yuborib bo'lmadi (%s)", admin_id)
    return sent


async def startup_check(bot) -> None:
    """Baza bo'sh bo'lsa (yangi deploy) adminlarga tiklash haqida eslatadi."""
    if not looks_fresh():
        return
    for admin_id in config.ADMIN_IDS:
        try:
            await bot.send_message(admin_id, "⚠️ Baza bo'sh (yangi deploy bo'lishi mumkin). Oxirgi zaxira faylini (💾) toping, "
                                             "unga javob qilib <b>/tiklash</b> yozing — lug'at va sozlamalar qaytadi.")
        except Exception:
            logger.exception("Tiklash eslatmasini yuborib bo'lmadi (%s)", admin_id)


async def daily_loop(bot) -> None:
    """Har kuni BACKUP_AT da zaxirani adminlarga yuboradi. BACKUP_AT bo'sh bo'lsa — o'chiq."""
    if not config.BACKUP_AT or next_run() is None:
        logger.info("Avto-zaxira o'chiq (BACKUP_AT bo'sh yoki noto'g'ri).")
        return
    while True:
        await asyncio.sleep(max((next_run() - datetime.now(TASHKENT)).total_seconds(), 1))
        try:
            if not looks_fresh():                 # bo'sh bazani yuborib, yaxshi zaxira ustiga yozdirmaymiz
                await send_to_admins(bot)
        except Exception:
            logger.exception("Avto-zaxira xatosi")
        await asyncio.sleep(61)
