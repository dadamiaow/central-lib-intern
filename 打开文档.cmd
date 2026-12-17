@echo off
setlocal
cd /d "%~dp0"

netstat -ano | findstr /C:"127.0.0.1:8010 " >nul
if errorlevel 1 (
  where py >nul 2>nul
  if not errorlevel 1 (
    start "CLB Docs Server" py -m http.server 8010 --bind 127.0.0.1 --directory "site"
  ) else (
    where python >nul 2>nul
    if not errorlevel 1 (
      start "CLB Docs Server" python -m http.server 8010 --bind 127.0.0.1 --directory "site"
    ) else (
      echo Python was not found. Install Python 3.12+ first.
      pause
      exit /b 1
    )
  )
  timeout /t 2 /nobreak >nul
)

start "" "http://127.0.0.1:8010/"
