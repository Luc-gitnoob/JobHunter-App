"""Lightweight, zero-auth shared ATS poller (Greenhouse, Lever, Ashby).

Scrapes public JSON job boards once centrally for all users in JobHunter-App.
"""

from pathlib import Path
from typing import Any

import httpx
import yaml

DEFAULT_COMPANIES_FILE = Path(__file__).resolve().parent.parent / "companies.yaml"


def load_companies(path: Path = DEFAULT_COMPANIES_FILE) -> dict[str, list[dict]]:
    if not path.exists():
        return {"greenhouse": [], "lever": [], "ashby": []}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {
        "greenhouse": list(data.get("greenhouse") or []),
        "lever": list(data.get("lever") or []),
        "ashby": list(data.get("ashby") or []),
    }


def fetch_greenhouse_jobs(client: httpx.Client, name: str, token: str) -> list[dict[str, Any]]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    resp = client.get(url)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        loc = (item.get("location") or {}).get("name", "")
        jobs.append({
            "source": "greenhouse",
            "external_id": f"{token}:{item.get('id')}",
            "company_name": name,
            "title": str(item.get("title") or "").strip(),
            "location": str(loc).strip(),
            "apply_url": str(item.get("absolute_url") or "").strip(),
            "description": str(item.get("content") or "")[:6000],
        })
    return [j for j in jobs if j["title"] and j["apply_url"]]


def fetch_lever_jobs(client: httpx.Client, name: str, token: str) -> list[dict[str, Any]]:
    url = f"https://api.lever.co/v0/postings/{token}?mode=json"
    resp = client.get(url)
    resp.raise_for_status()
    jobs = []
    for item in resp.json():
        if not isinstance(item, dict):
            continue
        cats = item.get("categories") or {}
        jobs.append({
            "source": "lever",
            "external_id": f"{token}:{item.get('id')}",
            "company_name": name,
            "title": str(item.get("text") or "").strip(),
            "location": str(cats.get("location") or "").strip(),
            "apply_url": str(item.get("hostedUrl") or "").strip(),
            "description": str(item.get("descriptionPlain") or "")[:6000],
        })
    return [j for j in jobs if j["title"] and j["apply_url"]]


def fetch_ashby_jobs(client: httpx.Client, name: str, token: str) -> list[dict[str, Any]]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{token}"
    resp = client.get(url)
    resp.raise_for_status()
    jobs = []
    for item in resp.json().get("jobs", []):
        jobs.append({
            "source": "ashby",
            "external_id": f"{token}:{item.get('id')}",
            "company_name": name,
            "title": str(item.get("title") or "").strip(),
            "location": str(item.get("location") or "").strip(),
            "apply_url": str(item.get("jobUrl") or "").strip(),
            "description": str(item.get("descriptionPlain") or "")[:6000],
        })
    return [j for j in jobs if j["title"] and j["apply_url"]]


def poll_all_ats(timeout: float = 15.0) -> tuple[list[dict[str, Any]], list[str]]:
    """Poll all configured ATS boards once and return (jobs, errors)."""
    cfg = load_companies()
    all_jobs: list[dict[str, Any]] = []
    errors: list[str] = []

    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        for provider, fetcher in (
            ("greenhouse", fetch_greenhouse_jobs),
            ("lever", fetch_lever_jobs),
            ("ashby", fetch_ashby_jobs),
        ):
            for entry in cfg.get(provider, []):
                name = entry.get("name", entry.get("token", "Unknown"))
                token = entry.get("token", "")
                if not token:
                    continue
                try:
                    all_jobs.extend(fetcher(client, name, token))
                except Exception as e:
                    errors.append(f"{provider}/{token}: {str(e)[:120]}")
    return all_jobs, errors
