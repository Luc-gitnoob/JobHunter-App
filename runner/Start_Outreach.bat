@echo off
title JobHunter Outreach Runner
cd /d "%~dp0"

if not exist ".venv" (
    echo Setting up JobHunter runner for the first time...
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    .venv\Scripts\python.exe -m playwright install chromium
)

.venv\Scripts\python.exe run_outreach.py
pause
