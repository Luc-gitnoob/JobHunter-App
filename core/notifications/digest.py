"""Per-user daily digest notifications (Telegram Bot API & SMTP Email).

Always uses each user's own BYOK credentials — zero shared host tokens.
"""

from email.message import EmailMessage
import smtplib
from typing import Any

import httpx


def format_digest_text(user_name: str, matches: list[dict[str, Any]], app_name: str = "JobHunter") -> str:
    if not matches:
        return f"{app_name}: No new matching roles for {user_name} today."
    lines = [f"{app_name} Daily Matches for {user_name} ({len(matches)} new):"]
    for m in matches[:15]:
        score = int(round(m.get("match_score", 0)))
        lines.append(f"\n• [{score}/100] {m['company']} — {m['title']}")
        if m.get("location"):
            lines.append(f"  Location: {m['location']}")
        lines.append(f"  Link: {m['apply_url']}")
    if len(matches) > 15:
        lines.append(f"\n...and {len(matches) - 15} more on your dashboard.")
    return "\n".join(lines)


def send_telegram_digest(bot_token: str, chat_id: str, text: str) -> bool:
    if not bot_token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        resp = httpx.post(
            url,
            json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            timeout=15.0,
        )
        return resp.status_code == 200
    except Exception:
        return False


def send_email_digest(
    smtp_host: str,
    smtp_port: int,
    sender_email: str,
    app_password: str,
    to_email: str,
    subject: str,
    body: str,
) -> bool:
    if not (smtp_host and sender_email and app_password and to_email):
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender_email
    msg["To"] = to_email
    msg.set_content(body)
    try:
        with smtplib.SMTP(smtp_host, int(smtp_port), timeout=15) as server:
            server.starttls()
            server.login(sender_email, app_password)
            server.send_message(msg)
        return True
    except Exception:
        return False
