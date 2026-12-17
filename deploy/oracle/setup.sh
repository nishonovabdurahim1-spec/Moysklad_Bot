#!/bin/bash
# Moysklad bot — Oracle Cloud (Ubuntu) serveriga o'rnatuvchi.
#
# Nima qiladi:
#   1) Python, git va Cloudflare tunnelini o'rnatadi (kerak bo'lsa 2 GB swap ham qo'shadi);
#   2) bot kodini GitHub'dan oladi (/opt/moysklad-bot/src) va kutubxonalarni o'rnatadi;
#   3) .env: RENDER_API_KEY berilgan bo'lsa, sozlamalarni Render'dan o'zi ko'chiradi (qiymatlar ekranga chiqmaydi);
#   4) bot va tunnelni systemd xizmati qiladi: server qayta yonsa ham, bot yiqilsa ham o'zi qayta ishga tushadi;
#   5) adminlarga Telegram orqali "ishga tushdi" xabarini yuboradi.
#
# Ishlatish (server terminalida):   sudo RENDER_API_KEY='...' bash setup.sh
# Yoki Oracle "Initialization script" orqali (deploy/oracle/cloud-init.sh).
# Qayta ishga tushirish xavfsiz: mavjud .env va baza saqlanadi.

set -uo pipefail

APP=/opt/moysklad-bot
REPO_URL=${REPO_URL:-https://github.com/nishonovabdurahim1-spec/Moysklad_Bot.git}
BRANCH=${BRANCH:-main}
RENDER_SERVICE_ID=${RENDER_SERVICE_ID:-srv-dbnudbm417fc73epgmpg}
RENDER_API_KEY=${RENDER_API_KEY:-}
PORT=8080
LOG=/var/log/moysklad-setup.log

exec > >(tee -a "$LOG") 2>&1
say() { echo "[$(date '+%F %T')] $*"; }
die() { say "XATO: $*"; exit 1; }

[ "$(id -u)" = 0 ] || die "root sifatida ishga tushiring: sudo bash setup.sh"
case "$RENDER_API_KEY" in *BU_YERGA*|*KALIT*) RENDER_API_KEY="";; esac

say "1/7 Paketlar o'rnatilmoqda..."
export DEBIAN_FRONTEND=noninteractive
for i in 1 2 3 4 5 6; do
  apt-get -o DPkg::Lock::Timeout=300 update -q && break
  say "apt band, qayta urinish ($i)..."; sleep 20
done
apt-get -o DPkg::Lock::Timeout=300 install -y -q python3 python3-venv python3-pip git curl ca-certificates >/dev/null \
  || die "paketlar o'rnatilmadi"

say "2/7 Xotira (swap) tekshirilmoqda..."
MEM_MB=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)
if [ "$MEM_MB" -lt 2000 ] && ! swapon --show | grep -q .; then
  if fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile; then
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    say "2 GB swap qo'shildi (RAM ${MEM_MB} MB)."
  fi
fi

say "3/7 Bot kodi olinmoqda ($BRANCH)..."
id moysklad >/dev/null 2>&1 || useradd --system --home-dir "$APP" --shell /usr/sbin/nologin moysklad
mkdir -p "$APP/data"
if [ -d "$APP/src/.git" ]; then
  git -C "$APP/src" fetch -q origin "$BRANCH" && git -C "$APP/src" checkout -q -B "$BRANCH" "origin/$BRANCH" \
    || die "kod yangilanmadi"
else
  git clone -q --branch "$BRANCH" "$REPO_URL" "$APP/src" || die "kod yuklab olinmadi"
fi
BOT_DIR="$APP/src/moysklad_bot"
[ -f "$BOT_DIR/bot.py" ] || die "$BOT_DIR/bot.py topilmadi"

say "4/7 Python kutubxonalari o'rnatilmoqda (bir necha daqiqa)..."
[ -x "$APP/venv/bin/python" ] || python3 -m venv "$APP/venv" || die "venv yaratilmadi"
"$APP/venv/bin/pip" install -q --upgrade pip >/dev/null
"$APP/venv/bin/pip" install -q -r "$BOT_DIR/requirements.txt" || die "kutubxonalar o'rnatilmadi"

