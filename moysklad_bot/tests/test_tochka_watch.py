"""tochka_watch.py: zakaz bermagan tochkalar (7:00), yordamchilarga to'liq qoldiq eslatmasi, /tochkalar ro'yxati."""
import asyncio
import json
import sqlite3
import os
from datetime import datetime
from types import SimpleNamespace

import pytest

import config
import database
import moysklad_api as api
import tg_text
import tochka_watch as tw

BASE = "https://api.moysklad.ru/api/remap/1.2"
TZ = tw.TASHKENT
NOW = datetime(2026, 12, 17, 7, 0, tzinfo=TZ)
ST_OK = f"{BASE}/entity/customerorder/metadata/states/ok"
ST_CANCEL = f"{BASE}/entity/customerorder/metadata/states/cancel"

AGENTS = [
    {"id": "c1", "name": "Бахор", "tags": ["свои"]},
    {"id": "c2", "name": "Чиланзар (Cono) Хокимият", "tags": ["свои"]},
    {"id": "c3", "name": "Чиланзар (Cono) Integro", "tags": ["свои"]},
    {"id": "c4", "name": "Эко бозор Mondo", "tags": ["свои"]},
    {"id": "c5", "name": "Сергили Корзинка", "tags": ["свои"]},
    {"id": "c6", "name": "Сергили Жиз-Биз", "tags": ["свои"]},
    {"id": "c7", "name": "Аэропорт Duty Free", "tags": ["свои"]},
    {"id": "c8", "name": "ООО Ромашка", "tags": []},
]


@pytest.fixture(autouse=True)
def clean():
    with sqlite3.connect(os.environ["DB_PATH"]) as c:
        c.execute("DELETE FROM tochka_watch")
    yield


def cp_row(a):
    return {"id": a["id"], "name": a["name"], "tags": a["tags"],
            "meta": {"href": f"{BASE}/entity/counterparty/{a['id']}", "type": "counterparty"}}


def order(agent, created, items=(), state=ST_OK):
    return {"agent": {"meta": {"href": f"{BASE}/entity/counterparty/{agent}"}}, "created": created,
            "state": {"meta": {"href": state}},
            "positions": {"rows": [{"assortment": {"meta": {"href": f"{BASE}/entity/product/{pid}"}}, "quantity": q}
                                   for pid, q in items]}}


class FakeMS:
    def __init__(self, orders=(), agents=AGENTS):
        self.orders, self.agents, self.calls = list(orders), list(agents), []

    async def __call__(self, method, path, *, params=None, json_body=None):
        assert method == "GET"
        self.calls.append((path, dict(params or {})))
        p = path.replace(BASE, "")
        if p == "/entity/counterparty":
            rows = [cp_row(a) for a in self.agents]
        elif p == "/entity/customerorder/metadata":
            return {"states": [{"name": "Новый", "meta": {"href": ST_OK}}, {"name": "Отменён", "meta": {"href": ST_CANCEL}}]}
        elif p == "/entity/customerorder":
            f = params["filter"]
            lo = f.split("created>=")[1].split(";")[0]
            hi = f.split("created<=")[1]
            rows = [o for o in self.orders if lo <= o["created"] <= hi]
            assert ("expand" in params) == (params["limit"] == 100)          # expand bo'lsa 100 tadan
        else:
            raise AssertionError(p)
        off, lim = params.get("offset", 0), params["limit"]
        assert lim <= 200
        return {"rows": rows[off:off + lim]}


def watch(*ids):
    database.tochka_watch_add([{"agent_id": a["id"], "agent_name": a["name"], "label": ""}
                               for a in AGENTS if a["id"] in ids])


# --- nomlarni moslash ---------------------------------------------------
def test_tokens_ignore_script_and_punctuation():
    assert tw.tokens("Чиланзар (Cono) Integro") == tw.tokens("чиланзар коно integro")
    assert tw.tokens("Эко бозор (Мондо)") == tw.tokens("Эко бозор Mondo")
    assert tw.clean_line("12 Сергили Жиз-Биз") == "Сергили Жиз-Биз"
    assert tw.clean_line("- Бахор") == "Бахор" and tw.clean_line("3. Алгоритм") == "Алгоритм"
    assert tw.clean_line("Сергили - 3 бекат") == "Сергили - 3 бекат"


