"""tochka_close.py — «Точка» holatidagi otgruzkalar qarzini bosqichma-bosqich tartibga solish (tochka_qarz.py skriptining bot versiyasi).

Bosqichlar (to'g'ri tartib: hisobot -> bolish -> ortiqcha -> taqsimlash -> yopish):
  hisobot     Hech narsa o'zgartirmaydi. Xulosa + CSV fayllar (har bosqich rejasi, oldingi bosqichlar bajarilgan deb hisoblab).
  bolish      Bir nechta «Точка» otgruzkaga bog'langan katta ПКОni har otgruzka uchun alohida ПКОga bo'ladi, katta ПКО o'chiriladi.
  ortiqcha    Переплатадаги «свои» tochkalarda (Склад Мондо'dan tashqari) bot/skript yaratgan eng yangi ПКОlar kamaytiriladi
              yoki o'chiriladi, balans 0 bo'lguncha.
  taqsimlash  Tochkaning bog'lanmagan to'lovlari (ПКО va Входящий платеж ichidagi bo'sh summa) uning to'lanmagan «Точка»
              otgruzkalariga bog'lanadi. Yangi pul yaratilmaydi.
  yopish      To'lanmagan har «Точка» otgruzkaga alohida ПКО, eng eskisidan, tochkaning haqiqiy qarzidan oshmasdan
              (hammasini=True bo'lsa qarzga qaramay).
  qaytarish   «yopish» yaratgan ПКОlarni o'chiradi (faqat shular).

Qoidalar: faqat «Точка» statusidagi otgruzkalar; «Не оплачено», «Оплачено» va boshqalarga tegilmaydi; har otgruzka alohida
ПКО bilan. Yaratilgan ПКОlarga izoh yozilmaydi (foydalanuvchi qoidasi): qaysi ПКОni bot yaratgani bot bazasida
(tochka_pko jadvali) saqlanadi. Eski skript yaratgan ПКОlar izohidagi #tochka-bolish / #tochka-yopish belgisidan taniladi.
O'chiriladigan yoki o'zgartiriladigan har hujjatning to'liq nusxasi oldin tochka_backup jadvaliga yoziladi, har amal
tochka_actions jadvaliga. Yozuvchi (POST/PUT/DELETE) so'rovlar hech qachon ko'r-ko'rona takrorlanmaydi: xato bo'lsa
MoySklad qayta o'qib tekshiriladi. Pul tiyinda (1 so'm = 100). Telegramga bog'liq emas.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone

import config
import database
import moysklad_api as api

logger = logging.getLogger(__name__)

STATE_NAME = config.SHIP_DEMAND_STATE          # «Точка»
GROUP_SVOI = "свои"
EXCLUDE_OVERPAY = {"Склад Мондо"}              # g'alati eski balans, tegilmaydi
OLD_MARK_BOLISH = "#tochka-bolish"              # eski skript izohidagi belgilar (faqat o'qiladi)
OLD_MARK_YOPISH = "#tochka-yopish"
DEFAULT_DAN = "2000-01-01"                      # MoySklad ochilgandan beri
POST_CHUNK = 20                                 # bitta POST'da nechta ПКО (30 s ichida javob kelsin)
DELETE_CHUNK = 50
TASHKENT = timezone(timedelta(hours=5))

Progress = Callable[[str], Awaitable[None]] | None


class TochkaCloseError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato."""


# ----------------------------------------------------------------------
# Yordamchilar
# ----------------------------------------------------------------------
def _h(obj: dict | None) -> str:
    return (((obj or {}).get("meta") or {}).get("href") or "").split("?")[0]


def _meta(href: str, typ: str) -> dict:
    return {"href": href, "type": typ, "mediaType": "application/json"}


def som(kop: int | float) -> str:
    return f"{(kop or 0) / 100:,.2f}".replace(",", " ")


def money(kop: int | float) -> str:
    return f"{(kop or 0) / 100:,.0f}".replace(",", " ")


