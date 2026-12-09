@echo off
setlocal
chcp 65001 >nul
title KaTip - Tek Tikla Kurulum
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"

echo ============================================================
echo   KaTip - Lokal ve Tasinabilir Toplanti Asistani Kurulumu
echo   (Yonetici izni gerektirmez, tum dosyalar bu klasore kurulur)
echo ============================================================
echo.

:: 1. Tasinabilir Python 3.12.10 (embeddable) kurulumu
if not exist "python\python.exe" (
  echo [1/4] Tasinabilir Python 3.12.10 indiriliyor...
  mkdir "python" 2>nul
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' -OutFile 'python\py.zip'; Expand-Archive -Path 'python\py.zip' -DestinationPath 'python' -Force; Remove-Item 'python\py.zip' -Force"
  if errorlevel 1 (
    echo [HATA] Python indirilemedi. Internet baglantinizi kontrol edin.
    pause
    exit /b 1
  )
  :: python312._pth dosyasinda import site ve ust klasor (..) erisimini ac
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$p = 'python\python312._pth'; $c = Get-Content $p -Raw; $c = $c -replace '#import site','import site'; if ($c -notmatch '(?m)^\.\.$') { $c = \"python312.zip`r`n.`r`n..`r`nLib\site-packages`r`n`r`nimport site`r`n\" }; Set-Content -Path $p -Value $c -Encoding ASCII"
  echo [1/4] pip kuruluyor...
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile 'python\get-pip.py'"
  "python\python.exe" "python\get-pip.py" --no-warn-script-location
  del /q "python\get-pip.py" 2>nul
) else (
  echo [OK] Tasinabilir Python zaten kurulu.
)

:: 2. Python paketleri (requirements.txt)
echo.
echo [2/4] Python kutuphaneleri kuruluyor (requirements.txt)...
"python\python.exe" -m pip install --upgrade pip --no-warn-script-location >nul 2>&1
"python\python.exe" -m pip install -r requirements.txt --no-warn-script-location
if errorlevel 1 (
  echo [HATA] Python paketleri kurulamadi.
  pause
  exit /b 1
)

:: 3. Cevrimdisi modeller ve DuckDB FTS eklentisi
echo.
echo [3/4] Cevrimdisi STT/Konusmaci modelleri ve DuckDB FTS kontrol ediliyor...
set "HF_HUB_OFFLINE=0"
"python\python.exe" "scripts\setup_assets.py"
if errorlevel 1 (
  echo [UYARI] Bazi modeller indirilemedi; uygulamayi yine de Teams RTT ve hazir metin ile kullanabilirsiniz.
)

:: 4. Masaustu / Klasor Kisayolu (KaTip.lnk)
echo.
echo [4/4] KaTip.lnk kisayolu olusturuluyor...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut((Join-Path (Get-Location) 'KaTip.lnk')); $s.TargetPath = (Join-Path (Get-Location) 'python\pythonw.exe'); $s.Arguments = '-m app.launcher --tray'; $s.WorkingDirectory = (Get-Location).Path; $s.IconLocation = (Join-Path (Get-Location) 'app\static\katip.ico') + ',0'; $s.Description = 'KaTip - Lokal Toplanti Asistani'; $s.Save()"

echo.
echo ============================================================
echo   Kurulum tamamlandi!
echo   Uygulamayi baslatmak icin KaTip.lnk veya start.bat dosyasina
echo   cift tiklayabilirsiniz.
echo ============================================================
pause
endlocal
