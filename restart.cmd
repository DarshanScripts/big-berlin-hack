@echo off
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\arbio-local.ps1" -Operation restart -Flag "%~1" -ExtraFlag "%~2"
exit /b %ERRORLEVEL%
