"""AI Consultation engine using each user's BYOK Gemini key.

Uses gemini-3.8-flash first (better nuance for a 5-10 turn one-time chat)
with automatic retry & fallback to gemini-3.5-flash-lite (best free-tier reliability).
"""

import json
import re
from typing import Optional

from google import genai
from google.genai import types
from pypdf import PdfReader

from app.config import CONSULT_FALLBACK_MODEL, CONSULT_MODEL

CONSULT_MODELS = list(dict.fromkeys([CONSULT_MODEL, CONSULT_FALLBACK_MODEL]))

SYSTEM_PROMPT = """You are JobHunter's friendly career onboarding consultant.
Your goal is to have a concise, natural conversation (one or two questions at a time)
to understand the user's background and job-search goals so you can build their profile.

Gather (skip anything already clear from their resume or earlier replies):
1. Current role, company, main skills, and total years of full-time experience (start month/year YYYY-MM)
2. Education / degree
3. Target job titles, seniority ceiling (max YOE), and target locations (or Remote)
4. Minimum compensation expectation (with currency/unit, e.g. 15 LPA or $110k)
5. Hard dealbreakers (e.g. staffing agencies, IT services, internships, on-site) and preferred company types
6. A short 1-sentence outreach intro they'd be happy sending to a referral contact

When you have enough information to build a solid profile (usually after 3–5 user replies,
or sooner if they uploaded a resume and answered the key targets), set ready_to_save=true
and populate extracted_profile accurately. Do NOT invent numbers or experience.

Respond with VALID JSON ONLY:
{
  "reply": "Your friendly next message to the user (concise, plain English)",
  "ready_to_save": false,
  "extracted_profile": {
    "current_role": "",
    "current_company": "",
    "career_start_date": "",
    "degree": "",
    "core_skills": [],
    "highlights": [],
    "outreach_intro": "",
    "target_roles": [],
    "target_locations": [],
    "max_yoe": 2,
    "min_compensation": "",
    "preferred_company_types": [],
    "dealbreakers": []
  }
}"""


def extract_resume_text(pdf_path: str, max_chars: int = 8000) -> str:
    reader = PdfReader(pdf_path)
    parts = []
    for page in reader.pages[:4]:
        txt = page.extract_text() or ""
        if txt.strip():
            parts.append(txt.strip())
    return "\n\n".join(parts)[:max_chars]


def _extract_json(text: str) -> dict:
    cleaned = re.sub(r"```(?:json)?\s*", "", text).strip().rstrip("`").strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1:
        return json.loads(cleaned[start : end + 1])
    return json.loads(cleaned)


def run_consultation_turn(
    api_key: str,
    history: list[dict],
    user_message: str,
    resume_text: str = "",
) -> dict:
    """Run one turn of the AI consultation using the user's own Gemini API key."""
    convo_lines = []
    if resume_text:
        convo_lines.append(f"## Uploaded Resume Text (reference only)\n{resume_text[:6000]}\n")
    convo_lines.append("## Conversation So Far")
    for msg in history[-14:]:
        role = "User" if msg.get("role") == "user" else "Consultant"
        convo_lines.append(f"{role}: {msg.get('content', '')}")
    convo_lines.append(f"User: {user_message}")

    prompt = "\n".join(convo_lines)
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=20000))

    last_err: Optional[Exception] = None
    for model_name in CONSULT_MODELS:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=0.3,
                    response_mime_type="application/json",
                ),
            )
            data = _extract_json(resp.text)
            data["model_used"] = model_name
            return data
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(f"All consultation models failed: {last_err}")