def test_match_paper_names_to_counterparties():
    agents = [{"id": a["id"], "name": a["name"], "own": "свои" in a["tags"]} for a in AGENTS]
    res = tw.match_names(["Бахор", "Чиланзар Хокимият", "Чиланзар Cono Integro", "Эко бозор (Мондо)",
                          "Аэропорт Duty Free День", "Сергили", "Тошкент сити"], agents)
    exact = {nm: a["id"] for nm, a in res["exact"]}
    assert exact["Бахор"] == "c1" and exact["Чиланзар Хокимият"] == "c2" and exact["Чиланзар Cono Integro"] == "c3"
    assert exact["Эко бозор (Мондо)"] == "c4"
    assert [(nm, a["id"]) for nm, a in res["fuzzy"]] == [("Аэропорт Duty Free День", "c7")]   # tekshirish uchun alohida
    assert [nm for nm, _ in res["ambiguous"]] == ["Сергили"]                                  # ikkita Сергили
    assert res["missing"] == ["Тошкент сити"]
    txt = tw.format_match(res, saved=5, total=5)
    assert "Тошкент сити" in txt and "Taxminan" in txt and "Сергили Корзинка / Сергили Жиз-Биз" in txt



def test_exact_name_wins_over_cono_and_numbered_twins():
    """«Сеул Мун (Мондо)» aniq yozilsa — Cono va «- 2» lar bo'lsa ham o'zi olinadi (avval «bir nechta o'xshash» edi)."""
    agents = [{"id": "s1", "name": "Сеул мун Cono", "own": True},
              {"id": "s2", "name": "Сеул Мун (Мондо)", "own": True},
              {"id": "s3", "name": "Сеул мун - 2.", "own": True},
              {"id": "h1", "name": "High Town Cono", "own": True},
              {"id": "h2", "name": "High Town Mondo", "own": False},
              {"id": "e1", "name": "Эко бозор", "own": False},
              {"id": "e2", "name": "эко БОЗОР", "own": False}]
    res = tw.match_names(["Сеул Мун (Мондо)", "High Town Mondo", "сеул мун cono", "Эко бозор", "Сеул Мун"], agents)
    exact = {nm: a["id"] for nm, a in res["exact"]}
    assert exact == {"Сеул Мун (Мондо)": "s2", "High Town Mondo": "h2", "сеул мун cono": "s1"}
    amb = dict(res["ambiguous"])
    assert {a["id"] for a in amb["Эко бозор"]} == {"e1", "e2"}          # bir xil nomli ikkita kontragent — so'raladi
    assert "Сеул Мун" in amb                                            # qaysi Сеул Мун ekani noma'lum — so'raladi
    assert tw.score("High Town Mondo", "High Town Cono") < tw.score("High Town Mondo", "High Town Mondo")


def test_match_by_counterparty_id_or_link():
    uid = "0b7f3c2e-1a2b-11ef-0a80-0d4e00123456"
    agents = [{"id": uid, "name": "Сеул Мун (Мондо)", "own": True}, {"id": "x", "name": "Сеул мун Cono", "own": True}]
    assert tw.agent_id_of(uid) == uid
    assert tw.agent_id_of(f"https://online.moysklad.ru/app/#company/edit?id={uid.upper()}") == uid
    assert tw.agent_id_of("Сеул Мун") is None
    res = tw.match_names([f"https://online.moysklad.ru/app/#company/edit?id={uid}",
                          "11111111-2222-3333-4444-555555555555"], agents)
    assert [(nm, a["id"]) for nm, a in res["exact"]] == [("Сеул Мун (Мондо)", uid)]
    assert res["missing"] == ["11111111-2222-3333-4444-555555555555"]

def test_seed_runs_once_and_reports(monkeypatch, tmp_path):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"names": ["Бахор", "Чиланзар Хокимият", "Тошкент сити"]}), encoding="utf-8")
    monkeypatch.setattr(tw, "SEED_FILE", seed)
    monkeypatch.setattr(database, "vil_meta_get", lambda k: None)
    flags = {}
    monkeypatch.setattr(database, "vil_meta_set", lambda k, v: flags.update({k: v}))
    monkeypatch.setattr(api, "_request", FakeMS())
    monkeypatch.setattr(config, "ADMIN_IDS", {1})
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, reply_markup=None):
            sent.append((chat_id, text))
    asyncio.run(tw.seed_if_empty(Bot()))
    assert {w["agent_id"] for w in database.tochka_watch_all()} == {"c1", "c2"}
    assert flags == {tw.SEED_FLAG: "1"} and sent and "Тошкент сити" in sent[0][1]
    sent.clear()
    asyncio.run(tw.seed_if_empty(Bot()))                       # ro'yxat bor — qayta ishlamaydi
    assert sent == []


def test_real_seed_file_has_user_list():
    names = json.loads(tw.SEED_FILE.read_text(encoding="utf-8"))["names"]
    assert len(names) == 24 and names[0] == "Бахор" and names[-1] == "Бочка (Мондо)"


