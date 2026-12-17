"""tg_text.py — uzun ro'yxatni Telegram xabarlariga bo'lish (hech narsa kesilmaydi, «va yana N ta» yo'q).

Telegram bitta xabarda 4096 belgigacha qabul qiladi. Ro'yxat qatorlari bo'yicha bir necha xabarga bo'linadi:
har qator to'liq bitta xabarda turadi, qatorlar soni qancha bo'lsa — hammasi chiqadi.
"""
from __future__ import annotations

LIMIT = 3800          # HTML teglari va ehtiyot uchun 4096 dan kamroq


def chunks(lines: list[str], limit: int = LIMIT) -> list[str]:
    """Qatorlarni xabarlarga bo'ladi. Juda uzun bitta qator (amalda bo'lmaydi) bo'laklarga ajratiladi."""
    out: list[str] = []
    cur = ""
    for ln in lines:
        while len(ln) > limit:                       # bitta qator chegaradan uzun bo'lsa ham yo'qolmasin
            if cur:
                out.append(cur)
                cur = ""
            out.append(ln[:limit])
            ln = ln[limit:]
        if cur and len(cur) + 1 + len(ln) > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{ln}" if cur else ln
    if cur.strip():
        out.append(cur)
    return out


def split(text: str, limit: int = LIMIT) -> list[str]:
    return chunks(text.split("\n"), limit)


async def send_long(bot, chat_id: int, text: str, reply_markup=None) -> None:
    """Matnni bir necha xabar qilib yuboradi; tugma (bo'lsa) oxirgi xabarga qo'yiladi."""
    parts = split(text)
    for i, part in enumerate(parts):
        await bot.send_message(chat_id, part, reply_markup=reply_markup if i == len(parts) - 1 else None)
