# Moysklad bot — Windows kompyuterda

1. Start menyusidan **PowerShell** ni oching (administrator shart emas).
2. Shu qatorni joylab, Enter bosing:
   ```
   irm https://raw.githubusercontent.com/nishonovabdurahim1-spec/Moysklad_Bot/main/deploy/windows/ornat.ps1 | iex
   ```
3. So'ralganda Render API kalitini joylang (Render → Account Settings → API Keys → Create API Key).
   Skript bot sozlamalarini Render'dan o'zi ko'chiradi.
4. Ikki savolga javob bering: kompyuter yonganda bot o'zi yonsinmi, rozetkada uxlamasinmi.
5. "Moysklad bot - bu oynani yopmang" oynasi ochiladi. Uni kichraytirish mumkin, yopsangiz bot to'xtaydi.
6. Baza yangi: botdagi eng oxirgi `bot_....db.gz` zaxira fayliga javob qilib `/tiklash` yozing.

- Keyin botni ish stolidagi **Moysklad bot** yorlig'i bilan yoqasiz.
- Kodni yangilash: 2-qadamdagi qatorni qayta ishga tushiring (sozlamalar va baza saqlanadi).
- Hammasi `%USERPROFILE%\MoyskladBot` papkasida: `.env` (sozlamalar), `data\bot.db` (baza).
- Kompyuter o'chsa yoki internet uzilsa, bot ham to'xtaydi; qayta yonganda o'zi davom etadi.
