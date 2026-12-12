"""backup.py: zaxira olish va tiklash (haqiqiy SQLite bilan)."""
import gzip
import sqlite3

import pytest

import backup
import config
import database


def test_snapshot_and_restore_roundtrip():
    database.vil_item_set("ТЕСТ ЗАХИРА", "Смесь Ванильный", 1, None, "", "vil")
    name, data = backup.snapshot_bytes()
    assert name.endswith(".db.gz") and data[:2] == b"\x1f\x8b"
    database.vil_item_delete("ТЕСТ ЗАХИРА")
    assert not any(x["alias"] == "ТЕСТ ЗАХИРА" for x in database.vil_items_all())
    res = backup.restore_bytes(data)
    assert any(x["alias"] == "ТЕСТ ЗАХИРА" for x in database.vil_items_all())
    assert res["rows"]["vil_items"] >= 1
    database.vil_item_delete("ТЕСТ ЗАХИРА")


def test_restore_accepts_plain_sqlite(tmp_path):
    _, data = backup.snapshot_bytes()
    raw = gzip.decompress(data)
    assert backup.restore_bytes(raw)["tables"] > 5


@pytest.mark.parametrize("junk", [b"hello", b"\x1f\x8bnot gzip", b"SQLite format 3\x00" + b"\x00" * 50])
def test_restore_rejects_junk(junk):
    with pytest.raises(backup.BackupError):
        backup.restore_bytes(junk)


def test_restore_rejects_foreign_sqlite(tmp_path):
    p = tmp_path / "x.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE foo (a)")
    con.commit()
    con.close()
    with pytest.raises(backup.BackupError):
        backup.restore_bytes(p.read_bytes())
    database.init_db()                       # joriy baza buzilmagan
    assert database.vil_items_all() is not None


def test_next_run_and_fresh(monkeypatch):
    from datetime import datetime
    monkeypatch.setattr(config, "BACKUP_AT", "03:00")
    t = backup.next_run(datetime(2026, 1, 1, 4, 0, tzinfo=backup.TASHKENT))
    assert (t.day, t.hour) == (2, 3)
    monkeypatch.setattr(config, "BACKUP_AT", "xx")
    assert backup.next_run() is None


class _Msg:
    def __init__(self):
        self.texts = []

    async def edit_text(self, t, **kw):
        self.texts.append(t)


class _Cb:
    def __init__(self):
        self.from_user = type("U", (), {"id": 1})()
        self.message = _Msg()
        self.data = ""

    async def answer(self, *a, **k):
        pass


class _Bot:
    def __init__(self, data):
        self.data = data

    async def download(self, file_id):
        import io
        return io.BytesIO(self.data)


@pytest.mark.asyncio
async def test_restore_callback_flow():
    import time
    from handlers import zaxira
    database.vil_item_set("ТЕСТ ТИКЛАШ", "Смесь Ванильный", 1, None, "", "vil")
    _, data = backup.snapshot_bytes()
    database.vil_item_delete("ТЕСТ ТИКЛАШ")
    zaxira._PENDING[1] = {"file_id": "f", "t": time.time()}
    cb = _Cb()
    await zaxira.cb_yes(cb, _Bot(data))
    assert "tiklandi" in cb.message.texts[-1]
    assert any(x["alias"] == "ТЕСТ ТИКЛАШ" for x in database.vil_items_all())
    database.vil_item_delete("ТЕСТ ТИКЛАШ")
    cb2 = _Cb()                                   # kutilayotgan so'rov yo'q -> xabar, baza tegilmaydi
    await zaxira.cb_yes(cb2, _Bot(b"x"))
    assert "Muddati" in cb2.message.texts[-1]
    zaxira._PENDING[1] = {"file_id": "f", "t": time.time()}
    cb3 = _Cb()
    await zaxira.cb_yes(cb3, _Bot(b"junk"))
    assert "⚠️" in cb3.message.texts[-1]


class _TextMsg:
    def __init__(self, text="x"):
        self.from_user = type("U", (), {"id": 8654340733})()
        self.text = text
        self.out = []

    async def answer(self, t, **kw):
        self.out.append(t)


@pytest.mark.asyncio
async def test_text_handlers_survive_missing_state():
    """Filtr o'tgach holat o'chirilgan bo'lsa KeyError emas, tushunarli xabar chiqadi."""
    from handlers import qarz, viloyat_chat
    m = _TextMsg()
    viloyat_chat._AWAIT.pop(8654340733, None)
    await viloyat_chat.on_answer(m)
    assert "Muddati" in m.out[-1]
    m2 = _TextMsg()
    qarz._QA.pop(8654340733, None)
    await qarz.on_text(m2)
    assert "Muddati" in m2.out[-1]


def test_callback_prefixes_do_not_collide():
    """Zaxira tugmalari boshqa routerlarning callback prefiksi bilan to'qnashmasin (bk: = chooser «Orqaga» edi)."""
    import re
    from handlers import zaxira
    mine = {"zx:yes", "zx:no"}
    import pathlib
    other = pathlib.Path(zaxira.__file__).parent
    for f in other.glob("*.py"):
        if f.name == "zaxira.py":
            continue
        src = f.read_text(encoding="utf-8")
        for pref in re.findall(r'startswith\(\(?"([a-z_]+:)"', src) + re.findall(r'regexp\(r"\^\(?([a-z_]+):', src):
            assert not any(m.startswith(pref) for m in mine), (f.name, pref)
