param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet("start", "stop", "restart")]
    [string]$Operation,
    [Parameter(Position = 1)]
    [string]$Flag = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root "var\arbio-local"
$WebUrl = "http://127.0.0.1:5173"
$ApiUrl = "http://127.0.0.1:8000"

New-Item -ItemType Directory -Force -Path $Runtime | Out-Null

$Mode = ""
if ($Flag -eq "--live") { $Mode = "live" }
elseif ($Flag -eq "--fixtures") { $Mode = "fixtures" }
elseif ($Flag -ne "") {
    Write-Error "Usage: start.cmd [--live|--fixtures]"
    exit 1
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
if ($Mode -eq "live") {
    $env:APP_ORIGIN = if ($env:APP_ORIGIN) { $env:APP_ORIGIN } else { $WebUrl }
    $PyExe = Join-Path $Root "server\.venv\Scripts\python.exe"
    Start-ServiceProc "api" (Join-Path $Root "server") $PyExe @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000") "$ApiUrl/openapi.json"
} else {
    $ViteArgs += @("--mode", "fixtures")
}
Start-ServiceProc "web" (Join-Path $Root "web") "node" $ViteArgs "$WebUrl/"

Set-Content -Path $ModeFile -Value $Mode
Write-Output "Running in $Mode mode. Guest: $WebUrl/   Staff: $WebUrl/ops"
Write-Output "Logs: $Runtime"
