<#
  Strike — керування на Windows (PowerShell). Запускати з теки Strike:
    .\strike.ps1 start                 — перший запуск / оновлення (збирає й запускає все)
    .\strike.ps1 stop                  — зупинити
    .\strike.ps1 status                — стан контейнерів і синхронізації
    .\strike.ps1 sync [-Force]         — синхронізувати з SPILKA зараз
    .\strike.ps1 regenerate a@b.c ...  — нові паролі вказаним особам (архів — на пошту)
    .\strike.ps1 regenerate-all        — нові паролі ВСІМ (з підтвердженням)
    .\strike.ps1 archive-password      — показати пароль до архівів з обліковими даними
    .\strike.ps1 shared-secret         — спільний секрет для .env SPILKA (STRIKE_SHARED_SECRET)
    .\strike.ps1 notify-secret [vnesok] — секрет сповіщень для .env VNESOK (STRIKE_NOTIFY_SECRET)
    .\strike.ps1 logs [сервіс]         — журнали (напр. strike-core, synapse, egress)
    .\strike.ps1 trust                 — тестовий режим (tls internal): довіряти сертифікату Caddy в Windows
#>
param(
    [Parameter(Position = 0)][string]$Command = "status",
    [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Rest,
    [switch]$Force
)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Ensure-Env {
    if (-not (Test-Path ".env")) {
        Copy-Item ".env.example" ".env"
        Write-Host "Створено .env із зразка. Заповніть домен (або 6 значень «тест:» для тестового режиму), SPILKA_PUBLIC_URL, потім запустіть ще раз." -ForegroundColor Yellow
        notepad ".env"
        exit 1
    }
    foreach ($d in "secrets", "generated", "export", "recordings") { New-Item -ItemType Directory -Force -Path $d | Out-Null }
    # спільна мережа модулів dcentralized (SPILKA, VNESOK, PPOSwiki, Ollama, Strike) — створюється один раз
    $nets = docker network ls --format "{{.Name}}"
    if (-not ($nets -contains "dcentralized-link")) { docker network create dcentralized-link | Out-Null }
    # мережа вебсерверів модулів для Caddy (єдина точка входу HTTPS)
    if (-not ($nets -contains "dcentralized-web")) { docker network create dcentralized-web | Out-Null }
    New-Item -ItemType Directory -Force -Path "..\server\public\source" | Out-Null
}

switch ($Command) {
    "start" {
        Ensure-Env
        # спершу конфігурація (init), потім решта контейнерів: інакше Docker створює теки на місці ще не згенерованих файлів
        docker compose build
        if ($LASTEXITCODE -ne 0) { Write-Host "Збірка не вдалася — див. повідомлення вище." -ForegroundColor Red; exit 1 }
        docker compose run --rm init
        if ($LASTEXITCODE -ne 0) { Write-Host "Не вдалося згенерувати конфігурацію (init) — див. повідомлення вище." -ForegroundColor Red; exit 1 }
        docker compose up -d
        # змонтовані конфігурації (homeserver.yaml, strike_guard, Caddyfile) Docker сам не перечитує — перезапуск;
        # Element копіює config.json (теми, модуль) лише під час запуску контейнера — його теж
        docker compose restart synapse caddy element | Out-Null
        Write-Host "`nStrike запускається. Перший старт займає кілька хвилин (база, сертифікат)." -ForegroundColor Green
        Write-Host "Архів з логінами й паролями — у теці export\credentials (найперший — лише там; далі — ще й в особисті повідомлення Strike Голові)."
        if (Select-String -Path ".env" -Pattern '^\s*CADDY_TLS_DIRECTIVE\s*=\s*tls internal' -Quiet) {
            Write-Host "Тестовий сертифікат (tls internal): один раз виконайте .\strike.ps1 trust — інакше браузер попереджатиме, а Strike не зможе завантажувати медіа (Service Worker)." -ForegroundColor Yellow
        }
    }
    "stop" { docker compose down }
    "status" {
        docker compose ps
        docker compose exec strike-core python -m strike_core status
    }
    "sync" {
        if ($Force) { docker compose exec strike-core python -m strike_core sync --force }
        else { docker compose exec strike-core python -m strike_core sync }
    }
    "regenerate" {
        if (-not $Rest) { Write-Host "Вкажіть e-mail: .\strike.ps1 regenerate person@pposoneu.org"; exit 2 }
        docker compose exec strike-core python -m strike_core regenerate @Rest
    }
    "regenerate-all" {
        $answer = Read-Host "Усі посадові особи отримають нові паролі, старі сеанси завершаться. Напишіть ТАК"
        if ($answer -ne "ТАК") { Write-Host "Скасовано."; exit 1 }
        docker compose exec strike-core python -m strike_core regenerate --all --confirm ТАК
    }
    "archive-password" { Get-Content "secrets\credentials_archive_password" }
    "shared-secret" { Get-Content "secrets\strike_shared_secret" }
    "notify-secret" {
        $mod = if ($Rest) { $Rest[0] } else { "vnesok" }
        $f = "secrets\notify_${mod}_secret"
        if (-not (Test-Path $f)) { Write-Host "Секрету ще немає: запустіть Strike і перевірте STRIKE_NOTIFY_CLIENTS у .env." -ForegroundColor Yellow; exit 1 }
        Get-Content $f
    }
    "trust" {
        # Тестовий режим: Caddy підписує https://<домен> власним кореневим сертифікатом (tls internal). Поки Windows йому
        # не довіряє, браузер показує попередження і не дає Element зареєструвати Service Worker («Не вдалося
        # завантажити Service Worker» — не відкриваються зображення й файли). На сервері з Let's Encrypt це не потрібно.
        New-Item -ItemType Directory -Force -Path "secrets" | Out-Null
        $crt = Join-Path $PSScriptRoot "secrets\caddy-local-root.crt"
        docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt $crt
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $crt)) {
            Write-Host "Сертифіката ще немає: запустіть Strike (.\strike.ps1 start) і відкрийте Strike у браузері один раз, потім повторіть." -ForegroundColor Yellow
            exit 1
        }
        $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $crt
        if (Get-ChildItem Cert:\CurrentUser\Root | Where-Object { $_.Thumbprint -eq $cert.Thumbprint }) {
            Write-Host "Сертифікат «$($cert.GetNameInfo('SimpleName', $false))» уже довірений для цього користувача Windows." -ForegroundColor Green
        } else {
            Write-Host "Windows попросить підтвердити встановлення сертифіката «$($cert.GetNameInfo('SimpleName', $false))» — натисніть «Так»." -ForegroundColor Yellow
            Import-Certificate -FilePath $crt -CertStoreLocation Cert:\CurrentUser\Root | Out-Null
            Write-Host "Сертифікат додано до довірених (поточний користувач Windows)." -ForegroundColor Green
        }
        Write-Host "Закрийте ВСІ вікна браузера й відкрийте Strike знову (Ctrl+F5). Chrome й Edge беруть сертифікати з Windows;"
        Write-Host "Firefox — якщо попередження лишилось: about:config → security.enterprise_roots.enabled = true."
    }
    "logs" {
        if ($Rest) { docker compose logs -f --tail 200 @Rest } else { docker compose logs -f --tail 100 }
    }
    default { Get-Help $PSCommandPath }
}