# --- 1) zakaz bermagan tochkalar --------------------------------------
def test_missing_report_last_24h_skips_cancelled(monkeypatch):
    watch("c1", "c2", "c3", "c4")
    ms = FakeMS([
        order("c1", "2026-12-16 23:10:00"),                    # Toshkent 17.12 01:10 — hisobga olinadi
        order("c2", "2026-12-16 04:00:00"),                    # 16.12 06:00 — 24 soatdan oldin
        order("c3", "2026-12-16 20:00:00", state=ST_CANCEL),  # bekor qilingan
        order("c8", "2026-12-16 20:00:00"),                    # ro'yxatda yo'q
    ])
    monkeypatch.setattr(api, "_request", ms)
    rep = asyncio.run(tw.missing_report(NOW))
    assert [w["agent_id"] for w in rep["missing"]] == ["c2", "c3", "c4"] and rep["total"] == 4
    f = [c for c in ms.calls if c[0].endswith("/entity/customerorder")][0][1]["filter"]
    assert f == "created>=2026-12-16 05:00:00;created<=2026-12-17 05:00:00"      # Moskva vaqti
    txt = tw.format_missing(rep)
    assert "Zakaz bermagan tochkalar: 3 ta" in txt and "16.12 07:00 — 17.12 07:00" in txt
    assert "1. Чиланзар (Cono) Хокимият" in txt and "3. Эко бозор Mondo" in txt


def test_missing_all_ordered_and_empty_list(monkeypatch):
    monkeypatch.setattr(api, "_request", FakeMS([order("c1", "2026-12-17 01:00:00")]))
    assert asyncio.run(tw.missing_report(NOW)) is None                       # ro'yxat bo'sh — hech narsa
    watch("c1")
    assert tw.format_missing(asyncio.run(tw.missing_report(NOW))).startswith("✅")


def test_missing_list_is_never_cut(monkeypatch):
    many = [{"id": f"x{i}", "name": f"Tochka nomi {i:03}", "tags": []} for i in range(150)]
    database.tochka_watch_add([{"agent_id": a["id"], "agent_name": a["name"]} for a in many])
    monkeypatch.setattr(api, "_request", FakeMS([], agents=many))
    txt = tw.format_missing(asyncio.run(tw.missing_report(NOW)))
    parts = tg_text.split(txt)
    assert "va yana" not in txt and all(len(p) <= 4096 for p in parts)
    assert all(f"Tochka nomi {i:03}" in "\n".join(parts) for i in range(150))


# --- 2) qoldiq eslatmasi ------------------------------------------------
def stock(monkeypatch, rows):
    async def cat(kind, refresh=False):
        return [{"id": "S1", "name": "Green life"}]

    async def table(stores, query="", flt="all", limit=300):
        assert limit >= 100000
        return {"rows": rows}
    monkeypatch.setattr(tw, "get_catalog", cat)
    monkeypatch.setattr(tw, "stock_table", table)


def test_stock_report_only_products_the_points_take(monkeypatch):
    watch("c1", "c2")
    monkeypatch.setattr(config, "TOCHKA_STOCK_DAYS", 7)
    monkeypatch.setattr(config, "TOCHKA_STOCK_COVER", 2)
    ms = FakeMS([
        order("c1", "2026-12-15 10:00:00", [("p1", 70), ("p2", 7), ("p3", 14)]),
        order("c2", "2026-12-16 10:00:00", [("p4", 7)]),
        order("c8", "2026-12-16 10:00:00", [("p5", 700)]),                       # ro'yxatda yo'q tochka
        order("c1", "2026-12-16 11:00:00", [("p1", 70)], state=ST_CANCEL),
    ])
    monkeypatch.setattr(api, "_request", ms)
    stock(monkeypatch, [{"id": "p1", "name": "Смесь", "total": 15}, {"id": "p2", "name": "Какао", "total": 100},
                        {"id": "p3", "name": "Сироп", "total": 0}, {"id": "p4", "name": "Фанта", "total": 1},
                        {"id": "p5", "name": "Кола", "total": 0}])
    rep = asyncio.run(tw.stock_report(NOW))
    assert [r["name"] for r in rep["out"]] == ["Сироп"]                    # Кола: ro'yxatdagi tochkalar olmagan
    assert [r["name"] for r in rep["low"]] == ["Фанта", "Смесь"]           # 1 kunga va 1.5 kunga; Какао yetarli
    txt = tw.format_stock(rep)
    assert "1. Сироп — qoldiq <b>0</b>, kuniga ~2" in txt
    assert "2. Смесь — qoldiq <b>15</b>, kuniga ~10 (~1.5 kunga)" in txt and "Какао" not in txt


