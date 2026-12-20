"""Local Auto-LinkedIn companion runner.

Reads runner_config.json (downloaded from the web app Setup page),
pulls the user's matched job queue from /api/runner/queue,
runs Playwright outreach locally on the user's own IP & browser session,
and posts results back to /api/runner/report.
"""

import asyncio
import json
from pathlib import Path
import sys

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.outreach.message_templates import (
    generate_followup_bump,
    generate_linkedin_message,
    is_recruiter_headline,
)
from runner.linkedin_browser import LinkedInBrowser

CONFIG_FILE = Path(__file__).resolve().parent / "runner_config.json"


def load_runner_config() -> dict:
    if not CONFIG_FILE.exists():
        print("Missing runner_config.json!")
        print("Open your JobHunter web dashboard -> Setup -> Download runner_config.json")
        print(f"and place it next to this script at: {CONFIG_FILE}")
        sys.exit(1)
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


async def run_async() -> None:
    cfg = load_runner_config()
    server_url = cfg["server_url"].rstrip("/")
    headers = {"Authorization": f"Bearer {cfg['runner_token']}"}

    print(f"Connecting to {server_url} as {cfg.get('user_email', 'user')}...")
    try:
        print("Checking for new job matches...")
        ref = httpx.post(f"{server_url}/api/runner/refresh", headers=headers, timeout=120)
        if ref.status_code == 200:
            rdata = ref.json()
            print(f"Sync complete: {rdata.get('new_jobs_ingested', 0)} new pool jobs, {rdata.get('new_matches', 0)} new matches.")
    except Exception as e:
        print(f"Job refresh skipped ({e}); continuing with existing queue...")

    resp = httpx.get(f"{server_url}/api/runner/queue", headers=headers, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    if not data.get("enabled"):
        print("Auto-LinkedIn Outreach is currently disabled in your Setup page.")
        return

    jobs = data.get("jobs", [])
    settings = data.get("settings", {})
    unresponsive_urls = set(data.get("unresponsive_urls", []))
    if not jobs:
        print("Nothing to process today.")
        return

    browser = LinkedInBrowser(
        candidate_name=settings.get("candidate_name", "Candidate"),
        daily_message_limit=int(settings.get("daily_message_limit", 30)),
        daily_connection_limit=int(settings.get("daily_connection_limit", 30)),
    )
    events: list[dict] = []
    unread_threads: list[dict] = []
    await browser.start()
    try:
        if not await browser.ensure_logged_in():
            print("LinkedIn login incomplete. Exiting.")
            return

        for job in jobs:
            if (
                browser.messages_sent_today >= browser.daily_message_limit
                or browser.connections_sent_today >= browser.daily_connection_limit
            ):
                print("Daily outreach cap reached. Stopping cleanly to preserve remaining jobs.")
                break

            company = job["company"]
            is_day2_followup = bool(job.get("is_day2_followup"))
            already_urls = set(job.get("already_messaged_urls", []))
            label = "Day 2 Follow-up" if is_day2_followup else "Day 1/2 Outreach"
            print(f"\n[{label}] [{company}] {job['title']}")
            people = await browser.search_company_people(company, degree="1st", limit=3)
            sent_any = False
            for person in people:
                url = person["profile_url"]
                if url in unresponsive_urls:
                    continue
                if is_day2_followup and url not in already_urls:
                    continue
                if not is_day2_followup and url in already_urls:
                    continue
                first_name = person["name"].split()[0]
                is_recruiter = is_recruiter_headline(person.get("headline", ""))
                msg = generate_linkedin_message(
                    first_name=first_name,
                    company=company,
                    job_title=job["title"],
                    apply_url=job["apply_url"],
                    resume_url=settings.get("resume_url", ""),
                    outreach_intro=settings.get("outreach_intro", ""),
                    is_warm=False,
                    is_recruiter=is_recruiter,
                    variation_seed=hash(f"{url}:{job['job_id']}"),
                )
                warm_msg = generate_linkedin_message(
                    first_name=first_name,
                    company=company,
                    job_title=job["title"],
                    apply_url=job["apply_url"],
                    resume_url=settings.get("resume_url", ""),
                    outreach_intro=settings.get("outreach_intro", ""),
                    is_warm=True,
                    is_recruiter=is_recruiter,
                    variation_seed=hash(f"{url}:{job['job_id']}"),
                )
                followup_msg = (
                    generate_followup_bump(
                        first_name=first_name,
                        company=company,
                        job_title=job["title"],
                        is_recruiter=is_recruiter,
                        variation_seed=hash(f"{url}:{job['job_id']}"),
                    )
                    if is_day2_followup
                    else None
                )
                status = await browser.send_message(
                    url,
                    msg,
                    warm_message=warm_msg,
                    followup_message=followup_msg,
                    expected_company=company,
                )
                if status == "cap_reached":
                    break
                if status == "left_company":
                    events.append({
                        "job_id": job["job_id"],
                        "company_name": company,
                        "target_name": person["name"],
                        "target_url": url,
                        "action_type": "referral_message",
                        "status": "skipped",
                        "details": "left_company",
                    })
                    continue
                details = (
                    "followup_bump" if status == "sent_followup"
                    else ("replied_in_prior_chat" if status == "sent_warm" else "")
                )
                events.append({
                    "job_id": job["job_id"],
                    "company_name": company,
                    "target_name": person["name"],
                    "target_url": url,
                    "action_type": "referral_message",
                    "status": "sent" if status in ("sent", "sent_warm", "sent_followup") else status,
                    "details": details,
                })
                if status in ("sent", "sent_warm", "sent_followup"):
                    sent_any = True

            if not sent_any and not is_day2_followup:
                second = await browser.search_company_people(company, degree="2nd", limit=5)
                for person in second:
                    if person["profile_url"] in unresponsive_urls:
                        continue
                    status = await browser.send_connection_request(person["profile_url"])
                    if status == "cap_reached":
                        break
                    events.append({
                        "job_id": job["job_id"],
                        "company_name": company,
                        "target_name": person["name"],
                        "target_url": person["profile_url"],
                        "action_type": "connect_request",
                        "status": status,
                    })
        unread_threads = await browser.check_inbox_for_unread()
    finally:
        await browser.close()

    if events or unread_threads:
        rep = httpx.post(
            f"{server_url}/api/runner/report",
            headers=headers,
            json={"events": events, "unread_threads": unread_threads},
            timeout=30,
        )
        rep.raise_for_status()
        print(f"\nSynced {len(events)} outreach event(s) and {len(unread_threads)} unread thread(s) back to dashboard!")


def main() -> None:
    asyncio.run(run_async())


if __name__ == "__main__":
    main()