def ms_now() -> str:
    """MoySklad vaqti (Moskva, UTC+3)."""
    return (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")


def _ms_ago(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=3) - timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")


def valid_dan(s: str) -> bool:
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


async def _say(progress: Progress, text: str) -> None:
    if progress:
        try:
            await progress(text)
        except Exception:                                   # progress xabari xatosi ishni to'xtatmasin
            logger.warning("progress xabari yangilanmadi", exc_info=True)


# ----------------------------------------------------------------------
# Bot bazasi: yaratilgan ПКОlar, amallar, zaxira nusxalar
# ----------------------------------------------------------------------
def _record_pko(doc: dict, step: str, demand: dict, run_id: str, user_id: int) -> None:
    with database._conn() as c:
        c.execute("INSERT OR REPLACE INTO tochka_pko (id, name, step, demand_id, demand_name, agent, sum, run_id, user_id, "
                  "created_at, deleted_at) VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
                  (doc.get("id"), str(doc.get("name", "")), step, demand["id"], demand["name"], demand["agent"],
                   int(doc.get("sum") or 0), run_id, user_id, int(time.time())))


def _mark_deleted(doc_id: str) -> None:
    with database._conn() as c:
        c.execute("UPDATE tochka_pko SET deleted_at = ? WHERE id = ?", (int(time.time()), doc_id))


def _update_pko_sum(doc_id: str, new: int) -> None:
    with database._conn() as c:
        c.execute("UPDATE tochka_pko SET sum = ? WHERE id = ?", (new, doc_id))


def bot_pkos() -> dict[str, str]:
    """O'chirilmagan, bot yaratgan ПКОlar: id -> bosqich (bolish | yopish)."""
    with database._conn() as c:
        return {r["id"]: r["step"] for r in c.execute("SELECT id, step FROM tochka_pko WHERE deleted_at IS NULL")}


def log_action(run_id: str, user_id: int, step: str, action: str, doc_type: str, doc_id: str, doc_name: str,
               agent: str, summa: int, note: str = "") -> None:
    with database._conn() as c:
        c.execute("INSERT INTO tochka_actions (created_at, run_id, user_id, step, action, doc_type, doc_id, doc_name, agent, sum, "
                  "note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (int(time.time()), run_id, user_id, step, action, doc_type, doc_id, str(doc_name), agent, int(summa), note))


def _backup(run_id: str, step: str, doc_type: str, doc: dict) -> None:
    with database._conn() as c:
        c.execute("INSERT INTO tochka_backup (created_at, run_id, step, doc_type, doc_id, doc_name, json) VALUES (?,?,?,?,?,?,?)",
                  (int(time.time()), run_id, step, doc_type, doc.get("id"), str(doc.get("name", "")),
                   json.dumps(doc, ensure_ascii=False)))


def actions_csv(limit: int = 20000) -> bytes:
    with database._conn() as c:
        rows = c.execute("SELECT * FROM tochka_actions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return _csv(["vaqt", "bosqich", "amal", "hujjat", "id", "nomer", "kontragent", "summa", "izoh", "admin", "seans"],
                [[datetime.fromtimestamp(r["created_at"], TASHKENT).strftime("%Y-%m-%d %H:%M:%S"), r["step"], r["action"],
                  r["doc_type"], r["doc_id"], r["doc_name"], r["agent"], som(r["sum"] or 0), r["note"], r["user_id"],
                  r["run_id"]] for r in reversed(rows)])


def backups_json(limit: int = 5000) -> bytes:
    with database._conn() as c:
        rows = c.execute("SELECT * FROM tochka_backup ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = [{"vaqt": datetime.fromtimestamp(r["created_at"], TASHKENT).strftime("%Y-%m-%d %H:%M:%S"), "bosqich": r["step"],
            "tur": r["doc_type"], "seans": r["run_id"], "hujjat": json.loads(r["json"])} for r in reversed(rows)]
    return json.dumps(out, ensure_ascii=False, indent=1).encode("utf-8")


def _csv(header: list, rows: list) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


# ----------------------------------------------------------------------
# Ma'lumot (har qator darrov qisqartiriladi — telefon xotirasi uchun)
# ----------------------------------------------------------------------
def _ops(r: dict) -> list[dict]:
    out = []
    for o in r.get("operations") or []:
        m = o.get("meta") or {}
        out.append({"href": (m.get("href") or "").split("?")[0], "type": m.get("type", ""), "linkedSum": int(o.get("linkedSum") or 0)})
    return out


def _mark(desc: str | None) -> str | None:
    d = desc or ""
    if OLD_MARK_BOLISH in d:
        return "bolish"
    if OLD_MARK_YOPISH in d:
        return "yopish"
    return None


def _pay_row(r: dict, kind: str) -> dict:
    return {"kind": kind, "id": r.get("id") or _h(r).rsplit("/", 1)[-1], "href": _h(r), "name": str(r.get("name", "?")),
            "moment": r.get("moment") or "", "sum": int(r.get("sum") or 0), "agent": _h(r.get("agent")),
            "org": _h(r.get("organization")), "ops": _ops(r), "old_mark": _mark(r.get("description"))}


def _dem_row(r: dict) -> dict:
    return {"id": r.get("id") or _h(r).rsplit("/", 1)[-1], "href": _h(r), "name": str(r.get("name", "?")),
            "moment": r.get("moment") or "", "sum": int(r.get("sum") or 0), "payed": int(r.get("payedSum") or 0),
            "agent": _h(r.get("agent")), "org": _h(r.get("organization")), "applicable": r.get("applicable", True) is not False}


class Data:
    """MoySklad'dan bir marta o'qilgan holat. load() bilan to'ldiriladi."""

    def __init__(self, dan: str = DEFAULT_DAN):
        self.dan = dan
        self.state_href = ""
        self.cashin_state: dict | None = None
        self.agents: dict[str, dict] = {}       # href -> {"name", "svoi"}
        self.orgs: dict[str, str] = {}
        self.balance: dict[str, int] = {}
        self.demands: dict[str, dict] = {}      # href -> qator
        self.cashins: list[dict] = []
        self.paymentins: list[dict] = []
        self.bot_pkos: dict[str, str] = {}

    async def load(self, progress: Progress = None) -> Data:
        meta = await api._request("GET", "/entity/demand/metadata")
        st = [s for s in meta.get("states", []) if s.get("name") == STATE_NAME]
        if not st:
            raise TochkaCloseError(f"MoySklad'da «{STATE_NAME}» statusi topilmadi.")
        self.state_href = st[0]["meta"]["href"].split("?")[0]
        cmeta = await api._request("GET", "/entity/cashin/metadata")
        cs = [s for s in cmeta.get("states", []) if str(s.get("name", "")).lower().startswith("оплачен")]
        self.cashin_state = cs[0]["meta"] if cs else None

        await _say(progress, "kontragentlar")
        async for page in api.iter_rows("/entity/counterparty"):
            for c in page:
                self.agents[_h(c)] = {"name": c.get("name", ""), "svoi": GROUP_SVOI in [t.lower() for t in c.get("tags") or []]}
        async for page in api.iter_rows("/entity/organization"):
            for o in page:
                self.orgs[_h(o)] = o.get("name", "")

        await _say(progress, "balanslar")
        async for page in api.iter_rows("/report/counterparty"):
            for r in page:
                self.balance[_h(r.get("counterparty"))] = int(round(r.get("balance") or 0))

        await _say(progress, f"«{STATE_NAME}» otgruzkalar")
        flt = f"state={self.state_href};moment>={self.dan} 00:00:00"
        async for page in api.iter_rows("/entity/demand", {"filter": flt}):
            for d in page:
                row = _dem_row(d)
                self.demands[row["href"]] = row

        relevant = {d["agent"] for d in self.demands.values()} | {h for h, a in self.agents.items() if a["svoi"]}
        await _say(progress, "приходный ордерлар")
        async for page in api.iter_rows("/entity/cashin", {"filter": f"moment>={self.dan} 00:00:00"}):
            self.cashins += [x for x in (_pay_row(r, "cashin") for r in page) if x["agent"] in relevant]
        await _say(progress, "входящий платежлар")
        async for page in api.iter_rows("/entity/paymentin", {"filter": f"moment>={self.dan} 00:00:00"}):
            self.paymentins += [x for x in (_pay_row(r, "paymentin") for r in page) if x["agent"] in relevant]
        self.bot_pkos = bot_pkos()
        return self

    def aname(self, href: str) -> str:
        return self.agents.get(href, {}).get("name") or "?"

    def is_svoi(self, href: str) -> bool:
        return self.agents.get(href, {}).get("svoi", False)

    def made_by_us(self, c: dict) -> str | None:
        """Bot yoki eski skript yaratgan ПКО bo'lsa — bosqich nomi (bolish | yopish)."""
        return self.bot_pkos.get(c["id"]) or c.get("old_mark")

    def lumps(self) -> tuple[list[dict], list[tuple[dict, str]]]:
        """Katta ПКОlar: 2+ «Точка» otgruzkaga bog'langan va summasi to'liq taqsimlangan."""
        out, skipped = [], []
        for c in self.cashins:
            ops = c["ops"]
            if len(ops) < 2 or not all(o["href"] in self.demands for o in ops):
                continue
            if sum(o["linkedSum"] for o in ops) != c["sum"]:
                skipped.append((c, "summa to'liq taqsimlanmagan"))
                continue
            out.append(c)
        return out, skipped

    def unpaid(self) -> list[dict]:
        """To'liq to'lanmagan, o'tkazilgan «Точка» otgruzkalar (o'tkazilmagani qarz hosil qilmaydi)."""
        return [d for d in self.demands.values() if d["applicable"] and d["payed"] < d["sum"]]


async def load(dan: str = DEFAULT_DAN, progress: Progress = None) -> Data:
    return await Data(dan).load(progress)


# ----------------------------------------------------------------------
# Rejalar (skriptdagi bilan bir xil mantiq)
# ----------------------------------------------------------------------
def plan_bolish(D: Data) -> tuple[list[dict], list[tuple[dict, str]], list[dict]]:
    lumps, skipped = D.lumps()
    rows = [{"lump": c, "demand": D.demands[o["href"]], "sum": o["linkedSum"]} for c in lumps for o in c["ops"]]
    return lumps, skipped, rows


def plan_ortiqcha(D: Data, bolish_rows: list[dict]) -> list[dict]:
    """Переплатадаги «свои» tochkalar: eng yangi otgruzkalarning bot/skript ПКОlari kamaytiriladi."""
    plan = []
    for href, bal in D.balance.items():
        if bal <= 0 or not D.is_svoi(href) or D.aname(href) in EXCLUDE_OVERPAY:
            continue
        cands = []
        for r in bolish_rows:
            if r["lump"]["agent"] == href:
                cands.append((r["demand"]["moment"], "bolish", r, r["sum"], r["demand"]))
        for c in D.cashins:
            if D.made_by_us(c) and len(c["ops"]) == 1 and c["agent"] == href and c["ops"][0]["href"] in D.demands:
                cands.append((D.demands[c["ops"][0]["href"]]["moment"], "pko", c, c["sum"], D.demands[c["ops"][0]["href"]]))
        cands.sort(key=lambda x: x[0], reverse=True)
        left = bal
        for _mom, kind, obj, s, d in cands:
            if left <= 0:
                break
            cut = min(s, left)
            plan.append({"agent": href, "kind": kind, "obj": obj, "old": s, "cut": cut, "new": s - cut, "demand": d, "balance": bal})
            left -= cut
        if left > 0:
            plan.append({"agent": href, "kind": "qoldi", "obj": None, "old": 0, "cut": 0, "new": 0, "demand": None,
                         "balance": bal, "left": left})
    return plan


def plan_taqsimlash(D: Data) -> list[dict]:
    """Bog'lanmagan to'lov summasini shu tochkaning to'lanmagan «Точка» otgruzkalariga bog'lash (eskisidan)."""
    by_agent: dict[str, list[dict]] = {}
    for d in D.unpaid():
        by_agent.setdefault(d["agent"], []).append(d)
    for v in by_agent.values():
        v.sort(key=lambda x: x["moment"])
    rem = {d["href"]: d["sum"] - d["payed"] for d in D.unpaid()}
    pays = []
    for docs in (D.cashins, D.paymentins):
        for c in docs:
            if c["agent"] not in by_agent:
                continue
            free = c["sum"] - sum(o["linkedSum"] for o in c["ops"])
            if free > 0:
                pays.append((c["moment"], c, free))
    pays.sort(key=lambda x: x[0])
    plan = []
    for _mom, c, free in pays:
        links = []
        for d in by_agent[c["agent"]]:
            if free <= 0:
                break
            if rem[d["href"]] <= 0:
                continue
            x = min(free, rem[d["href"]])
            links.append((d, x))
            rem[d["href"]] -= x
            free -= x
        if links:
            plan.append({"kind": c["kind"], "pay": c, "agent": c["agent"], "links": links})
    return plan


def plan_yopish(D: Data, hammasini: bool = False) -> list[dict]:
    debt = {h: max(0, -b) for h, b in D.balance.items()}
    rows = []
    for d in sorted(D.unpaid(), key=lambda x: x["moment"]):
        rem = d["sum"] - d["payed"]
        if hammasini:
            amt, why = rem, "to'liq"
        else:
            left = debt.get(d["agent"], 0)
            amt = min(rem, left)
            why = "to'liq" if amt == rem else ("qisman: qarz tugadi" if amt > 0 else "o'tkazildi: tochkada qarz qolmagan")
            debt[d["agent"]] = left - amt
        rows.append({"demand": d, "rem": rem, "amt": amt, "why": why})
    return rows


def plan_qaytarish(D: Data) -> list[dict]:
    """«yopish» yaratgan ПКОlar: bot bazasida yozilganlari + eski skript belgisi borlari."""
    return [c for c in D.cashins if D.bot_pkos.get(c["id"]) == "yopish" or c.get("old_mark") == "yopish"]


# ----------------------------------------------------------------------
# Hisobot
# ----------------------------------------------------------------------
def _org(D: Data, href: str) -> str:
    return D.orgs.get(href, "")


def hisobot(D: Data, hammasini: bool = False) -> dict:
    """Xulosa va CSV fayllar. Keyingi bosqichlar oldingilari bajarilgan deb hisoblanadi (skriptdagi kabi).
    D ichidagi raqamlar simulyatsiya uchun o'zgaradi — keyin D ishlatilmasin."""
    files: list[tuple[str, bytes]] = []
    over = {h for h, b in D.balance.items() if b > 0 and D.is_svoi(h) and D.aname(h) not in EXCLUDE_OVERPAY}
    ortiqcha_oldin = {h: D.balance[h] for h in over}
    tochka_agents = {d["agent"] for d in D.demands.values()}
    files.append(("balanslar.csv", _csv(
        ["kontragent", "guruh_svoi", "balans_som", "izoh"],
        [[D.aname(h), "ha" if D.is_svoi(h) else "", som(b), "переплата" if b > 0 else ("qarz" if b < 0 else "0")]
         for h, b in sorted(D.balance.items(), key=lambda x: x[1]) if D.is_svoi(h) or (b != 0 and h in tochka_agents)])))

    lumps, skipped, brows = plan_bolish(D)
    files.append(("reja_bolish.csv", _csv(
        ["katta_PKO", "sana", "kontragent", "PKO_summa", "otgruzka", "otgruzka_sana", "otgruzka_tashkiloti", "yangi_PKO_summa"],
        [[r["lump"]["name"], r["lump"]["moment"][:16], D.aname(r["lump"]["agent"]), som(r["lump"]["sum"]), r["demand"]["name"],
          r["demand"]["moment"][:16], _org(D, r["demand"]["org"]), som(r["sum"])] for r in brows])))
    if skipped:
        files.append(("bolinmaydigan_PKO.csv", _csv(["PKO", "sana", "kontragent", "sabab"],
                                                    [[c["name"], c["moment"][:16], D.aname(c["agent"]), why] for c, why in skipped])))

    oplan = plan_ortiqcha(D, brows)
    files.append(("reja_ortiqcha.csv", _csv(
        ["kontragent", "balans", "otgruzka", "otgruzka_sana", "PKO_summa", "olib_tashlanadi", "qoladi", "amal"],
        [[D.aname(p["agent"]), som(p["balance"]), p["demand"]["name"] if p["demand"] else "",
          p["demand"]["moment"][:16] if p["demand"] else "", som(p["old"]), som(p["cut"]), som(p["new"]),
          ("o'chiriladi" if p["new"] == 0 else "kamaytiriladi") if p["kind"] != "qoldi"
          else f"bot ПКОsi yetmadi, {som(p['left'])} qo'lda ko'rish kerak"] for p in oplan])))
    for p in oplan:                                         # simulyatsiya: ortiqcha bajarilgan deb
        if p["kind"] != "qoldi" and p["demand"]:
            p["demand"]["payed"] -= p["cut"]
            D.balance[p["agent"]] -= p["cut"]

    tplan = plan_taqsimlash(D)
    files.append(("reja_taqsimlash.csv", _csv(
        ["kontragent", "tolov_turi", "tolov_nomer", "tolov_sana", "otgruzka", "otgruzka_sana", "bog_lanadi"],
        [[D.aname(p["agent"]), "ПКО" if p["kind"] == "cashin" else "Входящий платеж", p["pay"]["name"], p["pay"]["moment"][:16],
          d["name"], d["moment"][:16], som(x)] for p in tplan for d, x in p["links"]])))
    for p in tplan:
        for d, x in p["links"]:
            d["payed"] += x

    ub = []
    for docs in (D.cashins, D.paymentins):
        for c in docs:
            if c["agent"] not in over:
                continue
            linked = sum(o["linkedSum"] for o in c["ops"])
            if c["sum"] - linked > 0:
                ub.append([D.aname(c["agent"]), som(ortiqcha_oldin[c["agent"]]), "ПКО" if c["kind"] == "cashin" else "Входящий платеж",
                           c["name"], c["moment"][:16], som(c["sum"]), som(linked), som(c["sum"] - linked)])
    files.append(("bog_lanmagan_tolovlar.csv", _csv(
        ["kontragent", "переплата", "hujjat", "nomer", "sana", "summa", "nakladnoyga_bog_langan", "bog_lanmagan_qismi"], ub)))

    yrows = plan_yopish(D, hammasini)
    files.append(("reja_yopish.csv", _csv(
        ["otgruzka", "sana", "kontragent", "tashkilot", "summa", "tolangan", "qolgan", "PKO_summa", "izoh"],
        [[r["demand"]["name"], r["demand"]["moment"][:16], D.aname(r["demand"]["agent"]), _org(D, r["demand"]["org"]),
          som(r["demand"]["sum"]), som(r["demand"]["payed"]), som(r["rem"]), som(r["amt"]), r["why"]] for r in yrows])))

    summary = {
        "dan": D.dan, "demands": len(D.demands), "unpaid": len(yrows), "unpaid_sum": sum(r["rem"] for r in yrows),
        "lumps": len(lumps), "bolish_rows": len(brows), "skipped": len(skipped),
        "ortiqcha": sum(1 for p in oplan if p["kind"] != "qoldi"), "ortiqcha_sum": sum(p["cut"] for p in oplan if p["kind"] != "qoldi"),
        "ortiqcha_manual": sum(1 for p in oplan if p["kind"] == "qoldi"),
        "taqsim": sum(len(p["links"]) for p in tplan), "taqsim_sum": sum(x for p in tplan for _, x in p["links"]),
        "yopish": sum(1 for r in yrows if r["amt"] > 0), "yopish_sum": sum(r["amt"] for r in yrows if r["amt"] > 0),
        "qaytarish": len(plan_qaytarish(D)),
    }
    return {"summary": summary, "files": files}


def has_work(s: dict) -> bool:
    return any(s[k] for k in ("lumps", "ortiqcha", "ortiqcha_manual", "taqsim", "yopish"))


def summary_text(s: dict) -> str:
    dan = "hammasi" if s["dan"] == DEFAULT_DAN else f"{s['dan']} dan"
    lines = [f"📊 <b>«{STATE_NAME}» qarz hisoboti</b> ({dan})",
             f"To'lanmagan «{STATE_NAME}» otgruzka: <b>{s['unpaid']} ta</b>, qolgan qarz <b>{money(s['unpaid_sum'])}</b> so'm", "",
             f"1️⃣ Bo'lish: {s['lumps']} ta katta ПКО → {s['bolish_rows']} ta alohida ПКО"
             + (f" ({s['skipped']} tasi bo'linmaydi)" if s["skipped"] else ""),
             f"2️⃣ Ortiqcha: {s['ortiqcha']} ta ПКО kamayadi/o'chadi, jami {money(s['ortiqcha_sum'])}"
             + (f" · {s['ortiqcha_manual']} ta tochkani qo'lda ko'rish kerak" if s["ortiqcha_manual"] else ""),
             f"3️⃣ Taqsimlash: {s['taqsim']} ta otgruzka eski to'lovga bog'lanadi, jami {money(s['taqsim_sum'])}",
             f"4️⃣ Yopish: {s['yopish']} ta yangi ПКО, jami {money(s['yopish_sum'])}"]
    if s["qaytarish"]:
        lines.append(f"↩️ Qaytarish mumkin: {s['qaytarish']} ta «yopish» ПКОsi")
    lines += ["", "<i>2–4 raqamlari oldingi bosqichlar bajarilgan deb hisoblangan. Har bosqich tugmasi rejani yangidan "
              "o'qib ko'rsatadi, tasdiqlamaguningizcha hech narsa o'zgarmaydi.</i>"]
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Bosqich rejasi (ko'rsatish + tasdiqlashda solishtirish uchun imzo)
# ----------------------------------------------------------------------
STEPS = ("bolish", "ortiqcha", "taqsimlash", "yopish", "qaytarish")
DELETING = {"bolish", "qaytarish"}            # ortiqcha — o'chirish bo'lsa (plan["deletes"] > 0)


def step_plan(D: Data, step: str, hammasini: bool = False) -> dict:
    """-> {"step", "count", "total", "deletes", "sig", "text", "file": (nom, baytlar), "items", ...}"""
    if step == "bolish":
        lumps, skipped, rows = plan_bolish(D)
        sig = tuple(sorted((c["id"], c["sum"], tuple((o["href"], o["linkedSum"]) for o in c["ops"])) for c in lumps))
        text = (f"✂️ <b>Bo'lish</b>: {len(lumps)} ta katta ПКО → {len(rows)} ta alohida ПКО (har otgruzkaga bittadan), "
                f"jami {money(sum(c['sum'] for c in lumps))} so'm. Keyin katta ПКОlar <b>o'chiriladi</b> "
                f"(nusxasi bot bazasida saqlanadi). Balans o'zgarmaydi."
                + (f"\nℹ️ {len(skipped)} ta ПКО bo'linmaydi (summasi to'liq taqsimlanmagan)." if skipped else ""))
        f = ("reja_bolish.csv", _csv(["katta_PKO", "sana", "kontragent", "PKO_summa", "otgruzka", "otgruzka_sana", "yangi_PKO_summa"],
                                     [[r["lump"]["name"], r["lump"]["moment"][:16], D.aname(r["lump"]["agent"]), som(r["lump"]["sum"]),
                                       r["demand"]["name"], r["demand"]["moment"][:16], som(r["sum"])] for r in rows]))
        return {"step": step, "count": len(lumps), "total": sum(c["sum"] for c in lumps), "deletes": len(lumps), "sig": sig,
                "text": text, "file": f, "items": lumps}
    if step == "ortiqcha":
        plan = plan_ortiqcha(D, [])
        acts = [p for p in plan if p["kind"] == "pko"]
        manual = [p for p in plan if p["kind"] == "qoldi"]
        dels = sum(1 for p in acts if p["new"] == 0)
        sig = tuple(sorted((p["obj"]["id"], p["old"], p["new"]) for p in acts))
        text = (f"➖ <b>Ortiqcha</b>: переплатадаги «свои» tochkalarda {len(acts)} ta ПКО o'zgaradi, jami "
                f"{money(sum(p['cut'] for p in acts))} so'm olib tashlanadi: {dels} tasi <b>o'chiriladi</b>, "
                f"{len(acts) - dels} tasi kamaytiriladi. «Склад Мондо»ga tegilmaydi."
                + (f"\n⚠️ {len(manual)} ta tochkada bot ПКОsi yetmaydi — CSV'da «qo'lda ko'rish kerak»." if manual else ""))
        f = ("reja_ortiqcha.csv", _csv(["kontragent", "balans", "PKO", "otgruzka", "otgruzka_sana", "PKO_summa", "olib_tashlanadi",
                                        "qoladi", "amal"],
                                       [[D.aname(p["agent"]), som(p["balance"]), p["obj"]["name"] if p["obj"] else "",
                                         p["demand"]["name"] if p["demand"] else "", p["demand"]["moment"][:16] if p["demand"] else "",
                                         som(p["old"]), som(p["cut"]), som(p["new"]),
                                         ("o'chiriladi" if p["new"] == 0 else "kamaytiriladi") if p["kind"] == "pko"
                                         else f"qo'lda ko'rish kerak: {som(p['left'])}"] for p in plan]))
        return {"step": step, "count": len(acts), "total": sum(p["cut"] for p in acts), "deletes": dels, "sig": sig,
                "text": text, "file": f, "items": acts}
    if step == "taqsimlash":
        plan = plan_taqsimlash(D)
        n = sum(len(p["links"]) for p in plan)
        tot = sum(x for p in plan for _, x in p["links"])
        sig = tuple(sorted((p["pay"]["id"], tuple((d["id"], x) for d, x in p["links"])) for p in plan))
        text = (f"🔗 <b>Taqsimlash</b>: {len(plan)} ta mavjud to'lov {n} ta «{STATE_NAME}» otgruzkaga bog'lanadi, jami "
                f"{money(tot)} so'm. Yangi pul yaratilmaydi, balans o'zgarmaydi.")
        f = ("reja_taqsimlash.csv", _csv(["kontragent", "tolov_turi", "tolov_nomer", "tolov_sana", "otgruzka", "otgruzka_sana", "bog_lanadi"],
                                         [[D.aname(p["agent"]), "ПКО" if p["kind"] == "cashin" else "Входящий платеж", p["pay"]["name"],
                                           p["pay"]["moment"][:16], d["name"], d["moment"][:16], som(x)]
                                          for p in plan for d, x in p["links"]]))
        return {"step": step, "count": n, "total": tot, "deletes": 0, "sig": sig, "text": text, "file": f, "items": plan}
    if step == "yopish":
        allrows = plan_yopish(D, hammasini)
        rows = [r for r in allrows if r["amt"] > 0]
        tot = sum(r["amt"] for r in rows)
        sig = tuple((r["demand"]["id"], r["amt"]) for r in rows)
        text = (f"✅ <b>Yopish</b>: {len(rows)} ta «{STATE_NAME}» otgruzkaga alohida ПКО yaratiladi (bugungi sana, izohsiz), "
                f"jami {money(tot)} so'm."
                + (" <b>Qarzga qaramay hammasi.</b>" if hammasini else " Har tochkada haqiqiy qarz 0 bo'lguncha, eskisidan."))
        skipped = len(allrows) - len(rows)
        if skipped:
            text += f"\nℹ️ {skipped} ta otgruzka o'tkazildi: tochkada qarz qolmagan (CSV'da)."
        f = ("reja_yopish.csv", _csv(["otgruzka", "sana", "kontragent", "tashkilot", "summa", "tolangan", "qolgan", "PKO_summa", "izoh"],
                                     [[r["demand"]["name"], r["demand"]["moment"][:16], D.aname(r["demand"]["agent"]),
                                       _org(D, r["demand"]["org"]), som(r["demand"]["sum"]), som(r["demand"]["payed"]), som(r["rem"]),
                                       som(r["amt"]), r["why"]] for r in allrows]))
        return {"step": step, "count": len(rows), "total": tot, "deletes": 0, "sig": sig, "text": text, "file": f,
                "items": rows, "hammasini": hammasini}
    if step == "qaytarish":
        mine = plan_qaytarish(D)
        n_bot = sum(1 for c in mine if D.bot_pkos.get(c["id"]) == "yopish")
        tot = sum(c["sum"] for c in mine)
        sig = tuple(sorted((c["id"], c["sum"]) for c in mine))
        text = (f"↩️ <b>Qaytarish</b>: «yopish» yaratgan {len(mine)} ta ПКО <b>o'chiriladi</b>, jami {money(tot)} so'm "
                f"(bot: {n_bot} ta, eski skript: {len(mine) - n_bot} ta). Otgruzkalar yana to'lanmagan bo'ladi.")
        f = ("reja_qaytarish.csv", _csv(["PKO", "sana", "kontragent", "summa", "kim_yaratgan"],
                                        [[c["name"], c["moment"][:16], D.aname(c["agent"]), som(c["sum"]),
                                          "bot" if D.bot_pkos.get(c["id"]) else "eski skript"] for c in mine]))
        return {"step": step, "count": len(mine), "total": tot, "deletes": len(mine), "sig": sig, "text": text, "file": f,
                "items": mine}
    raise TochkaCloseError(f"Noma'lum bosqich: {step}")


# ----------------------------------------------------------------------
# Bajarish
# ----------------------------------------------------------------------
class Run:
    """Bitta bosqichni bajarish natijasi."""

    def __init__(self, step: str, run_id: str, user_id: int, live: bool):
        self.step, self.run_id, self.user_id, self.live = step, run_id, user_id, live
        self.done = 0               # bajarilgan amallar soni
        self.created: list[dict] = []
        self.deleted: list[str] = []
        self.changed: list[str] = []
        self.skipped: list[str] = []
        self.problems: list[str] = []   # foydalanuvchi ko'rishi shart bo'lgan muammolar
        self.stopped = False

    def log(self, action: str, doc_type: str, doc_id: str, name: str, agent: str, summa: int, note: str = "") -> None:
        log_action(self.run_id, self.user_id, self.step, action, doc_type, doc_id, name, agent, summa, note)


def _cashin_body(D: Data, d: dict, amount: int, moment: str) -> dict:
    body = {"organization": {"meta": _meta(d["org"], "organization")},
            "agent": {"meta": _meta(d["agent"], "counterparty")},
            "sum": amount, "moment": moment, "applicable": True,
            "operations": [{"meta": _meta(d["href"], "demand"), "linkedSum": amount}]}   # izoh yozilmaydi
    if D.cashin_state:
        body["state"] = {"meta": D.cashin_state}
    return body


async def _get(kind: str, doc_id: str) -> dict | None:
    try:
        return await api._request("GET", f"/entity/{kind}/{doc_id}")
    except api.MoySkladNotFound:
        return None


async def _find_created(bodies: list[dict], since: str) -> list[dict | None]:
    """POST javobi kelmagan bo'lsa: shu vaqtdan beri o'zgargan ПКОlar ichidan har reja qatoriga mos (1 ta bog'lanish,
    o'sha otgruzka, o'sha summa) hujjatni topadi. Topilmaganlar uchun None."""
    await asyncio.sleep(3)
    found: dict[tuple[str, int], list[dict]] = {}
    async for page in api.iter_rows("/entity/cashin", {"filter": f"updated>={since}"}):
        for r in page:
            ops = _ops(r)
            if len(ops) == 1:
                found.setdefault((ops[0]["href"], int(r.get("sum") or 0)), []).append(r)
    out = []
    for b in bodies:
        key = (b["operations"][0]["meta"]["href"], b["sum"])
        lst = found.get(key) or []
        out.append(lst.pop(0) if lst else None)
    return out


async def _post_cashins(R: Run, D: Data, items: list[tuple[dict, dict]], progress: Progress, label: str) -> bool:
    """items: [(otgruzka, body)]. Bo'laklab yaratadi, har yaratilganini bazaga yozadi. -> hammasi yaratildimi.
    Xato bo'lsa takrorlamaydi: MoySklad qayta o'qiladi, topilganlari yoziladi, qolganlari muammo sifatida qaytadi."""
    all_ok = True
    for i in range(0, len(items), POST_CHUNK):
        chunk = items[i:i + POST_CHUNK]
        bodies = [b for _, b in chunk]
        since = _ms_ago(60)
        try:
            res = await api._request("POST", "/entity/cashin", json_body=bodies)
            if isinstance(res, dict):
                res = [res]
        except api.MoySkladError as e:
            logger.warning("Tochka %s: POST xatosi, MoySklad'dan tekshirilmoqda: %s", R.step, e)
            res = await _find_created(bodies, since)
            missing = [d["name"] for (d, _), r in zip(chunk, res, strict=False) if r is None]
            if missing:
                R.problems.append(f"{len(missing)} ta ПКО yaratilmadi ({e}): " + ", ".join(missing[:15]))
                all_ok = False
        for (d, b), r in zip(chunk, res or [], strict=False):
            if not isinstance(r, dict) or r.get("errors") or not r.get("id"):
                if isinstance(r, dict) and r.get("errors"):
                    R.problems.append(f"{d['name']}: {str((r['errors'][0] or {}).get('error', 'xato'))[:120]}")
                    all_ok = False
                continue
            _record_pko(r, R.step, d, R.run_id, R.user_id)
            R.created.append({"id": r["id"], "name": str(r.get("name", "")), "sum": int(r.get("sum") or b["sum"]), "demand": d["name"]})
            R.log("yaratildi", "cashin", r["id"], r.get("name", ""), D.aname(d["agent"]), int(r.get("sum") or b["sum"]),
                  f"otgruzka {d['name']}")
            R.done += 1
        await _say(progress, f"{label}: {min(i + POST_CHUNK, len(items))}/{len(items)}")
        if not all_ok:
            return False
    return True


async def _delete_one(kind: str, doc_id: str) -> bool:
    """O'chiradi. Javob kelmasa — qayta o'qib tekshiradi (takrorlamaydi). -> o'chdimi."""
    try:
        await api._request("DELETE", f"/entity/{kind}/{doc_id}")
        return True
    except api.MoySkladNotFound:
        return True
    except api.MoySkladError:
        return await _get(kind, doc_id) is None


def _restore_body(full: dict) -> dict:
    keep = ("name", "moment", "applicable", "sum", "description", "paymentPurpose")
    body = {k: full[k] for k in keep if k in full}
    for k in ("organization", "agent", "state", "salesChannel", "project", "contract", "organizationAccount"):
        if full.get(k, {}).get("meta"):
            body[k] = {"meta": full[k]["meta"]}
    body["operations"] = [{"meta": o["meta"], "linkedSum": o.get("linkedSum", 0)} for o in full.get("operations") or []]
    return body


async def run_bolish(D: Data, plan: dict, R: Run, progress: Progress = None) -> Run:
    for n, c in enumerate(plan["items"], 1):
        full = await _get("cashin", c["id"])
        if not full or int(full.get("sum") or 0) != c["sum"] or [(o["href"], o["linkedSum"]) for o in _ops(full)] != \
                [(o["href"], o["linkedSum"]) for o in c["ops"]]:
            R.skipped.append(f"{c['name']} (o'zgargan yoki o'chirilgan)")
            continue
        items = [(D.demands[o["href"]], _cashin_body(D, D.demands[o["href"]], o["linkedSum"], (full.get("moment") or ms_now())[:19]))
                 for o in c["ops"]]
        _backup(R.run_id, R.step, "cashin", full)
        if not await _delete_one("cashin", c["id"]):
            R.problems.append(f"Katta ПКО {c['name']} o'chmadi — to'xtatildi.")
            R.stopped = True
            break
        _mark_deleted(c["id"])
        R.deleted.append(c["name"])
        R.log("o'chirildi (bo'lish)", "cashin", c["id"], c["name"], D.aname(c["agent"]), c["sum"],
              json.dumps([{"href": o["href"], "linkedSum": o["linkedSum"]} for o in c["ops"]]))
        before = len(R.created)
        ok = await _post_cashins(R, D, items, None, "")
        if not ok:
            if len(R.created) == before:                   # birortasi ham yaratilmadi — katta ПКОni nusxadan tiklaymiz
                try:
                    back = await api._request("POST", "/entity/cashin", json_body=_restore_body(full))
                    R.log("tiklandi (bo'lish xatosi)", "cashin", back.get("id", ""), back.get("name", ""), D.aname(c["agent"]), c["sum"])
                    R.problems.append(f"{c['name']} bo'linmadi, katta ПКО nusxadan qayta tiklandi (№{back.get('name', '?')}).")
                except api.MoySkladError as e:
                    R.problems.append(f"DIQQAT: {c['name']} o'chirildi, bo'laklari yaratilmadi va tiklab ham bo'lmadi ({e}). "
                                      "Nusxasi /tochka_tarix faylida.")
            else:
                R.problems.append(f"DIQQAT: {c['name']} o'chirildi, bo'laklarining bir qismi yaratilmadi. /tochka_tarix ni ko'ring.")
            R.stopped = True
            break
        await _say(progress, f"bo'lish: {n}/{len(plan['items'])}")
    return R


async def run_ortiqcha(D: Data, plan: dict, R: Run, progress: Progress = None) -> Run:
    for n, p in enumerate(plan["items"], 1):
        c = p["obj"]
        full = await _get("cashin", c["id"])
        ops = _ops(full or {})
        if not full or int(full.get("sum") or 0) != p["old"] or len(ops) != 1 or ops[0]["href"] != c["ops"][0]["href"]:
            R.skipped.append(f"{c['name']} (o'zgargan yoki o'chirilgan)")
            continue
        _backup(R.run_id, R.step, "cashin", full)
        if p["new"] == 0:
            if not await _delete_one("cashin", c["id"]):
                R.problems.append(f"{c['name']} o'chmadi — to'xtatildi.")
                R.stopped = True
                break
            _mark_deleted(c["id"])
            R.deleted.append(c["name"])
            R.log("o'chirildi (ortiqcha)", "cashin", c["id"], c["name"], D.aname(p["agent"]), p["old"], p["demand"]["name"])
        else:
            body = {"sum": p["new"], "operations": [{"meta": full["operations"][0]["meta"], "linkedSum": p["new"]}]}
            try:
                await api._request("PUT", f"/entity/cashin/{c['id']}", json_body=body)
            except api.MoySkladError as e:
                now = await _get("cashin", c["id"])
                if not now or int(now.get("sum") or 0) != p["new"]:
                    R.problems.append(f"{c['name']} kamaytirilmadi ({e}) — to'xtatildi.")
                    R.stopped = True
                    break
            _update_pko_sum(c["id"], p["new"])
            R.changed.append(c["name"])
            R.log("kamaytirildi (ortiqcha)", "cashin", c["id"], c["name"], D.aname(p["agent"]), p["cut"],
                  f"{p['demand']['name']}: {som(p['old'])} -> {som(p['new'])}")
        R.done += 1
        await _say(progress, f"ortiqcha: {n}/{len(plan['items'])}")
    return R


async def run_taqsimlash(D: Data, plan: dict, R: Run, progress: Progress = None) -> Run:
    for n, p in enumerate(plan["items"], 1):
        c = p["pay"]
        full = await _get(p["kind"], c["id"])
        if not full:
            R.skipped.append(f"{c['name']} (o'chirilgan)")
            continue
        cur = full.get("operations") or []
        want = sum(x for _, x in p["links"])
        free = int(full.get("sum") or 0) - sum(int(o.get("linkedSum") or 0) for o in cur)
        if free < want or [(o["href"], o["linkedSum"]) for o in _ops(full)] != [(o["href"], o["linkedSum"]) for o in c["ops"]]:
            R.skipped.append(f"{c['name']} (o'zgargan)")
            continue
        _backup(R.run_id, R.step, p["kind"], full)
        ops = [{"meta": o["meta"], "linkedSum": o.get("linkedSum", 0)} for o in cur]
        ops += [{"meta": _meta(d["href"], "demand"), "linkedSum": x} for d, x in p["links"]]
        try:
            await api._request("PUT", f"/entity/{p['kind']}/{c['id']}", json_body={"operations": ops})
        except api.MoySkladError as e:
            now = await _get(p["kind"], c["id"])
            got = {o["href"] for o in _ops(now or {})}
            if not now or not all(d["href"] in got for d, _ in p["links"]):
                R.problems.append(f"{c['name']} bog'lanmadi ({e}) — to'xtatildi.")
                R.stopped = True
                break
        R.changed.append(c["name"])
        R.log("bog'landi (taqsimlash)", p["kind"], c["id"], c["name"], D.aname(p["agent"]), want,
              ", ".join(d["name"] for d, _ in p["links"]))
        R.done += len(p["links"])
        await _say(progress, f"taqsimlash: {n}/{len(plan['items'])}")
    return R


async def run_yopish(D: Data, plan: dict, R: Run, progress: Progress = None) -> Run:
    m = ms_now()
    items = [(r["demand"], _cashin_body(D, r["demand"], r["amt"], m)) for r in plan["items"]]
    if not await _post_cashins(R, D, items, progress, "yopish"):
        R.stopped = True
    return R


async def run_qaytarish(D: Data, plan: dict, R: Run, progress: Progress = None) -> Run:
    mine = plan["items"]
    for i in range(0, len(mine), DELETE_CHUNK):
        chunk = []
        for c in mine[i:i + DELETE_CHUNK]:
            full = await _get("cashin", c["id"])
            if not full:
                _mark_deleted(c["id"])
                R.skipped.append(f"{c['name']} (allaqachon yo'q)")
                continue
            _backup(R.run_id, R.step, "cashin", full)
            chunk.append(c)
        if not chunk:
            continue
        try:
            await api._request("POST", "/entity/cashin/delete", json_body=[{"meta": _meta(c["href"], "cashin")} for c in chunk])
            gone = chunk
        except api.MoySkladError as e:
            logger.warning("Tochka qaytarish: o'chirish xatosi, tekshirilmoqda: %s", e)
            gone = [c for c in chunk if await _get("cashin", c["id"]) is None]
            left = [c["name"] for c in chunk if c not in gone]
            if left:
                R.problems.append(f"{len(left)} ta ПКО o'chmadi ({e}): " + ", ".join(left[:15]))
                R.stopped = True
        for c in gone:
            _mark_deleted(c["id"])
            R.deleted.append(c["name"])
            R.log("o'chirildi (qaytarish)", "cashin", c["id"], c["name"], D.aname(c["agent"]), c["sum"])
            R.done += 1
        await _say(progress, f"qaytarish: {min(i + DELETE_CHUNK, len(mine))}/{len(mine)}")
        if R.stopped:
            break
    return R


RUNNERS = {"bolish": run_bolish, "ortiqcha": run_ortiqcha, "taqsimlash": run_taqsimlash, "yopish": run_yopish,
           "qaytarish": run_qaytarish}


async def execute(step: str, *, dan: str, hammasini: bool, sig: tuple, run_id: str, user_id: int,
                  live: bool | None = None, progress: Progress = None) -> tuple[Run | None, dict]:
    """Tasdiqlangandan keyin: ma'lumot qayta o'qiladi, reja qayta tuziladi. Reja ko'rsatilganidan farq qilsa — hech narsa
    qilinmaydi, (None, yangi_reja) qaytadi. Aks holda bajariladi -> (Run, reja)."""
    live = config.DEBT_LIVE if live is None else live
    D = await load(dan, progress)
    plan = step_plan(D, step, hammasini)
    if plan["sig"] != sig:
        return None, plan
    R = Run(step, run_id, user_id, live)
    if not live or not plan["count"]:
        return R, plan
    log_action(run_id, user_id, step, "boshlandi", "", "", "", "", plan["total"], f"{plan['count']} ta")
    try:
        await RUNNERS[step](D, plan, R, progress)
    finally:
        log_action(run_id, user_id, step, "tugadi", "", "", "", "", 0,
                   f"bajarildi {R.done}, o'tkazildi {len(R.skipped)}, muammo {len(R.problems)}")
    return R, plan


# ----------------------------------------------------------------------
# Kunlik xulosa (faqat o'qiladi, hech narsa yozilmaydi)
# ----------------------------------------------------------------------
DAILY_KEY = "tochka_close_daily"


def daily_enabled() -> bool:
    return (database.vil_meta_get(DAILY_KEY) or "1") == "1" and bool(config.TOCHKA_CLOSE_REPORT_AT)


def set_daily(on: bool) -> None:
    database.vil_meta_set(DAILY_KEY, "1" if on else "0")


def _next_at(hhmm: str, now: datetime | None = None) -> datetime | None:
    try:
        hh, mm = (int(x) for x in hhmm.split(":"))
        now = now or datetime.now(TASHKENT)
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except (ValueError, AttributeError):
        return None
    return t if t > now else t + timedelta(days=1)


lock = asyncio.Lock()          # bir vaqtda bitta «Точка» ishi (o'qish ham ko'p so'rov qiladi)


async def daily_loop(bot) -> None:
    """Har kuni TOCHKA_CLOSE_REPORT_AT da faqat hisobot xulosasi adminlarga (ish bo'lsa). Avtomatik yozish yo'q."""
    import tg_text
    while True:
        t = _next_at(config.TOCHKA_CLOSE_REPORT_AT)
        if not t:
            logger.info("«Точка» kunlik hisoboti o'chiq (TOCHKA_CLOSE_REPORT_AT bo'sh).")
            return
        await asyncio.sleep(max((t - datetime.now(TASHKENT)).total_seconds(), 1))
        if not daily_enabled():
            continue
        try:
            async with lock:
                s = hisobot(await load())["summary"]
            if not has_work(s):
                continue
            text = summary_text(s).split("\n\n<i>")[0] + "\n\nBatafsil va bajarish: /tochka_hisobot · o'chirish: /tochka_kunlik off"
            for uid in config.ADMIN_IDS:
                try:
                    await tg_text.send_long(bot, uid, text)
                except Exception:
                    logger.exception("«Точка» kunlik hisobotini yuborib bo'lmadi (%s)", uid)
        except Exception:
            logger.exception("«Точка» kunlik hisoboti xatosi")
