"""
telegram_login.py — shaxsiy Telegram profilingizni bot uchun ulash (BIR MARTA, O'Z KOMPYUTERINGIZDA).

Ishga tushirish:
    pip install telethon
    python telegram_login.py

So'raydi: api_id va api_hash (my.telegram.org → API development tools), telefon raqamingiz,
Telegram yuborgan kod (va ikki bosqichli parol bo'lsa — uni ham). Hammasini FAQAT shu oynaga yozing,
hech qachon chatga, botga yoki boshqa odamga yubormang.

Oxirida uzun satr (TG_SESSION) chiqadi. U profilingizga TO'LIQ kirish kaliti:
  - uni faqat Render → Environment → TG_SESSION ga qo'ying;
  - GitHub'ga, kodga, chatga yozmang, hech kimga bermang;
  - kerak bo'lmay qolsa yoki shubha tug'ilsa: Telegram → Sozlamalar → Qurilmalar →
    «MoySklad buyurtma o'quvchi» seansini tugating — satr darhol ishlamay qoladi.
Bu skript diskka hech narsa saqlamaydi.
"""
import asyncio
import getpass


async def main() -> None:
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        print("Avval o'rnating:  pip install telethon")
        return

    print(__doc__)
    api_id = input("api_id: ").strip()
    if not api_id.isdigit():
        print("api_id faqat raqamlardan iborat bo'lishi kerak.")
        return
    api_hash = getpass.getpass("api_hash (ko'rinmaydi): ").strip()

    client = TelegramClient(StringSession(), int(api_id), api_hash, device_model="MoySklad buyurtma o'quvchi")
    await client.start(
        phone=lambda: input("Telefon raqamingiz (+998...): ").strip(),
        code_callback=lambda: input("Telegram yuborgan kod: ").strip(),
        password=lambda: getpass.getpass("Ikki bosqichli parol (bo'lsa; ko'rinmaydi): "),
    )
    me = await client.get_me()
    session = client.session.save()
    await client.disconnect()

    print("\n✅ Ulandi:", " ".join(x for x in (me.first_name, me.last_name) if x) or me.id)
    print("\nQuyidagi satrni Render → Environment → TG_SESSION ga qo'ying (boshqa hech qayerga emas).")
    print("Bu ikkinchi profil bo'lsa — TG_SESSION_2 ga, uchinchisi bo'lsa — TG_SESSION_3 ga:\n")
    print(session)
    print("\nShuningdek TG_API_ID =", api_id, "va TG_API_HASH = (yuqorida kiritganingiz) ni ham qo'shing.")
    print("Bu oynani yoping va satrni hech kimga yubormang.")


if __name__ == "__main__":
    asyncio.run(main())
