$ErrorActionPreference = "Stop"
& (Join-Path $PSScriptRoot "scripts\arbio-local.ps1") -Operation stop
exit $LASTEXITCODE
