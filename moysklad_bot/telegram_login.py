"""
telegram_login.py — shaxsiy Telegram profilingizni bot uchun ulash (O'Z KOMPYUTERINGIZDA, CMD oynasida).

Ishga tushirish:
    pip install telethon
    python telegram_login.py 2        (2-profil uchun; 1-profil uchun: python telegram_login.py 1)

TG_API_ID va TG_API_HASH: shu papkadagi .env faylidan olinadi, bo'lmasa so'raladi
(my.telegram.org → API development tools).
So'raydi: telefon raqamingiz, Telegram yuborgan kod (va ikki bosqichli parol bo'lsa — uni ham).
Kod va parolni FAQAT shu oynaga yozing, hech qachon chatga, botga yoki boshqa odamga yubormang.

Natija ekranga chiqmaydi: shu papkadagi tg_session_<raqam>.txt fayliga yoziladi. Bu fayl profilingizga
TO'LIQ kirish kaliti: uni faqat telefondagi bot .env iga (TG_SESSION yoki TG_SESSION_2) qo'yib, keyin o'chiring.
GitHub'ga, chatga yozmang, hech kimga bermang. Shubha tug'ilsa: Telegram → Sozlamalar → Qurilmalar →
«MoySklad buyurtma o'quvchi» seansini tugating — kalit darhol ishlamay qoladi.
"""
import asyncio
import getpass
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _dotenv(path: Path) -> dict:
    out = {}
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


async def main() -> None:
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        print("Avval o'rnating:  pip install telethon")
        return

    n = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in ("1", "2", "3") else "1"
    env_name = "TG_SESSION" if n == "1" else f"TG_SESSION_{n}"
    print(__doc__)
    print(f"Bu {n}-profil uchun ({env_name}).\n")
    env = {**_dotenv(HERE / ".env"), **{k: v for k, v in os.environ.items() if k.startswith("TG_API")}}
    api_id = (env.get("TG_API_ID") or "").strip() or input("api_id: ").strip()
    if not api_id.isdigit():
        print("api_id faqat raqamlardan iborat bo'lishi kerak.")
        return
    api_hash = (env.get("TG_API_HASH") or "").strip() or getpass.getpass("api_hash (ko'rinmaydi): ").strip()

    client = TelegramClient(StringSession(), int(api_id), api_hash, device_model="MoySklad buyurtma o'quvchi")
    await client.start(
        phone=lambda: input("Telefon raqamingiz (+998...): ").strip(),
        code_callback=lambda: input("Telegram yuborgan kod: ").strip(),
        password=lambda: getpass.getpass("Ikki bosqichli parol (bo'lsa; ko'rinmaydi): "),
    )
    me = await client.get_me()
    session = client.session.save()
    await client.disconnect()

    out = HERE / f"tg_session_{n}.txt"
    out.write_text(session, encoding="utf-8")
    print("\n✅ Ulandi:", " ".join(x for x in (me.first_name, me.last_name) if x) or me.id)
    print(f"Seans kaliti shu faylga yozildi: {out}")
    print(f"Uni telefondagi bot .env idagi {env_name} ga qo'ying, so'ng faylni o'chiring. Hech kimga yubormang.")


if __name__ == "__main__":
    asyncio.run(main())
