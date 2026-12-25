#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo "========================================="
echo "  JobHunter Outreach Runner (macOS)"
echo "========================================="
echo ""

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is not installed."
  echo "Install it from https://www.python.org/downloads/macos/ and run this file again."
  read -r -p "Press Enter to close..." _
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "First-time setup: installing dependencies (this takes ~1-2 minutes)..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
  .venv/bin/python -m playwright install chromium
fi

echo ""
echo "Starting outreach runner..."
.venv/bin/python run_outreach.py

echo ""
read -r -p "Done. Press Enter to close..." _
