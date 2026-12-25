"""
database.py — SQLite bilan ishlash.
Foydalanuvchi loglari va yaratilgan hujjatlar tarixini saqlaydi.
"""
import sqlite3
import json
import time
from contextlib import contextmanager

from config import DB_PATH


# documents jadvaliga keyin qo'shilgan ustunlar (tarix ko'rinishi uchun)
_DOC_EXTRA_COLUMNS = {
    "user_name": "TEXT",      # kim yaratgan (Telegram ismi)
    "source": "TEXT",         # chat | app
    "counterparty": "TEXT",
    "total": "REAL",          # jami summa (so'm)
    "org_name": "TEXT",
    "store_name": "TEXT",
}


@contextmanager
def _conn():
    """Har safar yangi ulanish ochib, avtomatik yopadigan yordamchi."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Bazani va jadvallarni (agar yo'q bo'lsa) yaratadi."""
    with _conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS logs (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER,
                action     TEXT,
                payload    TEXT,
                created_at INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_settings (
                user_id  INTEGER PRIMARY KEY,
                org_id   TEXT,
                store_id TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER,
                doc_type    TEXT,        -- supply | demand | loss
                ms_id       TEXT,        -- MoySklad hujjat ID
                ms_name     TEXT,        -- hujjat raqami
                created_at  INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ship_orders (
                order_id    TEXT PRIMARY KEY,   -- MoySklad buyurtma ID
                order_name  TEXT,
                status      TEXT,               -- pending | done | rejected
                demand_name TEXT,
                created_at  INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS announced_orders (
                order_id   TEXT PRIMARY KEY,   -- yangi zakaz haqida xabar yuborilgan buyurtma
                created_at INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS announce_msgs (
                order_id   TEXT NOT NULL,       -- yangi zakaz xabari (keyin «otgruzka qilindi» deb yangilanadi)
                chat_id    INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                text       TEXT,
                PRIMARY KEY (order_id, chat_id, message_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS standards (
                name TEXT PRIMARY KEY,           -- mahsulot nomi (MoySklad'dagi)
                step REAL NOT NULL,              -- bitta qadam (pachka/korobka)
                min  REAL,                       -- eng kam miqdor
                up   REAL NOT NULL DEFAULT 0.5,  -- yuqoriga yaxlitlash chegarasi
                unit TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vil_items (
                alias   TEXT PRIMARY KEY,        -- yuk xatidagi qisqa nom
                product TEXT NOT NULL,           -- MoySklad nomi (bir nechta bo'lsa «;» bilan)
                per     REAL NOT NULL DEFAULT 1, -- 1 birlik = necha dona (ШАРИК: 1 soni = 3 dona)
                price   REAL,                    -- qo'lda narx (bo'sh = MoySklad «Вилоят» narxi)
                note    TEXT,
                hint    TEXT,                    -- bot taklifi (MoySklad nomi), tasdiqlanmagan
                grp     TEXT NOT NULL DEFAULT ''  -- '' / vil = viloyat, kond = konditor (alohida holat bilan)
            )
            """
        )
        for col in ("hint TEXT", "grp TEXT NOT NULL DEFAULT ''"):
            try:
                conn.execute(f"ALTER TABLE vil_items ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        conn.execute("CREATE TABLE IF NOT EXISTS vil_meta (k TEXT PRIMARY KEY, v TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS box_sizes (product_id TEXT PRIMARY KEY, name TEXT, qty REAL NOT NULL)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS count_docs (       -- sanash: kunlik hujjat (kun+ombor+tur -> hujjat)
                day TEXT NOT NULL, store_id TEXT NOT NULL, kind TEXT NOT NULL,
                doc_id TEXT NOT NULL, doc_name TEXT,
                PRIMARY KEY (day, store_id, kind)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS count_log (        -- sanash tarixi
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, user_id INTEGER,
                store_id TEXT, store_name TEXT, product_id TEXT, name TEXT,
                system REAL, counted REAL, diff REAL, kind TEXT, doc_name TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vil_branches (
                alias TEXT PRIMARY KEY,          -- yuk xatidagi filial nomi
                agent TEXT NOT NULL DEFAULT ''   -- MoySklad kontragent nomi (bo'sh = alias bo'yicha qidiriladi)
            )
            """
        )
        # Eski («Izoh nazorati») sxemasi: comment_aliases(k, alias, product_id, product_name) — yangi lug'at sxemasiga ko'chiriladi
        cols = {r[1] for r in conn.execute("PRAGMA table_info(comment_aliases)")}
        legacy = [tuple(r) for r in conn.execute("SELECT k, alias, product_name FROM comment_aliases")] if "k" in cols and "phrase" not in cols else None
        if legacy is not None:
            conn.execute("ALTER TABLE comment_aliases RENAME TO comment_aliases_legacy")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS excel_orders (     -- Excel buyurtmalar (do'kon zanjiri): № -> holat
                number TEXT PRIMARY KEY, store TEXT NOT NULL DEFAULT '', payload TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'waiting',   -- waiting (narx/kontragent kutilmoqda) | order (zakaz bor) | done
                note TEXT NOT NULL DEFAULT '', order_id TEXT NOT NULL DEFAULT '', order_name TEXT NOT NULL DEFAULT '',
                demand_name TEXT NOT NULL DEFAULT '', total REAL NOT NULL DEFAULT 0, created_at INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS comment_aliases (    -- «Izoh lug'ati»: tochka yozuvi -> MoySklad mahsuloti (admin o'rgatadi)
                alias   TEXT PRIMARY KEY,        -- solishtirish kaliti (kichik harf, lotin->kirill)
                phrase  TEXT NOT NULL,           -- admin yozgandek ko'rinadigan nom
                product TEXT NOT NULL,           -- MoySklad nomi (bir nechta bo'lsa «;» bilan)
                per     REAL NOT NULL DEFAULT 1, -- 1 blok/quti = necha dona (faqat izohda blok/quti yozilganda)
                created_at INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        for k, alias, product_name in legacy or []:
            if k and product_name:
                conn.execute("INSERT OR IGNORE INTO comment_aliases (alias, phrase, product, per, created_at) VALUES (?, ?, ?, 1, ?)",
                             (k, alias or k, product_name, int(time.time())))
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chain_store (      -- zanjir do'koni -> MoySklad kontragenti
                store_key  TEXT PRIMARY KEY,
                agent_id   TEXT,
                agent_name TEXT,
                updated_at INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chain_products (   -- zanjir shtrixkodi/SKU -> MoySklad mahsuloti (nom bo'yicha topilganda eslab qolinadi)
                code         TEXT PRIMARY KEY,
                product_id   TEXT NOT NULL,
                product_name TEXT,
                updated_at   INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chain_orders (     -- Excel zakazlar: holati va qayta urinish uchun ma'lumot
                order_no      TEXT PRIMARY KEY,
                store_key     TEXT,
                store_name    TEXT,
                status        TEXT,
                ms_order_id   TEXT,
                ms_order_name TEXT,
                demand_name   TEXT,
                total         REAL,
                payload       TEXT,
                note          TEXT,
                created_at    INTEGER,
                updated_at    INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS salesdoc_done (     -- SalesDoc buyurtmasi MoySklad otgruzkasiga yozildi (ikki marta emas)
                sd_id      TEXT PRIMARY KEY,
                day        TEXT,
                status     TEXT,                           -- pending | done
                doc_name   TEXT,
                created_at INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS order_groups (      -- buyurtmalari o'qiladigan Telegram guruhlari (/guruh_tanlash)
                chat_id    INTEGER PRIMARY KEY,
                title      TEXT,
                added_by   INTEGER,
                created_at INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS group_senders (     -- guruhda yozgan odam -> MoySklad kontragenti (eslab qolinadi)
                user_id    INTEGER PRIMARY KEY,
                agent_id   TEXT NOT NULL,
                agent_name TEXT,
                updated_at INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tochka_watch (      -- kuzatiladigan tochkalar (/tochkalar): zakaz bermaganlar 7:00 da
                agent_id   TEXT PRIMARY KEY,
                agent_name TEXT NOT NULL,
                label      TEXT,                           -- ro'yxatda qanday yozilgan (qog'ozdagi nom)
                added_at   INTEGER
            )
            """
        )
        # Kafelardagi vannalar hisobi (vanna.py)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vanna_cafes (      -- vanna beriladigan kafelar
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id   TEXT NOT NULL UNIQUE,          -- MoySklad kontragenti (otgruzkalar shu bo'yicha olinadi)
                agent_name TEXT NOT NULL,
                label      TEXT NOT NULL,                 -- kafening to'liq nomi (yordamchi yozgan)
                created_at INTEGER NOT NULL,
                created_by INTEGER,
                created_by_name TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vanna_events (     -- kim, qachon, nima yozgani (tarix)
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                cafe_id   INTEGER NOT NULL,
                kind      TEXT NOT NULL,                  -- start | set | return
                qty       INTEGER NOT NULL,
                at        INTEGER NOT NULL,               -- unix vaqt
                user_id   INTEGER,
                user_name TEXT,
                note      TEXT,
                rid       TEXT UNIQUE                     -- ilovadan ikki marta bosilsa ham bitta yozuv
            )
            """
        )
        conn.execute("CREATE TABLE IF NOT EXISTS vanna_meta (k TEXT PRIMARY KEY, v TEXT)")
        # Snabjeniya: guruhga kelgan postavshik nakladnoylari -> Оприходование (kirim.py, handlers/kirim.py)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kirim_groups (      -- nakladnoy rasmlari o'qiladigan guruhlar (/kirim_guruh)
                chat_id    INTEGER PRIMARY KEY,
                title      TEXT,
                added_by   INTEGER,
                created_at INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kirim_aliases (     -- nakladnoydagi nom -> MoySklad tovari (bir marta o'rgatiladi)
                akey         TEXT PRIMARY KEY,             -- viloyat.key(nom)
                alias        TEXT NOT NULL,                -- nakladnoyda qanday yozilgan
                product_id   TEXT NOT NULL,
                product_name TEXT NOT NULL,
                per          REAL NOT NULL DEFAULT 1,      -- nakladnoydagi 1 birlik = MoySklad'da nechta
                updated_at   INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kirim_notes (       -- «Izohlar»: nakladnoylarni qanday tushunish kerakligi (AI'ga beriladi)
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                text       TEXT NOT NULL,
                created_by INTEGER,
                created_at INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kirim_log (         -- nazorat: har bir nakladnoy va uning taqdiri
                sid        TEXT PRIMARY KEY,
                chat_id    INTEGER,
                message_id INTEGER,
                link       TEXT,
                sender     TEXT,
                supplier   TEXT,
                number     TEXT,
                inv_date   TEXT,
                total      REAL,
                status     TEXT,                           -- kutilmoqda | tasdiqlandi | bekor
                enter_name TEXT,
                comment    TEXT,
                user_name  TEXT,                           -- kim tasdiqladi / bekor qildi
                created_at INTEGER,
                updated_at INTEGER
            )
            """
        )
        conn.execute("""CREATE TABLE IF NOT EXISTS tochka_pko (       -- «Точка» bosqichlari yaratgan ПКОlar (izoh o'rniga belgi)
            id TEXT PRIMARY KEY, name TEXT, step TEXT, demand_id TEXT, demand_name TEXT, agent TEXT, sum INTEGER,
            run_id TEXT, user_id INTEGER, created_at INTEGER, deleted_at INTEGER)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS tochka_actions (   -- «Точка» bosqichlarining har bir amali (log)
            id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER, run_id TEXT, user_id INTEGER, step TEXT,
            action TEXT, doc_type TEXT, doc_id TEXT, doc_name TEXT, agent TEXT, sum INTEGER, note TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS tochka_backup (    -- o'chirish/o'zgartirishdan oldingi to'liq nusxa (JSON)
            id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER, run_id TEXT, step TEXT, doc_type TEXT,
            doc_id TEXT, doc_name TEXT, json TEXT)""")
        # Tarix uchun qo'shimcha ustunlar (eski bazalarga ham qo'shiladi)
        have = {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}
        for name, sql_type in _DOC_EXTRA_COLUMNS.items():
            if name not in have:
                conn.execute(f"ALTER TABLE documents ADD COLUMN {name} {sql_type}")


def log(user_id: int, action: str, payload: dict | None = None) -> None:
    """Foydalanuvchi amalini logga yozadi."""
    with _conn() as conn:
        conn.execute(
            "INSERT INTO logs (user_id, action, payload, created_at) VALUES (?, ?, ?, ?)",
            (user_id, action, json.dumps(payload or {}, ensure_ascii=False), int(time.time())),
        )


def save_document(user_id: int, doc_type: str, ms_id: str, ms_name: str, *,
                  user_name: str = "", source: str = "", counterparty: str = "",
                  total: float = 0.0, org_name: str = "", store_name: str = "") -> None:
    """Yaratilgan MoySklad hujjatini tarixga yozadi (kim, qachon, qayerdan, qancha)."""
    with _conn() as conn:
        conn.execute(
            "INSERT INTO documents (user_id, doc_type, ms_id, ms_name, created_at, "
            "user_name, source, counterparty, total, org_name, store_name) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, doc_type, ms_id, ms_name, int(time.time()),
             user_name[:100], source, counterparty[:200], float(total or 0),
             org_name[:200], store_name[:200]),
        )


def list_documents(limit: int = 30, offset: int = 0, doc_type: str | None = None,
                   user_id: int | None = None) -> list[dict]:
    """Bot va ilova orqali yaratilgan hujjatlar, yangisi birinchi."""
    where, args = [], []
    if doc_type:
        where.append("doc_type = ?")
        args.append(doc_type)
    if user_id is not None:
        where.append("user_id = ?")
        args.append(user_id)
    sql = ("SELECT id, user_id, user_name, doc_type, ms_id, ms_name, created_at, source, "
           "counterparty, total, org_name, store_name FROM documents"
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY id DESC LIMIT ? OFFSET ?")
    with _conn() as conn:
        rows = conn.execute(sql, (*args, limit, offset)).fetchall()
    return [{
        "id": r["id"], "user_id": r["user_id"], "user_name": r["user_name"] or "",
        "type": r["doc_type"], "ms_id": r["ms_id"] or "", "name": r["ms_name"] or "",
        "created_at": r["created_at"] or 0, "source": r["source"] or "",
        "counterparty": r["counterparty"] or "", "total": r["total"] or 0.0,
        "org_name": r["org_name"] or "", "store_name": r["store_name"] or "",
    } for r in rows]


def get_user_settings(user_id: int) -> dict:
    """Foydalanuvchi oxirgi tanlagan tashkilot va ombor ID lari."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT org_id, store_id FROM user_settings WHERE user_id = ?", (user_id,)
        ).fetchone()
    return {"org_id": row["org_id"], "store_id": row["store_id"]} if row else {}


def set_user_setting(user_id: int, field: str, value: str) -> None:
    """field: 'org_id' yoki 'store_id'. Tanlovni eslab qoladi."""
    if field not in ("org_id", "store_id"):
        raise ValueError(field)
    with _conn() as conn:
        conn.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user_id,))
        conn.execute(f"UPDATE user_settings SET {field} = ? WHERE user_id = ?", (value, user_id))


# ----------------------------------------------------------------------
# Avto-otgruzka: qaysi buyurtma uchun xabar yuborilgani / otgruzka qilingani
# ----------------------------------------------------------------------
def ship_claim(order_id: str, order_name: str = "") -> bool:
    """Buyurtmani 'xabar yuborildi' deb belgilaydi. Allaqachon belgilangan bo'lsa False."""
    with _conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO ship_orders (order_id, order_name, status, created_at) "
            "VALUES (?, ?, 'pending', ?)",
            (order_id, order_name, int(time.time())),
        )
        return cur.rowcount == 1


def ship_get(order_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM ship_orders WHERE order_id = ?", (order_id,)).fetchone()
        return dict(row) if row else None


def ship_set_status(order_id: str, status: str, demand_name: str | None = None) -> None:
    with _conn() as conn:
        if demand_name is not None:
            conn.execute("UPDATE ship_orders SET status = ?, demand_name = ? WHERE order_id = ?",
                         (status, demand_name, order_id))
        else:
            conn.execute("UPDATE ship_orders SET status = ? WHERE order_id = ?", (status, order_id))


def ship_forget(order_id: str) -> None:
    """Buyurtma «Собран» dan chiqsa yozuvni o'chiramiz (qayta «Собран» bo'lsa yana so'raydi)."""
    with _conn() as conn:
        conn.execute("DELETE FROM ship_orders WHERE order_id = ? AND status != 'done'", (order_id,))


def announce_claim(order_id: str) -> bool:
    """Yangi zakaz haqida xabar yuborishni "band qiladi". Allaqachon band bo'lsa False (takrorlanmaydi)."""
    with _conn() as conn:
        cur = conn.execute("INSERT OR IGNORE INTO announced_orders (order_id, created_at) VALUES (?, ?)",
                           (order_id, int(time.time())))
        return cur.rowcount == 1


def announce_msg_add(order_id: str, chat_id: int, message_id: int, text: str) -> None:
    with _conn() as conn:
        conn.execute("INSERT OR REPLACE INTO announce_msgs (order_id, chat_id, message_id, text) VALUES (?, ?, ?, ?)",
                     (order_id, chat_id, message_id, text))
        conn.execute("DELETE FROM announce_msgs WHERE rowid IN (SELECT rowid FROM announce_msgs ORDER BY rowid DESC LIMIT -1 OFFSET 2000)")


def announce_msgs(order_id: str) -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM announce_msgs WHERE order_id = ?", (order_id,))]


def announce_release(order_id: str) -> None:
    """Xabar yuborib bo'lmasa — belgini olib tashlaymiz (keyingi tekshiruvda qayta uriniladi)."""
    with _conn() as conn:
        conn.execute("DELETE FROM announced_orders WHERE order_id = ?", (order_id,))


# ----------------------------------------------------------------------
# Standartlar (mahsulot qadamlari) — Mini ilovadan tahrirlanadi
# ----------------------------------------------------------------------
def standards_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT name, step, min, up, unit FROM standards ORDER BY lower(name)")]


def standards_count() -> int:
    with _conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM standards").fetchone()[0]


def standard_set(name: str, step: float, minimum: float | None, up: float, unit: str | None) -> None:
    with _conn() as conn:
        conn.execute("INSERT INTO standards (name, step, min, up, unit) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT(name) DO UPDATE SET step=excluded.step, min=excluded.min, up=excluded.up, unit=excluded.unit",
                     (name, step, minimum, up, unit))


def standard_delete(name: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM standards WHERE name = ?", (name,))


# ----------------------------------------------------------------------
# Viloyat: tovar va filial lug'ati
# ----------------------------------------------------------------------
def vil_items_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT alias, product, per, price, note, hint, grp FROM vil_items ORDER BY lower(alias)")]


def vil_item_set(alias: str, product: str, per: float, price: float | None, note: str | None, grp: str = "vil") -> None:
    with _conn() as conn:
        conn.execute("INSERT INTO vil_items (alias, product, per, price, note, grp) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT(alias) DO UPDATE SET product=excluded.product, per=excluded.per, price=excluded.price, note=excluded.note, grp=excluded.grp",
                     (alias, product, per, price, note, grp))


def vil_item_set_group(alias: str, grp: str) -> None:
    with _conn() as conn:
        conn.execute("UPDATE vil_items SET grp = ? WHERE alias = ?", (grp, alias))


def vil_item_delete(alias: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM vil_items WHERE alias = ?", (alias,))


def vil_branches_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT alias, agent FROM vil_branches ORDER BY lower(alias)")]


def vil_branch_set(alias: str, agent: str) -> None:
    with _conn() as conn:
        conn.execute("INSERT INTO vil_branches (alias, agent) VALUES (?, ?) ON CONFLICT(alias) DO UPDATE SET agent=excluded.agent",
                     (alias, agent))


def vil_branch_delete(alias: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM vil_branches WHERE alias = ?", (alias,))


def comment_aliases_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT alias, phrase, product, per FROM comment_aliases ORDER BY lower(phrase)")]


def comment_alias_set(alias: str, phrase: str, product: str, per: float = 1) -> None:
    with _conn() as conn:
        conn.execute("INSERT INTO comment_aliases (alias, phrase, product, per, created_at) VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT(alias) DO UPDATE SET phrase=excluded.phrase, product=excluded.product, per=excluded.per",
                     (alias, phrase, product, per, int(time.time())))


def comment_alias_delete(alias: str) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM comment_aliases WHERE alias = ?", (alias,)).rowcount > 0


def box_size_set(product_id: str, name: str, qty: float) -> None:
    """1 quti = qty dona (asosiy birlik). Izohdagi «3 quti fanta» ni otgruzkaga qo'shish uchun."""
    with _conn() as conn:
        conn.execute("INSERT INTO box_sizes (product_id, name, qty) VALUES (?, ?, ?) "
                     "ON CONFLICT(product_id) DO UPDATE SET name=excluded.name, qty=excluded.qty", (product_id, name, qty))


def box_size_get(product_id: str | None) -> float | None:
    if not product_id:
        return None
    with _conn() as conn:
        r = conn.execute("SELECT qty FROM box_sizes WHERE product_id = ?", (product_id,)).fetchone()
    return float(r[0]) if r else None


def box_sizes_all() -> list[dict]:
    with _conn() as conn:
        return [{"product_id": r[0], "name": r[1], "qty": r[2]} for r in conn.execute("SELECT product_id, name, qty FROM box_sizes ORDER BY name")]


def vil_meta_get(k: str) -> str | None:
    with _conn() as conn:
        r = conn.execute("SELECT v FROM vil_meta WHERE k = ?", (k,)).fetchone()
        return r[0] if r else None


def vil_meta_set(k: str, v: str) -> None:
    with _conn() as conn:
        conn.execute("INSERT INTO vil_meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def vil_meta_prefixed(prefix: str) -> dict[str, str]:
    """k shu prefiks bilan boshlanadigan yozuvlar {k: v} (masalan Makro'dan kelgan artikullar: «makro_known:»)."""
    with _conn() as conn:
        rows = conn.execute("SELECT k, v FROM vil_meta WHERE k LIKE ? ORDER BY k", (prefix.replace("%", "") + "%",)).fetchall()
        return {r[0]: r[1] for r in rows}


def vil_item_add_missing(alias: str, product: str, per: float, hint: str | None, grp: str = "") -> bool:
    """Lug'atda yo'q bo'lsa qo'shadi (mavjudni o'zgartirmaydi)."""
    with _conn() as conn:
        cur = conn.execute("INSERT OR IGNORE INTO vil_items (alias, product, per, hint, grp) VALUES (?, ?, ?, ?, ?)", (alias, product, per, hint, grp))
        return cur.rowcount > 0


def vil_branch_add_missing(alias: str) -> bool:
    with _conn() as conn:
        return conn.execute("INSERT OR IGNORE INTO vil_branches (alias, agent) VALUES (?, '')", (alias,)).rowcount > 0


# ----------------------------------------------------------------------
# Sanash (counting.py)
# ----------------------------------------------------------------------
def count_doc_get(day: str, store_id: str, kind: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT doc_id, doc_name FROM count_docs WHERE day=? AND store_id=? AND kind=?",
                           (day, store_id, kind)).fetchone()
    return dict(row) if row else None


def count_doc_set(day: str, store_id: str, kind: str, doc_id: str, doc_name: str) -> None:
    with _conn() as conn:
        conn.execute("INSERT OR REPLACE INTO count_docs (day, store_id, kind, doc_id, doc_name) VALUES (?,?,?,?,?)",
                     (day, store_id, kind, doc_id, doc_name))


def count_log_add(user_id: int, store_id: str, store_name: str, product_id: str, name: str,
                  system: float, counted: float, diff: float, kind: str, doc_name: str) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO count_log (ts, user_id, store_id, store_name, product_id, name, system, counted, diff, kind, doc_name)"
            " VALUES (strftime('%s','now'),?,?,?,?,?,?,?,?,?,?)",
            (user_id, store_id, store_name, product_id, name, system, counted, diff, kind, doc_name))


def count_log_list(limit: int = 50) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM count_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# ----------------------------------------------------------------------
# Zanjir (Excel) zakazlari
# ----------------------------------------------------------------------
def chain_store_get(store_key: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM chain_store WHERE store_key = ?", (store_key,)).fetchone()
        return dict(row) if row else None


def chain_store_set(store_key: str, agent_id: str, agent_name: str) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO chain_store (store_key, agent_id, agent_name, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(store_key) DO UPDATE SET agent_id = excluded.agent_id, "
            "agent_name = excluded.agent_name, updated_at = excluded.updated_at",
            (store_key, agent_id, agent_name, int(time.time())),
        )


def chain_store_prefixed(prefix: str) -> list[dict]:
    """store_key shu prefiks bilan boshlanadigan yozuvlar (masalan Feed Up filiallari: «feedup:»)."""
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM chain_store WHERE store_key LIKE ? ORDER BY store_key",
                            (prefix.replace("%", "") + "%",)).fetchall()
        return [dict(r) for r in rows]


def chain_store_delete(store_key: str) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM chain_store WHERE store_key = ?", (store_key,)).rowcount > 0


_CHAIN_FIELDS = ("store_key", "store_name", "status", "ms_order_id", "ms_order_name", "demand_name", "total", "payload", "note")


def chain_order_get(order_no: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM chain_orders WHERE order_no = ?", (order_no,)).fetchone()
        return dict(row) if row else None


def chain_order_save(order_no: str, **fields) -> None:
    """Zakazni yaratadi yoki berilgan maydonlarni yangilaydi (qolganlari o'zgarmaydi)."""
    bad = set(fields) - set(_CHAIN_FIELDS)
    if bad:
        raise ValueError(f"Noma'lum maydon: {sorted(bad)}")
    now = int(time.time())
    with _conn() as conn:
        conn.execute("INSERT OR IGNORE INTO chain_orders (order_no, created_at, updated_at) VALUES (?, ?, ?)",
                     (order_no, now, now))
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE chain_orders SET {sets}, updated_at = ? WHERE order_no = ?",
                         (*fields.values(), now, order_no))


def chain_orders_list(statuses: tuple[str, ...] | None = None, limit: int = 20) -> list[dict]:
    with _conn() as conn:
        if statuses:
            q = ",".join("?" for _ in statuses)
            rows = conn.execute(f"SELECT * FROM chain_orders WHERE status IN ({q}) "
                                "ORDER BY updated_at DESC LIMIT ?", (*statuses, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM chain_orders ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def chain_product_get(code: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM chain_products WHERE code = ?", (code,)).fetchone()
        return dict(row) if row else None


def chain_product_set(code: str, product_id: str, product_name: str) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO chain_products (code, product_id, product_name, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(code) DO UPDATE SET product_id = excluded.product_id, product_name = excluded.product_name, "
            "updated_at = excluded.updated_at", (code, product_id, product_name, int(time.time())))


def chain_product_delete(code: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM chain_products WHERE code = ?", (code,))


def chain_product_prefixed(prefix: str) -> list[dict]:
    """code shu prefiks bilan boshlanadigan mosliklar (masalan Makro artikullari: «makro:»)."""
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM chain_products WHERE code LIKE ? ORDER BY product_name, code",
                            (prefix.replace("%", "") + "%",)).fetchall()
        return [dict(r) for r in rows]


# ----------------------------------------------------------------------
# Telegram guruhidagi buyurtmalar
# ----------------------------------------------------------------------
def order_group_add(chat_id: int, title: str, added_by: int) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO order_groups (chat_id, title, added_by, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title",
            (chat_id, title, added_by, int(time.time())),
        )


def order_group_remove(chat_id: int) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM order_groups WHERE chat_id = ?", (chat_id,)).rowcount > 0


def order_groups_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM order_groups ORDER BY created_at")]


def group_sender_get(user_id: int) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM group_senders WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None


def group_sender_set(user_id: int, agent_id: str, agent_name: str) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO group_senders (user_id, agent_id, agent_name, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET agent_id = excluded.agent_id, "
            "agent_name = excluded.agent_name, updated_at = excluded.updated_at",
            (user_id, agent_id, agent_name, int(time.time())),
        )


# ----------------------------------------------------------------------
# Excel buyurtmalar (do'kon zanjiri): bitta buyurtma — bitta zakaz + otgruzka (qayta yuborilsa takrorlanmaydi)
# ----------------------------------------------------------------------
def excel_get(number: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM excel_orders WHERE number = ?", (number,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["payload"] = json.loads(d["payload"] or "{}")
    return d


def excel_save(number: str, **fields) -> None:
    """Yozuvni yaratadi yoki berilgan maydonlarni yangilaydi (payload — dict)."""
    if "payload" in fields:
        fields["payload"] = json.dumps(fields["payload"], ensure_ascii=False)
    now = int(time.time())
    with _conn() as conn:
        conn.execute("INSERT OR IGNORE INTO excel_orders (number, created_at, updated_at) VALUES (?, ?, ?)", (number, now, now))
        cols = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE excel_orders SET {cols + ', ' if cols else ''}updated_at = ? WHERE number = ?",  # noqa: S608 — ustun nomlari kodda
                     (*fields.values(), now, number))


def excel_open(limit: int = 200) -> list[dict]:
    """Tugallanmagan (kutayotgan yoki zakazi bor, otgruzkasi yo'q) buyurtmalar."""
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM excel_orders WHERE status != 'done' ORDER BY created_at, number LIMIT ?", (limit,)).fetchall()
    return [{**dict(r), "payload": json.loads(r["payload"] or "{}")} for r in rows]


# ----------------------------------------------------------------------
# SalesDoc kunlik otgruzkasi: qaysi buyurtmalar allaqachon yozilgan
# ----------------------------------------------------------------------
def salesdoc_done_ids(ids: list[str]) -> set[str]:
    """Berilganlardan bazada bor (pending yoki done) buyurtmalar."""
    out: set[str] = set()
    with _conn() as conn:
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            q = ",".join("?" * len(part))
            out |= {r[0] for r in conn.execute(f"SELECT sd_id FROM salesdoc_done WHERE sd_id IN ({q})", part)}
    return out


def salesdoc_claim(ids: list[str], day: str) -> list[str]:
    """Buyurtmalarni «pending» qilib band qiladi; faqat hali hech kim band qilmaganlarini qaytaradi."""
    now, got = int(time.time()), []
    with _conn() as conn:
        for sid in ids:
            cur = conn.execute("INSERT OR IGNORE INTO salesdoc_done (sd_id, day, status, created_at) VALUES (?, ?, 'pending', ?)",
                               (sid, day, now))
            if cur.rowcount:
                got.append(sid)
    return got


def salesdoc_finish(ids: list[str], doc_name: str) -> None:
    with _conn() as conn:
        conn.executemany("UPDATE salesdoc_done SET status = 'done', doc_name = ? WHERE sd_id = ?", [(doc_name, i) for i in ids])


def salesdoc_release(ids: list[str]) -> None:
    with _conn() as conn:
        conn.executemany("DELETE FROM salesdoc_done WHERE sd_id = ? AND status = 'pending'", [(i,) for i in ids])


# ----------------------------------------------------------------------
# Kuzatiladigan tochkalar (tochka_watch.py, /tochkalar)
# ----------------------------------------------------------------------
def tochka_watch_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM tochka_watch ORDER BY added_at, agent_name")]


def tochka_watch_add(items: list[dict]) -> int:
    """items: [{agent_id, agent_name, label}] -> nechta yangi qo'shildi (borlari nomi yangilanadi)."""
    new = 0
    now = int(time.time())
    with _conn() as conn:
        for i, it in enumerate(items):
            have = conn.execute("SELECT 1 FROM tochka_watch WHERE agent_id = ?", (it["agent_id"],)).fetchone()
            conn.execute(
                "INSERT INTO tochka_watch (agent_id, agent_name, label, added_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(agent_id) DO UPDATE SET agent_name = excluded.agent_name, label = excluded.label",
                (it["agent_id"], it["agent_name"], it.get("label") or "", now + i),
            )
            new += 0 if have else 1
    return new


def tochka_watch_replace(items: list[dict]) -> int:
    with _conn() as conn:
        conn.execute("DELETE FROM tochka_watch")
    return tochka_watch_add(items)


def tochka_watch_remove(agent_ids: list[str]) -> int:
    with _conn() as conn:
        return sum(conn.execute("DELETE FROM tochka_watch WHERE agent_id = ?", (a,)).rowcount for a in agent_ids)


# ----------------------------------------------------------------------
# Snabjeniya: nakladnoy -> Оприходование (kirim.py)
# ----------------------------------------------------------------------
def kirim_group_add(chat_id: int, title: str, added_by: int) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO kirim_groups (chat_id, title, added_by, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title",
            (chat_id, title, added_by, int(time.time())),
        )


def kirim_group_remove(chat_id: int) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM kirim_groups WHERE chat_id = ?", (chat_id,)).rowcount > 0


def kirim_groups_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM kirim_groups ORDER BY created_at")]


def kirim_alias_get(akey: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM kirim_aliases WHERE akey = ?", (akey,)).fetchone()
        return dict(row) if row else None


def kirim_alias_set(akey: str, alias: str, product_id: str, product_name: str, per: float = 1) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO kirim_aliases (akey, alias, product_id, product_name, per, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(akey) DO UPDATE SET alias = excluded.alias, product_id = excluded.product_id, "
            "product_name = excluded.product_name, per = excluded.per, updated_at = excluded.updated_at",
            (akey, alias, product_id, product_name, float(per or 1), int(time.time())),
        )


def kirim_alias_delete(akey: str) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM kirim_aliases WHERE akey = ?", (akey,)).rowcount > 0


def kirim_aliases_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM kirim_aliases ORDER BY alias")]


def kirim_note_add(text: str, created_by: int | None) -> int:
    with _conn() as conn:
        cur = conn.execute("INSERT INTO kirim_notes (text, created_by, created_at) VALUES (?, ?, ?)",
                           (text.strip(), created_by, int(time.time())))
        return int(cur.lastrowid)


def kirim_note_delete(note_id: int) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM kirim_notes WHERE id = ?", (note_id,)).rowcount > 0


def kirim_notes_all() -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM kirim_notes ORDER BY id")]


def kirim_log_save(sid: str, **fields) -> None:
    """Nazorat jurnaliga yozadi (yangi bo'lsa qo'shadi, bor bo'lsa berilgan maydonlarni yangilaydi)."""
    cols = ("chat_id", "message_id", "link", "sender", "supplier", "number", "inv_date", "total",
            "status", "enter_name", "comment", "user_name")
    fields = {k: v for k, v in fields.items() if k in cols}
    now = int(time.time())
    with _conn() as conn:
        conn.execute("INSERT OR IGNORE INTO kirim_log (sid, created_at, updated_at) VALUES (?, ?, ?)", (sid, now, now))
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE kirim_log SET {sets}, updated_at = ? WHERE sid = ?", (*fields.values(), now, sid))


def kirim_log_get(sid: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM kirim_log WHERE sid = ?", (sid,)).fetchone()
        return dict(row) if row else None


def kirim_log_list(limit: int = 15) -> list[dict]:
    with _conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM kirim_log ORDER BY created_at DESC LIMIT ?", (limit,))]
