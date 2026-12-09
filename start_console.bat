@echo off
setlocal
chcp 65001 >nul
title KaTip (Konsol Modu)
cd /d "%~dp0"
set "HF_HUB_OFFLINE=1"
set "HF_HUB_DISABLE_TELEMETRY=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
"python\python.exe" -m app.launcher --console %*
if errorlevel 1 pause
endlocal