say "5/7 Sozlamalar (.env)..."
ENV_FILE="$APP/.env"
if [ -s "$ENV_FILE" ]; then
  say ".env allaqachon bor — tegilmadi."
elif [ -n "$RENDER_API_KEY" ]; then
  RENDER_API_KEY="$RENDER_API_KEY" RENDER_SERVICE_ID="$RENDER_SERVICE_ID" ENV_FILE="$ENV_FILE" \
    "$APP/venv/bin/python" -I - <<'PY' || die "Render'dan sozlamalar olinmadi (API kalitini tekshiring)"
import json, os, urllib.parse, urllib.request

key, sid, out = os.environ["RENDER_API_KEY"], os.environ["RENDER_SERVICE_ID"], os.environ["ENV_FILE"]
skip = {"PYTHON_VERSION", "PORT", "WEBAPP_URL", "DB_PATH"}
pairs, cursor = [], None
while True:
    q = {"limit": "100"}
    if cursor:
        q["cursor"] = cursor
    req = urllib.request.Request(
        f"https://api.render.com/v1/services/{sid}/env-vars?" + urllib.parse.urlencode(q),
        headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    if not data:
        break
    for it in data:
        ev = it.get("envVar", it)
        k = ev.get("key")
        if k and k not in skip and not k.startswith("RENDER") and (ev.get("value") or ""):
            pairs.append((k, ev.get("value") or ""))
    cursor = data[-1].get("cursor")
    if len(data) < 100 or not cursor:
        break


def q(v):
    return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"


old = os.umask(0o077)
with open(out, "w") as f:
    f.write("# Render'dan ko'chirilgan sozlamalar\n")
    for k, v in pairs:
        f.write(f"{k}={q(v)}\n")
os.umask(old)
print(f"{len(pairs)} ta sozlama yozildi: " + ", ".join(k for k, _ in pairs))
PY
else
  cat > "$ENV_FILE" <<'TPL'
# Qiymatlarni Render -> Moysklad_Bot -> Environment sahifasidan ko'chiring.
# Har birini qo'shtirnoq ichida yozing: KALIT='qiymat'
TELEGRAM_BOT_TOKEN=''
ADMIN_IDS=''
WORKER_IDS=''
MOYSKLAD_TOKEN=''
DEFAULT_ORGANIZATION_ID=''
DEFAULT_STORE_ID=''
WEBHOOK_SECRET=''
AI_PROVIDER=''
AI_FALLBACK=''
ANTHROPIC_API_KEY=''
GEMINI_API_KEY=''
OPENAI_API_KEY=''
OPENAI_BASE_URL=''
OPENAI_MODEL=''
TG_API_ID=''
TG_API_HASH=''
TG_SESSION=''
TG_SESSION_2=''
SALESDOC_URL=''
SALESDOC_LOGIN=''
SALESDOC_PASSWORD=''
INVOICE_TEMPLATE=''
INVOICE_TEMPLATE_ORDER=''
AUTO_SHIP_DELAY_MIN=''
BALANCE_LIVE=''
DEBT_LIVE=''
KIRIM_IDS=''
CHIQIM_IDS=''
TPL
  say "RENDER_API_KEY berilmadi: $ENV_FILE shablon yaratildi. To'ldiring: sudo nano $ENV_FILE"
fi
chown moysklad:moysklad "$ENV_FILE" && chmod 600 "$ENV_FILE"
chown -R moysklad:moysklad "$APP"

say "6/7 Cloudflare tunneli o'rnatilmoqda..."
if ! command -v cloudflared >/dev/null; then
  ARCH=$(dpkg --print-architecture)
  curl -fsSL -o /tmp/cloudflared.deb \
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${ARCH}.deb" \
    && dpkg -i /tmp/cloudflared.deb >/dev/null || die "cloudflared o'rnatilmadi"
fi

cat > /usr/local/bin/moysklad-tunnel <<TUN
#!/bin/bash
# Cloudflare tezkor tuneli: botning 8080-portiga https manzil beradi (hisob va ochiq port kerak emas).
# Manzil o'zgarsa, tunnel.env yangilanadi va bot qayta ishga tushadi (webhook'lar o'zi ko'chadi).
LOGF=/run/moysklad-tunnel.log
: > "\$LOGF"
cloudflared tunnel --no-autoupdate --url http://127.0.0.1:${PORT} >>"\$LOGF" 2>&1 &
PID=\$!
URL=""
for i in \$(seq 1 90); do
  URL=\$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "\$LOGF" | grep -v '^https://api\.' | head -1)
  [ -n "\$URL" ] && break
  kill -0 \$PID 2>/dev/null || break
  sleep 2
