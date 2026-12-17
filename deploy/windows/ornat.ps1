# Moysklad bot - Windows kompyuterga o'rnatuvchi.
# Ishga tushirish (PowerShell oynasida):
#   irm https://raw.githubusercontent.com/nishonovabdurahim1-spec/Moysklad_Bot/main/deploy/windows/ornat.ps1 | iex
#
# Nima qiladi: Python 3.12 (bo'lmasa) va Cloudflare tunnelini o'rnatadi, bot kodini GitHub'dan oladi,
# sozlamalarni Render'dan ko'chiradi (Render API kaliti bilan; qiymatlar ekranga chiqmaydi),
# ish stolida "Moysklad bot" yorlig'ini yaratadi va botni ishga tushiradi.
# Qayta ishga tushirish xavfsiz: kod yangilanadi, .env va baza saqlanadi.

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo      = 'nishonovabdurahim1-spec/Moysklad_Bot'
$Branch    = 'main'
$ServiceId = 'srv-dbnudbm417fc73epgmpg'
$Root      = Join-Path $env:USERPROFILE 'MoyskladBot'
$PyExe     = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
$PyUrl     = 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe'
$CfUrl     = 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe'

function Say($t) { Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $t) -ForegroundColor Cyan }
function Fail($t) { Write-Host "XATO: $t" -ForegroundColor Red; Read-Host 'Oynani yopish uchun Enter bosing'; throw $t }

New-Item -ItemType Directory -Force -Path $Root, (Join-Path $Root 'data') | Out-Null

# Ishlab turgan bot bo'lsa, to'xtatamiz (kod yangilanishi uchun)
Get-Process -Name cloudflared -ErrorAction SilentlyContinue |
  Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue
Get-Process -Name python -ErrorAction SilentlyContinue |
  Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue

# 1) Python
Say '1/6 Python tekshirilmoqda...'
if (-not (Test-Path $PyExe)) {
  Say 'Python 3.12 o''rnatilmoqda (2-3 daqiqa)...'
  $inst = Join-Path $env:TEMP 'python-3.12.8-amd64.exe'
  try { Invoke-WebRequest -UseBasicParsing -Uri $PyUrl -OutFile $inst -ErrorAction Stop } catch { Fail "Python yuklab olinmadi: $($_.Exception.Message)" }
  $p = Start-Process -FilePath $inst -ArgumentList '/quiet','InstallAllUsers=0','PrependPath=0','Include_test=0','Include_launcher=0' -Wait -PassThru
  if (-not (Test-Path $PyExe)) { Fail "Python o'rnatilmadi (kod $($p.ExitCode))." }
}

# 2) Bot kodi
Say '2/6 Bot kodi yuklab olinmoqda...'
$zip = Join-Path $env:TEMP 'moysklad-bot.zip'
$tmp = Join-Path $env:TEMP 'moysklad-bot-src'
try { Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile $zip -ErrorAction Stop } catch { Fail "kod yuklab olinmadi: $($_.Exception.Message)" }
if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
Expand-Archive -Path $zip -DestinationPath $tmp -Force -ErrorAction Stop
$inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
$Src = Join-Path $Root 'src'
if (Test-Path $Src) { Remove-Item -Recurse -Force $Src }
Move-Item $inner.FullName $Src -ErrorAction Stop
$BotDir = Join-Path $Src 'moysklad_bot'
if (-not (Test-Path (Join-Path $BotDir 'bot.py'))) { Fail 'bot.py topilmadi.' }

# 3) Kutubxonalar
Say '3/6 Python kutubxonalari o''rnatilmoqda (bir necha daqiqa)...'
$Venv = Join-Path $Root 'venv'
$VPy = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path $VPy)) { & $PyExe -m venv $Venv; if ($LASTEXITCODE) { Fail 'venv yaratilmadi.' } }
& $VPy -m pip install -q --disable-pip-version-check -r (Join-Path $BotDir 'requirements.txt')
if ($LASTEXITCODE) { Fail 'kutubxonalar o''rnatilmadi (internetni tekshiring).' }

