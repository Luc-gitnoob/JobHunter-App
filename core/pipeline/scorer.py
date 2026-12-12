"""Dynamic, profile-driven LLM job scorer using each user's BYOK Gemini key.

Defaults to gemini-3.5-flash-lite for fast, high-quota free-tier bulk scoring.
Falls back cleanly to rule-based scoring when a user has no API key (No-Key Mode).
"""

import json
import os
import re
from typing import Any

from google import genai
from google.genai import types

DEFAULT_SCORING_MODEL = os.getenv("SCORING_MODEL", "gemini-3.5-flash-lite")


def _extract_json(text: str) -> dict:
    cleaned = re.sub(r"```(?:json)?\s*", "", text).strip().rstrip("`").strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1:
        return json.loads(cleaned[start : end + 1])
    return json.loads(cleaned)


def rule_based_score(profile: Any, job: Any) -> tuple[float, str]:
    """Zero-API-key fallback filter/scorer based purely on UserProfile fields."""
    title_l = (job.title or "").lower()
    loc_l = (job.location or "").lower()
    desc_l = (job.description or "").lower()
    combined = f"{title_l} {desc_l}"

    for bad in (profile.dealbreakers or []):
        tok = str(bad).strip().lower()
        if tok and tok in f"{(job.company_name or '').lower()} {title_l}":
            return 10.0, f"Matched dealbreaker: {bad}"

    score = 50.0
    reasons = []

    target_roles = [str(r).strip().lower() for r in (profile.target_roles or []) if str(r).strip()]
    if target_roles and any(r in title_l for r in target_roles):
        score += 20.0
        reasons.append("title matches target role")

    target_locs = [str(l).strip().lower() for l in (profile.target_locations or []) if str(l).strip()]
    if target_locs and any(l in loc_l for l in target_locs):
        score += 10.0
        reasons.append("location match")

    skills = [str(s).strip().lower() for s in (profile.core_skills or []) if str(s).strip()]
    hits = [s for s in skills if s in combined]
    if hits:
        score += min(20.0, len(hits) * 4.0)
        reasons.append(f"skills: {', '.join(hits[:4])}")

    return min(100.0, score), "; ".join(reasons) or "rule-based baseline match"


def score_job_for_user(api_key: str | None, profile: Any, job: Any, model: str = DEFAULT_SCORING_MODEL) -> tuple[float, str]:
    """Score a job for a specific user. Uses Gemini BYOK key if available, else rule-based."""
    if not api_key:
        return rule_based_score(profile, job)

    prompt = f"""Evaluate how well this job matches the candidate profile.

## Candidate
- Current Role: {profile.current_role} at {profile.current_company} (start: {profile.career_start_date})
- Degree: {profile.degree}
- Skills: {', '.join(profile.core_skills or [])}
- Target Roles: {', '.join(profile.target_roles or [])}
- Target Locations: {', '.join(profile.target_locations or [])}
- Max Years of Experience: {profile.max_yoe}
- Min Compensation: {profile.min_compensation}
- Preferred Company Types: {', '.join(profile.preferred_company_types or [])}
- Dealbreakers: {', '.join(profile.dealbreakers or [])}

## Job
- Company: {job.company_name}
- Title: {job.title}
- Location: {job.location}
- Description: {(job.description or '')[:2500]}

Respond with VALID JSON ONLY:
{{"match_score": 0, "reason": "short 1-sentence reason"}}"""

    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=30000))
    resp = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
        ),
    )
    data = _extract_json(resp.text)
    return float(data.get("match_score", 0)), str(data.get("reason", ""))[:400]
