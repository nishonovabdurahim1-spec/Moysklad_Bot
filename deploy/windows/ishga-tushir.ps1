# Moysklad bot - Windows'da ishga tushirgich. Oynani yopsangiz, bot to'xtaydi.
# Cloudflare tunneli https manzil beradi (Mini App va MoySklad webhook uchun).
# Bot yoki tunnel yiqilsa, 10 soniyadan keyin o'zi qayta ishga tushadi.
$ErrorActionPreference = 'Continue'
$Root   = Split-Path -Parent $MyInvocation.MyCommand.Path
$Py     = Join-Path $Root 'venv\Scripts\python.exe'
$BotDir = Join-Path $Root 'src\moysklad_bot'
$Cf     = Join-Path $Root 'cloudflared.exe'
$TunErr = Join-Path $Root 'tunnel.log'
$TunOut = Join-Path $Root 'tunnel.out.log'
$host.UI.RawUI.WindowTitle = 'Moysklad bot - bu oynani yopmang'

$mutex = New-Object System.Threading.Mutex($false, 'Local\MoyskladBotLauncher')
if (-not $mutex.WaitOne(0)) {
  Write-Host 'Bot allaqachon boshqa oynada ishlayapti.' -ForegroundColor Yellow
  Start-Sleep 8; exit
}

$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'
$env:DB_PATH = Join-Path $Root 'data\bot.db'
$env:PORT = '8080'
$env:WEB_HOST = '127.0.0.1'   # faqat tunnel orqali; Windows tarmoq ogohlantirishi chiqmaydi

function Say($t) { Write-Host ("[{0}] {1}" -f (Get-Date -Format 'dd.MM HH:mm:ss'), $t) -ForegroundColor Cyan }

function Stop-Mine($name) {
  Get-Process -Name $name -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue
}

function Start-Tunnel {
  Stop-Mine 'cloudflared'
  Remove-Item $TunErr, $TunOut -ErrorAction SilentlyContinue
  $script:tun = Start-Process -FilePath $Cf -WindowStyle Hidden -PassThru `
    -ArgumentList 'tunnel','--no-autoupdate','--url','http://127.0.0.1:8080' `
    -RedirectStandardError $TunErr -RedirectStandardOutput $TunOut
  $script:url = ''
  for ($i = 0; $i -lt 60 -and -not $script:url; $i++) {
    Start-Sleep 2
    if (Test-Path $TunErr) {
      $m = Select-String -Path $TunErr -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' -AllMatches |
        ForEach-Object { $_.Matches } | ForEach-Object { $_.Value } |
        Where-Object { $_ -notlike 'https://api.*' } | Select-Object -First 1
      if ($m) { $script:url = $m }
    }
    if ($script:tun.HasExited) { break }
  }
  if ($script:url) { Say "Mini App manzili: $($script:url)" }
  else { Say 'Tunnel manzil bermadi: bot ishlaydi, lekin Mini App va avto-otgruzka hozircha ishlamaydi.' }
}

# .env tekshiruvi: BOM'ni tuzatadi, bo'sh qatorlarni olib tashlaydi, majburiylari yo'q bo'lsa Bloknotni ochadi
$Checker = Join-Path $Root 'src\deploy\windows\env_tekshir.py'
$EnvFile = Join-Path $Root '.env'
if (Test-Path $Checker) {
  while ($true) {
    & $Py -I $Checker $EnvFile --clean
    if ($LASTEXITCODE -ne 2) { break }
    Say 'Bloknot ochiladi: yetishmayotgan qiymatlarni qo''shtirnoq ichiga joylang, saqlang (Ctrl+S) va yoping.'
    & $Py -I $Checker $EnvFile --add-missing | Out-Null
    Start-Process notepad.exe -ArgumentList "`"$EnvFile`"" -Wait
  }
}

Stop-Mine 'python'
$tun = $null; $url = ''
while ($true) {
  if (-not $tun -or $tun.HasExited) { Start-Tunnel }
  $env:WEBAPP_URL = $url
  Say 'Bot ishga tushmoqda...'
  $bot = Start-Process -FilePath $Py -ArgumentList 'bot.py' -WorkingDirectory $BotDir -NoNewWindow -PassThru
  while (-not $bot.HasExited) {
    Start-Sleep 15
    if ($url -and $tun.HasExited) {
      Say 'Tunnel uzildi: bot yangi manzil bilan qayta ishga tushadi.'
      Stop-Process -Id $bot.Id -Force -ErrorAction SilentlyContinue
      break
    }
  }
  Say 'Bot to''xtadi. 10 soniyadan keyin qayta ishga tushadi...'
  Start-Sleep 10
}
