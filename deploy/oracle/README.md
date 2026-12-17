# Moysklad bot — Oracle Cloud bepul serverida

Bot Oracle Cloud'ning doimiy bepul (Always Free) serverida kun-u tun ishlaydi. Mini App va MoySklad
avto-otgruzka webhook'i uchun https manzilni Cloudflare tezkor tuneli beradi (hisob, domen, ochiq port kerak emas).

## 1. Oracle hisobini ochish (o'zingiz)
1. https://signup.oraclecloud.com — davlat, ism, email, parol.
2. Emailga kelgan havola bilan tasdiqlang (30 daqiqa amal qiladi).
3. **Home Region**: keyin o'zgartirib bo'lmaydi, bepul server faqat shu regionda bo'ladi.
   Tavsiya: *Germany Central (Frankfurt)* yoki *Netherlands Northwest (Amsterdam)*.
4. Manzil va telefon, keyin Visa yoki Mastercard karta: kichik summa vaqtincha ushlanib, qaytariladi.
   Hisob Free Tier'da qolsa, pul yechilmaydi.
5. Shartlarga rozilik va "Start my free trial" — bular sizning qadamingiz.

## 2. Render API kaliti
Render → Account Settings → API Keys → Create API Key. Kalitni nusxalang.
Bot Oracle'da ishga tushgach, shu kalitni Render'da o'chirib qo'ying.

## 3. Server yaratish
Oracle Console → Compute → Instances → Create instance:
- **Image**: Change image → Ubuntu → Canonical Ubuntu 24.04.
- **Shape**: Change shape → *Specialty and previous generation* → `VM.Standard.E2.1.Micro`
  (yoki Ampere → `VM.Standard.A1.Flex`, 1 OCPU / 6 GB). "Always Free-eligible" yozuvi bo'lsin.
- **Advanced options → Management → Initialization script**: `cloud-init.sh` matnini joylang
  va `BU_YERGA_RENDER_API_KALITI` o'rniga 2-qadamdagi kalitni qo'ying.
- **Networking**: standart (yangi VCN, public subnet, public IPv4 yoqilgan).
- **SSH keys**: "Generate a key pair for me" → "Save private key" (keyinchalik kirish uchun).
- Create.

5–10 daqiqadan so'ng adminlarga botdan "✅ Bot Oracle serverida ishga tushdi" xabari keladi.

## 4. Ishga tushgach
- Baza yangi serverda bo'sh: bot so'nggi zaxira faylini so'raydi. Eng oxirgi `bot_....db.gz` faylga javob qilib `/tiklash` yozing.
- MoySklad webhook'lari yangi manzilga o'zi ko'chadi (avval yoqilgan bo'lsa). Tekshirish: `/webhook`.
- Render'dagi Moysklad_Bot to'xtab turishi shart: bot ikki joyda ishlasa, Telegram xato beradi.

## Foydali buyruqlar (serverda)
- Holat: `sudo systemctl status moysklad-bot`
- Log: `sudo journalctl -u moysklad-bot -f`
- Kodni yangilash: `sudo moysklad-yangila`
- Sozlamalar: `sudo nano /opt/moysklad-bot/.env`, keyin `sudo systemctl restart moysklad-bot`
- O'rnatish logi: `sudo cat /var/log/moysklad-setup.log`

## Eslatma
- Tunnel qayta ulansa, https manzil o'zgaradi: bot o'zi qayta ishga tushadi, menyu tugmasi va webhook'lar yangilanadi.
  Eski xabarlardagi "Ilovada ochish" tugmalari eski manzilga olib boradi.
- Oracle 7 kun davomida deyarli ishlatilmagan bepul serverni qaytarib olishi mumkin (protsessor va tarmoq 20% dan kam).
