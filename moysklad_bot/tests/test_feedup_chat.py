"""Feed Up rasmlari chatda: albom (bir vaqtda kelgan ko'p rasm) BITTA ro'yxatga yig'iladi, ro'yxat pastga chiqadi."""
import asyncio

import feedup
import feedup_photo
from handlers import feedup_chat as fc
from tests.test_feedup_photo import PRODUCTS, ai_json


class FakeMsg:
    def __init__(self, log, uid=7, text=""):
        self.log, self.text = log, text
        self.from_user = type("U", (), {"id": uid, "full_name": "t"})()
        self.media_group_id = None
        self.deleted = False

    async def answer(self, text, reply_markup=None):
        m = FakeMsg(self.log, self.from_user.id, text)
        m.kb = [b.text for row in reply_markup.inline_keyboard for b in row] if reply_markup else []
        self.log.append(m)
        return m

    async def edit_text(self, text, reply_markup=None):
        self.text = text
        self.kb = [b.text for row in reply_markup.inline_keyboard for b in row] if reply_markup else []

    async def delete(self):
        self.deleted = True


def test_album_of_25_photos_goes_into_one_list(monkeypatch):
    monkeypatch.setattr(fc, "_DEBOUNCE", 0.05)
    monkeypatch.setattr(fc, "_AI_SEM", None)
    agents = [{"id": "A", "name": "Feed Up - Малика", "price_type": "Feed Up"}]

    async def fa():
        return agents

    async def fp():
        return ([{"id": str(i), "name": n, "price": 1, "prices": {}} for i, n in enumerate(PRODUCTS)], [])
    monkeypatch.setattr(feedup, "feed_agents", fa)
    monkeypatch.setattr(feedup, "feed_products", fp)
    n = {"i": 0, "fail": 0}

    async def rd(b64, mt):
        n["i"] += 1
        k = n["i"]
        await asyncio.sleep(0.01 * (k % 5))
        if k == 13:
            raise feedup_photo.FeedupPhotoError("xira")
        return feedup_photo.build(ai_json("11 Малика(023)", f"no-{k}", "", 1, ""))
    monkeypatch.setattr(feedup_photo, "read", rd)

    async def main():
        fc._AI_SEM = asyncio.Semaphore(3)
        log = []
        src = FakeMsg(log)
        first = await fc.try_handle(src, "x", "image/jpeg")          # birinchisi ro'yxatni ochadi
        rest = await asyncio.gather(*(fc.try_handle(src, "x", "image/jpeg") for _ in range(24)))
        await asyncio.sleep(0.3)
        return first, rest, log
    first, rest, log = asyncio.run(main())
    assert first and all(rest)
    cards = [m for m in log if m.text.startswith("📦") and not m.deleted]
    assert len(cards) == 1                                          # bitta ro'yxat, eskilari o'chirilgan
    card = cards[0]
    assert "Feed Up zakazlari: 24 ta" in card.text and "1 ta rasmni o'qib bo'lmadi" in card.text
    assert card.kb[0] == "✅ 24 ta otgruzka yaratish"
    assert log[-1] is card                                          # ro'yxat chatning eng pastida


def test_created_shipment_has_no_comment(monkeypatch):
    import database
    calls = []

    async def cd(agent_id, store_id, qty, description=""):
        calls.append(description)
        return {"id": "D1", "name": "777"}

    async def ds(uid):
        return None, {"id": "S1", "name": "Ombor"}
    monkeypatch.setattr(feedup, "create_demand", cd)
    monkeypatch.setattr(fc, "default_selection", ds)
    monkeypatch.setattr(database, "save_document", lambda *a, **k: None)
    log = []
    o = feedup_photo.build(ai_json("11 Малика(023)", "no-izoh-1", "", 1, "Assorti"))
    s = fc._new_session(9, FakeMsg(log, uid=9))
    s["orders"].append({"order": o, "cands": [], "pick": {"id": "A", "name": "Feed Up - Малика"}, "by": "kod",
                        "qty": [5, 5, 5, 5], "names": PRODUCTS, "how": "teng", "dup": None, "result": None,
                        "error": None, "asked": True})

    class CB:
        data = f"fu:go:{s['sid']}"
        from_user = type("U", (), {"id": 9, "full_name": "t"})()
        message = FakeMsg(log, uid=9)

        async def answer(self, *a, **k):
            pass
    asyncio.run(fc.cb_go(CB()))
    assert calls == [""] and s["orders"][0]["result"] == "777"
