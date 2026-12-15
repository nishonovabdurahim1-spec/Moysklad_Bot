"""Excel buyurtma chat handleri: bir necha fayl — bitta xulosa; xato bitta faylni yiqitmaydi; kutayotganlarni qayta ishlash."""
import asyncio
import glob
import io
from types import SimpleNamespace

import pytest

import database
import excel_order as xl
from handlers import excel_order as h
from tests.test_excel_order import DATA, make_xlsx


class FakeBot:
    def __init__(self, files):
        self.files = files

    async def download(self, file_id):
        return io.BytesIO(self.files[file_id])


class FakeMsg:
    def __init__(self, name, fid, chat=1, size=100):
        self.document = SimpleNamespace(file_name=name, file_id=fid, file_size=size)
        self.chat = SimpleNamespace(id=chat)
        self.sent = []

    async def answer(self, text, reply_markup=None):
        self.sent.append((text, reply_markup))


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(h, "_IDLE", 0.05)
    h._BATCH.clear()


def test_is_excel_filter():
    assert h._is_excel(FakeMsg("a.XLS", "1")) and h._is_excel(FakeMsg("a.xlsx", "1"))
    assert not h._is_excel(FakeMsg("a.pdf", "1")) and not h._is_excel(FakeMsg(None, "1"))


def test_real_files_all_parse():
    import os
    src = "/mnt/user-data/attachments/29109983-6692-5068-b99e-924a6e0da701"
    files = glob.glob(f"{src}/*order*.xls") or glob.glob(str(DATA / "*.xls"))
    assert files
    stores = {xl.parse(open(f, "rb").read())["store"] for f in files}
    assert len(stores) == len(files)                                                       # har fayl — o'z do'koni
    if os.path.isdir(src):
        assert len(files) == 16 or len(files) >= 2


def test_batch_of_files_gets_one_summary_and_bad_file_does_not_break(monkeypatch):
    async def fake_process(order, cache=None):
        if order["store"] == "Yomon":
            raise RuntimeError("kutilmagan")
        return {"status": "done", "store": order["store"], "text": "Отг-1 · 100 so'm", "total": 100}
    monkeypatch.setattr(xl, "process", fake_process)
    files = {"f1": make_xlsx(store="A", num="1"), "f2": make_xlsx(store="B", num="2"), "f3": b"chala", "f4": make_xlsx(store="Yomon", num="4")}

    async def go():
        bot = FakeBot(files)
        msgs = [FakeMsg(f"{k}.xlsx", k) for k in files]
        await asyncio.gather(*(h.on_excel(m, bot) for m in msgs))
        await asyncio.sleep(0.4)
        return msgs
    msgs = asyncio.run(go())
    texts = [t for m in msgs for t, _ in m.sent]
    assert sum("qabul qilindi" in t for t in texts) == 1                                  # «ishlanmoqda» faqat bir marta
    summ = [t for t in texts if "Excel buyurtmalar" in t]
    assert len(summ) == 1                                                                 # bitta umumiy xulosa
    s = summ[0]
    assert "4 ta" in s and "✅ otgruzka 2" in s and "❌ 2" in s and "<b>A</b>" in s and "kutilmagan xato" in s and "Excel" in s
    assert "Otgruzka jami: <b>200</b>" in s


def test_summary_and_button():
    res = [{"status": "created", "store": "X", "text": "yangi"}, {"status": "done", "store": "Y", "text": "ok", "total": 12345}]
    s = h.summary(res)
    assert "🆕 1" in s and "12 345" in s and "narx turini belgilang" in s
    assert h._kb(res) is not None
    assert h._kb([{"status": "done", "store": "Y", "text": "ok"}]) is None
    assert h._kb([{"status": "skipped", "store": "Y", "text": "ok"}]) is None


def test_run_open_processes_saved_payloads_without_files(monkeypatch):
    database.excel_save("N1", store="A", payload=xl.parse(make_xlsx(store="A", num="N1")), status="waiting")
    database.excel_save("N2", store="B", payload=xl.parse(make_xlsx(store="B", num="N2")), status="done")
    seen = []

    async def fake_process(order, cache=None):
        seen.append(order["number"])
        return {"status": "done", "store": order["store"], "text": "ok", "total": 1}
    monkeypatch.setattr(xl, "process", fake_process)
    m = FakeMsg("x", "x")
    asyncio.run(h._run_open(m))
    assert seen == ["N1"]                                                                 # tugallangani qayta ishlanmaydi
    assert any("Excel buyurtmalar: 1 ta" in t for t, _ in m.sent)
    m2 = FakeMsg("x", "x")
    database.excel_save("N1", status="done")
    asyncio.run(h._run_open(m2))
    assert "yo'q" in m2.sent[0][0]
