@echo off
setlocal
cd /d "%~dp0"
if not defined PORTAL_PORT set "PORTAL_PORT=8014"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto failed
)
fc /b requirements.txt ".venv\portal-requirements.txt" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip --disable-pip-version-check install -q -r requirements.txt
    if errorlevel 1 goto failed
    copy /y requirements.txt ".venv\portal-requirements.txt" >nul
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" manage.py demo --if-empty
if errorlevel 1 goto failed
echo Oqu Portal: http://127.0.0.1:%PORTAL_PORT%
set "PORTAL_LOCAL_DEMO=1"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port "%PORTAL_PORT%" --no-proxy-headers --reload --reload-dir app
if errorlevel 1 goto failed
exit /b 0

:failed
echo The portal could not start. Check the error above.
pause
exit /b 1
