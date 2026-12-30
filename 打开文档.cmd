@echo off
setlocal
cd /d "%~dp0"

set "URL=http://127.0.0.1:8010/"
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "VENV_DOCS_PY=%~dp0.venv-docs\Scripts\python.exe"

if exist "%VENV_PY%" (
  set "PY=%VENV_PY%"
) else if exist "%VENV_DOCS_PY%" (
  set "PY=%VENV_DOCS_PY%"
) else (
  where py >nul 2>nul
  if not errorlevel 1 (
    set "PY=py"
  ) else (
    where python >nul 2>nul
    if errorlevel 1 (
      echo Python was not found. Install Python 3.12+ first.
      pause
      exit /b 1
    )
    set "PY=python"
  )
)

if not exist "%~dp0site\index.html" (
  echo Building documentation site into site\ ...
  "%PY%" -m mkdocs build --strict
  if errorlevel 1 (
    echo Failed to build documentation site. Ensure dependencies are installed:
    echo   "%PY%" -m pip install -r requirements-docs.txt
    pause
    exit /b 1
  )
)

rem Reuse an already running docs server, if it is responding.
curl.exe --silent --fail --max-time 1 --output NUL "%URL%" >nul 2>nul
if not errorlevel 1 goto open

start "CLB Docs Server" "%PY%" -m http.server 8010 --bind 127.0.0.1 --directory "site"

set /a tries=0
:wait
timeout /t 1 /nobreak >nul
curl.exe --silent --fail --max-time 1 --output NUL "%URL%" >nul 2>nul
if not errorlevel 1 goto open
set /a tries+=1
if %tries% LSS 30 goto wait

echo The documentation server did not start on %URL%.
echo Check whether port 8010 is already used by another program, then retry.
pause
exit /b 1

:open
start "" "%URL%"
exit /b 0
