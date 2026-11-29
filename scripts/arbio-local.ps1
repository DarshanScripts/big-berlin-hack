param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet("start", "stop", "restart")]
    [string]$Operation,
    [Parameter(Position = 1)]
    [string]$Flag = "",
    [Parameter(Position = 2)]
    [string]$ExtraFlag = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root "var\arbio-local"
$WebUrl = "http://127.0.0.1:5173"
$ApiUrl = "http://127.0.0.1:8000"

New-Item -ItemType Directory -Force -Path $Runtime | Out-Null

$Mode = ""
$NoBrowser = ($env:ARBIO_NO_BROWSER -eq "1")
foreach ($Arg in @($Flag, $ExtraFlag)) {
    if ($Arg -eq "--live") { $Mode = "live" }
    elseif ($Arg -eq "--fixtures") { $Mode = "fixtures" }
    elseif ($Arg -eq "--no-browser") { $NoBrowser = $true }
    elseif ($Arg -ne "") {
        Write-Error "Usage: start.cmd [--live|--fixtures] [--no-browser]"
        exit 1
    }
}

function Test-ServiceRunning([string]$Name) {
    $PidFile = Join-Path $Runtime "$Name.pid"
    if (-not (Test-Path $PidFile)) { return $false }
    $RawPid = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
    if (-not ($RawPid -match '^\d+$')) { return $false }
    $Proc = Get-Process -Id ([int]$RawPid) -ErrorAction SilentlyContinue
    return $null -ne $Proc
}

function Stop-ServiceProc([string]$Name) {
    $PidFile = Join-Path $Runtime "$Name.pid"
    if (Test-Path $PidFile) {
        $RawPid = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
        if ($RawPid -match '^\d+$') {
            $Proc = Get-Process -Id ([int]$RawPid) -ErrorAction SilentlyContinue
            if ($null -ne $Proc) {
                & taskkill /PID $RawPid /T /F | Out-Null
                Write-Output "Stopped $Name (PID $RawPid)."
            }
        }
        Remove-Item -Force -ErrorAction SilentlyContinue $PidFile
    }
}

function Test-PortFree([int]$Port) {
    $Conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    return $null -eq $Conn
}

function Get-NgrokUrl() {
    try {
        $Tunnels = (Invoke-RestMethod -Uri "http://127.0.0.1:4040/api/tunnels" -TimeoutSec 2 -ErrorAction Stop).tunnels
        $Https = $Tunnels | Where-Object { $_.public_url -like "https://*" } | Select-Object -First 1
        if ($Https) { return $Https.public_url.TrimEnd("/") }
    } catch {}
    return ""
}

function Sync-VonageWebhooks([string]$PyExe, [string]$PublicBase) {
    if (-not $PublicBase) { return }
    $PyCode = @'
import sys, httpx
from app.store import settings
from app.voice.vonage import build_vonage_app_jwt
base = sys.argv[1].rstrip("/")
if not (settings.vonage_application_id and settings.vonage_private_key_path):
    sys.exit(0)
vjwt = build_vonage_app_jwt(settings.vonage_application_id, settings.vonage_private_key_path)
hdr = {"Authorization": f"Bearer {vjwt}", "Content-Type": "application/json"}
url = f"https://api.nexmo.com/v2/applications/{settings.vonage_application_id}"
cur = httpx.get(url, headers=hdr, timeout=8.0).json()
voice = (cur.get("capabilities") or {}).get("voice") or {}
wh = voice.get("webhooks") or {}
want_ans = f"{base}/webhooks/vonage/answer"
want_ev = f"{base}/webhooks/vonage/events"
if (wh.get("answer_url") or {}).get("address") == want_ans and (wh.get("event_url") or {}).get("address") == want_ev and voice.get("signed_callbacks") is True:
    print("UNCHANGED")
    sys.exit(0)
wh["answer_url"] = {"address": want_ans, "http_method": "POST"}
wh["event_url"] = {"address": want_ev, "http_method": "POST"}
voice["webhooks"] = wh
voice["signed_callbacks"] = True
cur["capabilities"]["voice"] = voice
payload = {"name": cur["name"], "keys": {"public_key": cur["keys"]["public_key"]}, "capabilities": cur["capabilities"]}
r = httpx.put(url, headers=hdr, json=payload, timeout=8.0)
print("SYNCED" if r.status_code == 200 else f"ERR:{r.status_code}")
'@
    try {
        Push-Location (Join-Path $Root "server")
        $Res = & $PyExe -c $PyCode $PublicBase 2>$null
        Pop-Location
        if ($Res -eq "SYNCED") {
            Write-Output "Synced Vonage Voice webhooks to $PublicBase."
        }
    } catch {
        try { Pop-Location } catch {}
    }
}

