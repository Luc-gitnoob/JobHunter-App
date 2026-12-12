"""Local Auto-LinkedIn companion runner.

Reads runner_config.json (downloaded from the web app Setup page),
pulls the user's matched job queue from /api/runner/queue,
runs Playwright outreach locally on the user's own IP & browser session,
and posts results back to /api/runner/report.
"""

import json
from pathlib import Path
import sys

import httpx

CONFIG_FILE = Path(__file__).resolve().parent / "runner_config.json"


def load_runner_config() -> dict:
    if not CONFIG_FILE.exists():
        print("Missing runner_config.json!")
        print("Open your JobHunter web dashboard -> Setup -> Download runner_config.json")
        print(f"and place it next to this script at: {CONFIG_FILE}")
        sys.exit(1)
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def main() -> None:
    cfg = load_runner_config()
    server_url = cfg["server_url"].rstrip("/")
    headers = {"Authorization": f"Bearer {cfg['runner_token']}"}

    print(f"Connecting to {server_url} as {cfg.get('user_email', 'user')}...")
    resp = httpx.get(f"{server_url}/api/runner/queue", headers=headers, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    if not data.get("enabled"):
        print("Auto-LinkedIn Outreach is currently disabled in your Setup page.")
        return

    jobs = data.get("jobs", [])
    settings = data.get("settings", {})
    print(f"Pulled {len(jobs)} queued job(s) | DM cap: {settings.get('daily_message_limit')} | Connect cap: {settings.get('daily_connection_limit')}")
    if not jobs:
        print("Nothing to process today.")
        return

    # Phase 2 will plug in the generalized Playwright linkedin_browser module here
    # and POST outreach events to f"{server_url}/api/runner/report".
    print("Runner paired successfully! Playwright outreach engine wiring is next (Phase 2).")


if __name__ == "__main__":
    main()
