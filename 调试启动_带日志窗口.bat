@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"

if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "app.py" %*
) else (
    where py >nul 2>&1
    if %errorlevel%==0 (
        py -3 "app.py" %*
    ) else (
        python "app.py" %*
    )
)

if errorlevel 1 (
    echo.
    echo [错误] 程序异常退出，请查看上方日志信息。
    pause
)
