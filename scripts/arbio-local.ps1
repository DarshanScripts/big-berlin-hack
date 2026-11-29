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

function Ensure-Ngrok() {
    $Url = Get-NgrokUrl
    if ($Url) { return $Url }
    $NgrokCmd = Get-Command ngrok -ErrorAction SilentlyContinue
    if (-not $NgrokCmd) { return "" }
    $OutLog = Join-Path $Runtime "ngrok.log"
    $ErrLog = Join-Path $Runtime "ngrok.err.log"
    $Proc = Start-Process -FilePath $NgrokCmd.Source -ArgumentList @("http", "127.0.0.1:8000") -WorkingDirectory $Root -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog -WindowStyle Hidden -PassThru
    Set-Content -Path (Join-Path $Runtime "ngrok.pid") -Value $Proc.Id
    for ($i = 0; $i -lt 40; $i++) {
        if ($Proc.HasExited) { break }
        $Url = Get-NgrokUrl
        if ($Url) {
            Write-Output "Started ngrok tunnel: $Url"
            return $Url
        }
        Start-Sleep -Milliseconds 200
    }
    return ""
}

function Sync-VonageWebhooks([string]$PyExe, [string]$PublicBase) {
    if (-not $PublicBase) { return }
    try {
        Push-Location (Join-Path $Root "server")
        $Res = (& $PyExe -m app.local_boot sync-vonage $PublicBase 2>$null | Select-Object -Last 1)
        Pop-Location
        if ($Res -eq "SYNCED") {
            Write-Output "Synced Vonage Voice webhooks to $PublicBase."
        }
    } catch {
        try { Pop-Location } catch {}
    }
}