function Find-Browser() {
    $Candidates = @(
        @{ Name = "Comet"; Path = "$env:LOCALAPPDATA\Perplexity\Comet\Application\comet.exe"; Incognito = "--incognito" },
        @{ Name = "Chrome"; Path = "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"; Incognito = "--incognito" },
        @{ Name = "Chrome"; Path = "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe"; Incognito = "--incognito" },
        @{ Name = "Edge"; Path = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"; Incognito = "--inprivate" },
        @{ Name = "Edge"; Path = "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"; Incognito = "--inprivate" }
    )
    foreach ($C in $Candidates) {
        if (Test-Path $C.Path) { return $C }
    }
    return $null
}

function Open-SessionBrowsers([string]$RunMode, [string]$PyExe) {
    if ($NoBrowser) { return }
    $Browser = Find-Browser
    if (-not $Browser) { return }

    $StaffUrl = "$WebUrl/ops"
    $GuestUrl = "$WebUrl/"

    if ($RunMode -eq "live") {
        $PyCode = @'
import json, os
from app import enroll
from app.store import transaction
org = "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
resv = os.environ.get("ARBIO_GUEST_RESERVATION", "rsv-3eeb36b503f1")
phone = os.environ.get("ARBIO_STAFF_PHONE", "")
if not phone:
    with transaction() as db:
        row = db.execute("SELECT phone FROM staff_phones ORDER BY rowid DESC LIMIT 1").fetchone()
        if row:
            phone = row["phone"]
staff_link = enroll.issue("staff", org=org, team="Guest Communication", phone=phone or None) + "&role=staff&auto=1"
guest_link = enroll.issue("guest", reservation=resv) + "&role=guest&auto=1"
print(json.dumps({"staff": staff_link, "guest": guest_link}))
'@
        try {
            Push-Location (Join-Path $Root "server")
            $RawJson = & $PyExe -c $PyCode 2>$null
            Pop-Location
            if ($RawJson) {
                $Links = $RawJson | ConvertFrom-Json
                if ($Links.staff) { $StaffUrl = $Links.staff }
                if ($Links.guest) { $GuestUrl = $Links.guest }
            }
        } catch {
            try { Pop-Location } catch {}
        }
    }

    Start-Process -FilePath $Browser.Path -ArgumentList @("--new-window", $StaffUrl) | Out-Null
    Start-Sleep -Milliseconds 350
    Start-Process -FilePath $Browser.Path -ArgumentList @($Browser.Incognito, "--new-window", $GuestUrl) | Out-Null
    Write-Output "Opened Staff (/ops) in $($Browser.Name) and Guest (/) in $($Browser.Name) private/incognito window."
}

if ($Operation -eq "stop") {
    Stop-ServiceProc "web"
    Stop-ServiceProc "api"
    exit 0
}

$ModeFile = Join-Path $Runtime "mode"
if (-not $Mode -and $Operation -eq "restart" -and (Test-Path $ModeFile)) {
    $Mode = (Get-Content $ModeFile | Select-Object -First 1).Trim()
}
if (-not $Mode) {
    if (Test-Path (Join-Path $Root "server\app\main.py")) { $Mode = "live" } else { $Mode = "fixtures" }
}

if ($Operation -eq "restart") {
    Stop-ServiceProc "web"
    Stop-ServiceProc "api"
    Start-Sleep -Milliseconds 400
} elseif ((Test-ServiceRunning "web") -or (Test-ServiceRunning "api")) {
    $Prev = if (Test-Path $ModeFile) { (Get-Content $ModeFile | Select-Object -First 1).Trim() } else { "" }
    if ($Prev -eq $Mode -and (Test-ServiceRunning "web") -and ($Mode -eq "fixtures" -or (Test-ServiceRunning "api"))) {
        Write-Output "Already running in $Mode mode at $WebUrl."
        $PyExe = Join-Path $Root "server\.venv\Scripts\python.exe"
        Open-SessionBrowsers $Mode $PyExe
        exit 0
    }
    Write-Error "An Arbio service is already running. Use restart.cmd to replace it."
    exit 1
}

if (-not (Test-PortFree 5173)) { Write-Error "Port 5173 is already in use."; exit 1 }
if ($Mode -eq "live" -and -not (Test-PortFree 8000)) { Write-Error "Port 8000 is already in use."; exit 1 }

if (-not (Test-Path (Join-Path $Root "web\node_modules\vite\bin\vite.js"))) {
    npm --prefix (Join-Path $Root "web") ci
}
if ($Mode -eq "live") {
    Push-Location (Join-Path $Root "server")
    uv sync --locked | Out-Null
    Pop-Location
}

function Start-ServiceProc([string]$Name, [string]$WorkDir, [string]$FilePath, [string[]]$ProcArgs, [string]$HealthUrl) {
    $OutLog = Join-Path $Runtime "$Name.log"
    $ErrLog = Join-Path $Runtime "$Name.err.log"
    $Proc = Start-Process -FilePath $FilePath -ArgumentList $ProcArgs -WorkingDirectory $WorkDir -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog -WindowStyle Hidden -PassThru
    Set-Content -Path (Join-Path $Runtime "$Name.pid") -Value $Proc.Id
    for ($i = 0; $i -lt 100; $i++) {
        if ($Proc.HasExited) { break }
        try {
            $Resp = Invoke-WebRequest -Uri $HealthUrl -UseBasicParsing -TimeoutSec 1
            if ($Resp.StatusCode -ge 200 -and $Resp.StatusCode -lt 400) { return }
        } catch {}
        Start-Sleep -Milliseconds 150
    }
    Stop-ServiceProc "web"
    Stop-ServiceProc "api"
    Write-Error "$Name failed to start. See $OutLog and $ErrLog"
    exit 1
}

$ViteArgs = @("node_modules\vite\bin\vite.js", "--host", "127.0.0.1", "--port", "5173", "--strictPort")
$PyExe = Join-Path $Root "server\.venv\Scripts\python.exe"
if ($Mode -eq "live") {
    $env:APP_ORIGIN = if ($env:APP_ORIGIN) { $env:APP_ORIGIN } else { $WebUrl }
    $NgrokUrl = Get-NgrokUrl
    if ($NgrokUrl) {
        $env:PUBLIC_WEBHOOK_BASE_URL = $NgrokUrl
        Sync-VonageWebhooks $PyExe $NgrokUrl
    }
    if (-not (Test-Path (Join-Path $Root "var\cases.sqlite3"))) {
        Push-Location (Join-Path $Root "server")
        & $PyExe -m app.import_pack | Out-Null
        Pop-Location
    }
    Start-ServiceProc "api" (Join-Path $Root "server") $PyExe @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000") "$ApiUrl/openapi.json"
} else {
    $ViteArgs += @("--mode", "fixtures")
}
Start-ServiceProc "web" (Join-Path $Root "web") "node" $ViteArgs "$WebUrl/"

Set-Content -Path $ModeFile -Value $Mode
Write-Output "Running in $Mode mode. Guest: $WebUrl/   Staff: $WebUrl/ops"
Write-Output "Logs: $Runtime"
Open-SessionBrowsers $Mode $PyExe