def test_stock_report_without_list_uses_all_orders(monkeypatch):
    monkeypatch.setattr(config, "TOCHKA_STOCK_DAYS", 1)
    monkeypatch.setattr(api, "_request", FakeMS([order("c8", "2026-12-16 10:00:00", [("p5", 10)])]))
    stock(monkeypatch, [{"id": "p5", "name": "Кола", "total": 3}])
    rep = asyncio.run(tw.stock_report(NOW))
    assert rep["scope"] == "all" and [r["name"] for r in rep["low"]] == ["Кола"]
    assert "barcha mijozlar" in tw.format_stock(rep)


def test_stock_reminder_full_list_goes_to_helpers(monkeypatch):
    monkeypatch.setattr(config, "TOCHKA_STOCK_DAYS", 1)
    items = [(f"p{i}", 10) for i in range(120)]
    monkeypatch.setattr(api, "_request", FakeMS([order("c1", "2026-12-16 10:00:00", items)]))
    stock(monkeypatch, [{"id": f"p{i}", "name": f"Mahsulotning toliq nomi {i:03}", "total": 1} for i in range(120)])
    monkeypatch.setattr(config, "TOCHKA_STOCK_IDS", {5, 6})
    sent = []

    class Bot:
        async def send_message(self, chat_id, text, reply_markup=None):
            assert len(text) <= 4096
            sent.append((chat_id, text))
    monkeypatch.setattr(tw, "datetime", SimpleNamespace(now=lambda tz=None: NOW))
    asyncio.run(tw.notify_stock(Bot()))
    assert {c for c, _ in sent} == {5, 6}
    for uid in (5, 6):
        joined = "\n".join(t for c, t in sent if c == uid)
        assert "va yana" not in joined
        assert all(f"Mahsulotning toliq nomi {i:03}" in joined for i in range(120))
        assert "kam qolgani: 120 ta" in joined


def test_helpers_default_to_workers_and_admins():
    assert config.TOCHKA_STOCK_IDS >= config.ADMIN_IDS
    assert config.TOCHKA_WATCH_AT == "07:00" and config.TOCHKA_STOCK_AT == "07:00"


def test_next_at():
    assert tw.next_at("07:00", datetime(2026, 12, 17, 6, 59, tzinfo=TZ)) == datetime(2026, 12, 17, 7, 0, tzinfo=TZ)
    assert tw.next_at("07:00", NOW) == datetime(2026, 12, 18, 7, 0, tzinfo=TZ)
    assert tw.next_at("") is None and tw.next_at("abc") is None


# --- /tochkalar buyrug'i ------------------------------------------------
class Msg:
    def __init__(self):
        self.out = []

    async def answer(self, text, reply_markup=None):
        assert len(text) <= 4096
        self.out.append(text)


def test_cmd_tochkalar_replace_add_remove(monkeypatch):
    from handlers import tochkalar as h
    monkeypatch.setattr(api, "_request", FakeMS())
    m = Msg()
    asyncio.run(h.cmd_list(m, SimpleNamespace(args="1 Бахор\n2 Чиланзар Хокимият\n3 Тошкент сити")))
    assert {w["agent_id"] for w in database.tochka_watch_all()} == {"c1", "c2"}
    assert "Тошкент сити" in m.out[-1]
    asyncio.run(h.cmd_add(m, SimpleNamespace(args="Сергили Корзинка")))
    assert len(database.tochka_watch_all()) == 3
    asyncio.run(h.cmd_remove(m, SimpleNamespace(args="Бахор")))
    assert {w["agent_id"] for w in database.tochka_watch_all()} == {"c2", "c5"}
    m.out.clear()
    asyncio.run(h.cmd_list(m, SimpleNamespace(args=None)))
    assert "Kuzatiladigan tochkalar: 2 ta" in m.out[0] and "(Чиланзар Хокимият)" in m.out[0]
    asyncio.run(h.cmd_list(m, SimpleNamespace(args="Тошкент сити")))      # hech biri topilmasa eski ro'yxat qoladi
    assert len(database.tochka_watch_all()) == 2


def test_tg_text_split_keeps_every_line():
    lines = [f"qator {i}" * 20 for i in range(500)]
    parts = tg_text.chunks(lines)
    assert all(len(p) <= tg_text.LIMIT for p in parts)
    assert "\n".join(parts).split("\n") == lines
    assert tg_text.chunks(["x" * 9000]) == ["x" * 3800, "x" * 3800, "x" * 1400]
