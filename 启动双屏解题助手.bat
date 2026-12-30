@echo off
chcp 65001 >nul
set "SCRIPT=%~dp0app.py"
set "PYTHONUTF8=1"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%SCRIPT%" %*
    exit /b 0
)

where pyw >nul 2>&1
if %errorlevel%==0 (
    start "" pyw -3 "%SCRIPT%" %*
    exit /b 0
)

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw "%SCRIPT%" %*
    exit /b 0
)

echo [ERROR] Python 3 ^(pythonw / pyw^) not found. Please install Python 3.10+ or create .venv.
pause
exit /b 1
