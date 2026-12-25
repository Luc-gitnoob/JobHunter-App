@echo off
title JobHunter Outreach Runner
cd /d "%~dp0"

echo =========================================
echo   JobHunter Outreach Runner (Windows)
echo =========================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo Python 3 is not installed or not in PATH.
    echo Install it from https://www.python.org/downloads/ (check "Add Python to PATH") and run this file again.
    pause
    exit /b 1
)

if not exist ".venv" (
    echo First-time setup: installing dependencies (this takes ~1-2 minutes)...
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    .venv\Scripts\python.exe -m playwright install chromium
)

echo.
echo Starting outreach runner...
.venv\Scripts\python.exe run_outreach.py

echo.
pause
