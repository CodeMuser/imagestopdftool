@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0"

echo ========================================================
echo   Image to PDF Studio v1.1 - Local Launcher (Windows)
echo ========================================================

:: Detect Python
where python >nul 2>&1
if %errorlevel%==0 (
    set "PY_CMD=python"
) else (
    where py >nul 2>&1
    if %errorlevel%==0 (
        set "PY_CMD=py -3"
    ) else (
        echo [ERROR] Python 3 was not found in PATH.
        echo Please install Python 3.9+ from https://www.python.org/downloads/
        echo and check "Add Python to PATH" during installation.
        pause
        exit /b 1
    )
)

:: Create virtual environment on first run
if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating local virtual environment ^(.venv^)...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
    echo [2/2] Installing dependencies ^(FastAPI, Uvicorn, Pillow^)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
    echo.
)

echo Starting local web server and opening browser...
echo Close this window or press CTRL+C to stop the app.
echo.
".venv\Scripts\python.exe" app.py --open

if errorlevel 1 (
    echo.
    echo [ERROR] The server exited unexpectedly.
    pause
)
endlocal
