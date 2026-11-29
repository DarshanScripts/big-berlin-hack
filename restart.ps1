$ErrorActionPreference = "Stop"
$Flag = if ($args.Count -ge 1) { [string]$args[0] } else { "" }
$ExtraFlag = if ($args.Count -ge 2) { [string]$args[1] } else { "" }
& (Join-Path $PSScriptRoot "scripts\arbio-local.ps1") -Operation restart -Flag $Flag -ExtraFlag $ExtraFlag
exit $LASTEXITCODE