function Get-InstalledBrowsers() {
    $Candidates = @(
        @{ Name = "Comet"; Path = "$env:LOCALAPPDATA\Perplexity\Comet\Application\comet.exe"; Incognito = "--incognito" },
        @{ Name = "Chrome"; Path = "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"; Incognito = "--incognito" },
        @{ Name = "Chrome"; Path = "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe"; Incognito = "--incognito" },
        @{ Name = "Edge"; Path = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"; Incognito = "--inprivate" },
        @{ Name = "Edge"; Path = "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"; Incognito = "--inprivate" }
    )
    $Found = @()
    $Seen = @{}
    foreach ($C in $Candidates) {
        if ((Test-Path $C.Path) -and (-not $Seen.ContainsKey($C.Name))) {
            $Seen[$C.Name] = $true
            $Found += $C
        }
    }
    return $Found
}

function Open-SessionBrowsers([string]$RunMode, [string]$PyExe) {
    if ($NoBrowser) { return }
    $Browsers = Get-InstalledBrowsers
    if (-not $Browsers -or $Browsers.Count -eq 0) { return }

    $Preferred = if ($env:ARBIO_BROWSER) { $env:ARBIO_BROWSER.Trim().ToLower() } else { "" }
    $Browser = if ($Preferred) {
        $Match = $Browsers | Where-Object { $_.Name.ToLower() -eq $Preferred } | Select-Object -First 1
        if ($Match) { $Match } else { $Browsers[0] }
    } else {
        $Browsers[0]
    }

    $StaffUrl = "$WebUrl/map"
    $GuestUrl = "$WebUrl/help"

    if ($RunMode -eq "live") {
        try {
            Push-Location (Join-Path $Root "server")
            $RawJson = & $PyExe -m app.local_boot issue-links 2>$null
            Pop-Location
            if ($RawJson) {
                $Links = ($RawJson -join "`n") | ConvertFrom-Json
                if ($Links.staff) { $StaffUrl = $Links.staff }
                if ($Links.guest) { $GuestUrl = $Links.guest }
            }
        } catch {
            try { Pop-Location } catch {}
        }
    }

    Start-Process -FilePath $Browser.Path -ArgumentList @("--start-maximized", "--new-window", $StaffUrl) -WindowStyle Maximized | Out-Null
    Start-Sleep -Milliseconds 350
    Start-Process -FilePath $Browser.Path -ArgumentList @($Browser.Incognito, "--start-maximized", "--new-window", $GuestUrl) -WindowStyle Maximized | Out-Null
    Write-Output "Auto-signed in & opened Staff (/ops) in $($Browser.Name) and Guest (/) in $($Browser.Name) Incognito."
}

if ($Operation -eq "stop") {
    Stop-ServiceProc "staff-worker"
    Stop-ServiceProc "worker"
    Stop-ServiceProc "web"
    Stop-ServiceProc "api"
    Stop-ServiceProc "ngrok"
    exit 0
}

$ModeFile = Join-Path $Runtime "mode"
if (-not $Mode -and $Operation -eq "restart" -and (Test-Path $ModeFile)) {
    $Mode = (Get-Content $ModeFile | Select-Object -First 1).Trim()
}
if (-not $Mode) {
    if (Test-Path (Join-Path $Root "server\app\main.py")) { $Mode = "live" } else { $Mode = "fixtures" }
}

$PyExe = Join-Path $Root "server\.venv\Scripts\python.exe"
$env:APP_ORIGIN = if ($env:APP_ORIGIN) { $env:APP_ORIGIN } else { $WebUrl }

if ($Operation -eq "restart") {
    Stop-ServiceProc "staff-worker"
    Stop-ServiceProc "worker"
    Stop-ServiceProc "web"
    Stop-ServiceProc "api"
    Start-Sleep -Milliseconds 400
} elseif ((Test-ServiceRunning "web") -or (Test-ServiceRunning "api")) {
    $Prev = if (Test-Path $ModeFile) { (Get-Content $ModeFile | Select-Object -First 1).Trim() } else { "" }
    if ($Prev -eq $Mode -and (Test-ServiceRunning "web") -and ($Mode -eq "fixtures" -or (Test-ServiceRunning "api"))) {
        Write-Output "Already running in $Mode mode at $WebUrl."
        Open-SessionBrowsers $Mode $PyExe
        exit 0
    }
    Write-Error "An Arbio service is already running. Use restart.cmd to replace it."
    exit 1
}

if (-not (Test-PortFree 5173)) { Write-Error "Port 5173 is already in use."; exit 1 }
if ($Mode -eq "live" -and -not (Test-PortFree 8000)) { Write-Error "Port 8000 is already in use."; exit 1 }

if (-not (Test-Path (Join-Path $Root "web\node_modules\vite\bin\vite.js")) -or -not (Test-Path (Join-Path $Root "web\node_modules\@assistant-ui\react\package.json"))) {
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
if ($Mode -eq "live") {
    $NgrokUrl = Ensure-Ngrok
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
    $WorkerDir = Join-Path $Root "integrations\phone-agent"
    $WorkerPy = Join-Path $WorkerDir ".venv\Scripts\python.exe"
    if (Test-Path (Join-Path $WorkerDir "pyproject.toml")) {
        if (-not (Test-Path $WorkerPy)) {
            Push-Location $WorkerDir
            uv sync --python 3.12 --locked | Out-Null
            Pop-Location
        }
        if (Test-Path $WorkerPy) {
            foreach ($WorkerSpec in @(
                @{ Name = "worker"; StaffVoice = "0"; Label = "phone-agent worker" },
                @{ Name = "staff-worker"; StaffVoice = "1"; Label = "staff voice worker" }
            )) {
                $WOut = Join-Path $Runtime "$($WorkerSpec.Name).log"
                $WErr = Join-Path $Runtime "$($WorkerSpec.Name).err.log"
                $PrevStaffVoice = $env:ARBIO_STAFF_VOICE_WORKER
                $env:ARBIO_STAFF_VOICE_WORKER = $WorkerSpec.StaffVoice
                $WProc = Start-Process -FilePath $WorkerPy -ArgumentList @("-m", "phone_agent.worker", "start", "--drain-timeout", "0") -WorkingDirectory $WorkerDir -RedirectStandardOutput $WOut -RedirectStandardError $WErr -WindowStyle Hidden -PassThru
                if ($null -eq $PrevStaffVoice) { Remove-Item Env:ARBIO_STAFF_VOICE_WORKER -ErrorAction SilentlyContinue } else { $env:ARBIO_STAFF_VOICE_WORKER = $PrevStaffVoice }
                Set-Content -Path (Join-Path $Runtime "$($WorkerSpec.Name).pid") -Value $WProc.Id
                for ($w = 0; $w -lt 40; $w++) {
                    if ($WProc.HasExited) { break }
                    if ((Test-Path $WErr) -and (Select-String -Path $WErr -Pattern "registered worker" -Quiet -ErrorAction SilentlyContinue)) {
                        Write-Output "Started LiveKit $($WorkerSpec.Label) (PID $($WProc.Id))."
                        break
                    }
                    if ((Test-Path $WOut) -and (Select-String -Path $WOut -Pattern "registered worker" -Quiet -ErrorAction SilentlyContinue)) {
                        Write-Output "Started LiveKit $($WorkerSpec.Label) (PID $($WProc.Id))."
                        break
                    }
                    Start-Sleep -Milliseconds 250
                }
            }
        }
    }
} else {
    $ViteArgs += @("--mode", "fixtures")
}
Start-ServiceProc "web" (Join-Path $Root "web") "node" $ViteArgs "$WebUrl/"

Set-Content -Path $ModeFile -Value $Mode
Write-Output "Running in $Mode mode. Home: $WebUrl/   Staff Map: $WebUrl/map   Guest: $WebUrl/help"
Write-Output "Logs: $Runtime"
Open-SessionBrowsers $Mode $PyExe
