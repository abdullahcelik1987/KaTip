@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "HF_HUB_OFFLINE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
if exist "python\pythonw.exe" (
  start "" "python\pythonw.exe" -m app.launcher --tray %*
  exit /b 0
)
if not exist "python\python.exe" (
  echo [HATA] python\python.exe bulunamadi. Klasor yapisini kontrol edin.
  pause
  exit /b 1
)
"python\python.exe" -m app.launcher --console %*
if errorlevel 1 pause
endlocal