# 4) Sozlamalar (.env)
Say '4/6 Sozlamalar...'
$EnvFile = Join-Path $Root '.env'
if ((Test-Path $EnvFile) -and ((Get-Item $EnvFile).Length -gt 0)) {
  Say '.env allaqachon bor - tegilmadi.'
} else {
  Write-Host ''
  Write-Host 'Render API kalitini joylang (Render -> Account Settings -> API Keys -> Create API Key).' -ForegroundColor Yellow
  Write-Host 'Kalit ekranda ko''rinmaydi. Sichqonchaning o''ng tugmasi bilan joylab, Enter bosing:' -ForegroundColor Yellow
  $sec = Read-Host -AsSecureString
  $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
  $env:RENDER_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
  [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
  $env:RENDER_SERVICE_ID = $ServiceId
  $env:ENV_FILE = $EnvFile
  $fetch = Join-Path $env:TEMP 'moysklad-render-env.py'
  @'
import json, os, urllib.parse, urllib.request

key, sid, out = os.environ["RENDER_API_KEY"].strip(), os.environ["RENDER_SERVICE_ID"], os.environ["ENV_FILE"]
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
        k, v = ev.get("key"), ev.get("value") or ""
        if k and v and k not in skip and not k.startswith("RENDER"):
            pairs.append((k, v))
    cursor = data[-1].get("cursor")
    if len(data) < 100 or not cursor:
        break
if not pairs:
    raise SystemExit("Render hech qanday sozlama qaytarmadi")


def q(v):
    return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"


with open(out, "w", encoding="utf-8") as f:
    f.write("# Render'dan ko'chirilgan sozlamalar\n")
    for k, v in pairs:
        f.write(f"{k}={q(v)}\n")
print(f"{len(pairs)} ta sozlama ko'chirildi.")
'@ | Set-Content -Path $fetch -Encoding UTF8
  & $VPy -I $fetch
  $ok = ($LASTEXITCODE -eq 0)
  Remove-Item $fetch -ErrorAction SilentlyContinue
  Remove-Item Env:RENDER_API_KEY -ErrorAction SilentlyContinue
  if (-not $ok) {
    Write-Host ''
    Write-Host 'Render''dan olib bo''lmadi. Bloknot ochiladi: qiymatlarni Render -> Moysklad_Bot -> Environment' -ForegroundColor Yellow
    Write-Host 'sahifasidan KALIT=''qiymat'' ko''rinishida yozing, saqlang (Ctrl+S) va bloknotni yoping.' -ForegroundColor Yellow
    @"
TELEGRAM_BOT_TOKEN=''
ADMIN_IDS=''
WORKER_IDS=''
MOYSKLAD_TOKEN=''
WEBHOOK_SECRET=''
"@ | Set-Content -Path $EnvFile -Encoding UTF8
    Start-Process notepad.exe -ArgumentList "`"$EnvFile`"" -Wait
  }
}

# 5) Cloudflare tuneli (Mini App va MoySklad webhook uchun https manzil)
Say '5/6 Cloudflare tuneli...'
$Cf = Join-Path $Root 'cloudflared.exe'
if (-not (Test-Path $Cf)) {
  try { Invoke-WebRequest -UseBasicParsing -Uri $CfUrl -OutFile $Cf -ErrorAction Stop } catch { Fail "cloudflared yuklab olinmadi: $($_.Exception.Message)" }
}

# 6) Ishga tushirgich, yorliqlar
Say '6/6 Yorliqlar yaratilmoqda...'
$Launcher = Join-Path $Root 'ishga-tushir.ps1'
Copy-Item (Join-Path $Src 'deploy\windows\ishga-tushir.ps1') $Launcher -Force
$ws = New-Object -ComObject WScript.Shell
function New-Lnk($path) {
  $l = $ws.CreateShortcut($path)
  $l.TargetPath = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $l.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$Launcher`""
  $l.WorkingDirectory = $Root
  $l.WindowStyle = 7
  $l.Description = 'Moysklad Telegram bot'
  $l.Save()
}
New-Lnk (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Moysklad bot.lnk')

$a = Read-Host 'Kompyuter yonganda bot o''zi ishga tushsinmi? (h = ha, y = yo''q)'
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Moysklad bot.lnk'
if ($a -match '^\s*h') { New-Lnk $startup; Say 'Avtomatik ishga tushish yoqildi.' }
elseif (Test-Path $startup) { Remove-Item $startup }

$s = Read-Host 'Rozetkaga ulangan paytda kompyuter uxlab qolmasin? Uxlasa bot to''xtaydi. (h = ha, y = yo''q)'
if ($s -match '^\s*h') { powercfg /change standby-timeout-ac 0; Say 'Rozetkadagi uyqu o''chirildi.' }

Say 'Bot ishga tushirilmoqda. Yangi oyna ochiladi: uni yopmang (kichraytirish mumkin).'
Start-Process (Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe') `
  -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$Launcher`"" -WorkingDirectory $Root
Write-Host ''
Write-Host 'Tayyor. Keyinchalik botni ish stolidagi "Moysklad bot" yorlig''i bilan yoqasiz.' -ForegroundColor Green