done
if [ -n "\$URL" ]; then
  NEW="WEBAPP_URL=\$URL"
  if [ "\$(cat ${APP}/tunnel.env 2>/dev/null)" != "\$NEW" ]; then
    echo "\$NEW" > ${APP}/tunnel.env
    systemctl restart --no-block moysklad-bot.service
  fi
fi
wait \$PID
TUN
chmod 755 /usr/local/bin/moysklad-tunnel

cat > /etc/systemd/system/moysklad-bot.service <<SVC
[Unit]
Description=Moysklad Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
User=moysklad
WorkingDirectory=${BOT_DIR}
EnvironmentFile=-${APP}/tunnel.env
Environment=DB_PATH=${APP}/data/bot.db PORT=${PORT} PYTHONUNBUFFERED=1 TZ=Asia/Tashkent
ExecStart=${APP}/venv/bin/python bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
SVC

cat > /etc/systemd/system/moysklad-tunnel.service <<SVC
[Unit]
Description=Moysklad bot Cloudflare tunnel
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/local/bin/moysklad-tunnel
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
SVC

cat > /usr/local/bin/moysklad-yangila <<UPD
#!/bin/bash
# Bot kodini GitHub'dan yangilab, qayta ishga tushiradi:  sudo moysklad-yangila
set -e
git -C ${APP}/src fetch -q origin ${BRANCH}
git -C ${APP}/src checkout -q -B ${BRANCH} origin/${BRANCH}
${APP}/venv/bin/pip install -q -r ${BOT_DIR}/requirements.txt
chown -R moysklad:moysklad ${APP}
systemctl restart moysklad-bot.service
echo "Yangilandi: \$(git -C ${APP}/src log -1 --format='%h %s')"
UPD
chmod 755 /usr/local/bin/moysklad-yangila

say "7/7 Xizmatlar ishga tushirilmoqda..."
systemctl daemon-reload
systemctl enable -q moysklad-tunnel.service moysklad-bot.service
systemctl restart moysklad-tunnel.service

if ! grep -q '^TELEGRAM_BOT_TOKEN=.' "$ENV_FILE"; then
  systemctl stop moysklad-bot.service
  say "Bot hali yoqilmadi: $ENV_FILE ichida TELEGRAM_BOT_TOKEN yo'q."
  say "To'ldirgach:  sudo systemctl restart moysklad-bot"
  exit 0
fi
systemctl restart moysklad-bot.service

# Tunnel manzilini va bot holatini kutamiz
for i in $(seq 1 45); do [ -s "$APP/tunnel.env" ] && break; sleep 2; done
sleep 25
STATE=$(systemctl is-active moysklad-bot.service)
URL=$(cut -d= -f2- "$APP/tunnel.env" 2>/dev/null)
say "Bot holati: $STATE; Mini App manzili: ${URL:-(hali yoq)}"

STATE="$STATE" URL="$URL" ENV_FILE="$ENV_FILE" "$APP/venv/bin/python" -I - <<'PY' || true
import json, os, urllib.parse, urllib.request
from dotenv import dotenv_values

env = dotenv_values(os.environ["ENV_FILE"])
token = (env.get("TELEGRAM_BOT_TOKEN") or "").strip()
admins = [a.strip() for a in (env.get("ADMIN_IDS") or "").split(",") if a.strip().isdigit()]
ok = os.environ["STATE"] == "active"
url = os.environ.get("URL") or "yo'q"
text = ("✅ Bot Oracle serverida ishga tushdi.\nMini App manzili: " + url) if ok else \
       ("❌ Bot Oracle serverida ishga tushmadi (holat: " + os.environ["STATE"] + ").\n"
        "Serverda tekshirish: sudo journalctl -u moysklad-bot -n 50")
for a in admins:
    data = urllib.parse.urlencode({"chat_id": a, "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20).read()
    except Exception as e:
        print("Telegram xabari yuborilmadi:", type(e).__name__)
PY
say "Tayyor. Log: sudo journalctl -u moysklad-bot -f"
