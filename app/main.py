"""FastAPI web app for JobHunter-App (invite-only friends & family edition)."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import io
import json
import logging
from pathlib import Path
from typing import Optional
import zipfile

import httpx

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from app.config import APP_NAME, BASE_DIR, CRON_SECRET, INVITE_CODE, SCORING_MODEL, SECRET_KEY, UPLOADS_DIR
from app.consult import extract_resume_text, run_consultation_turn
from core.ingestion.ats_poller import poll_all_ats
from core.notifications.digest import format_digest_text, send_email_digest, send_telegram_digest
from core.pipeline.scorer import score_job_for_user
from app.models import (
    Job,
    LinkedInConnection,
    OutreachEvent,
    SessionLocal,
    User,
    UserIntegration,
    UserJobMatch,
    UserProfile,
    get_db,
    init_db,
)
from app.security import (
    decrypt_secret,
    encrypt_secret,
    generate_runner_token,
    hash_password,
    verify_password,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title=APP_NAME, lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, same_site="lax")


def _get_current_user(request: Request, db: Session = Depends(get_db)) -> Optional[User]:
    uid = request.session.get("user_id")
    if not uid:
        return None
    return db.query(User).filter(User.id == uid).first()


def _require_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = _get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def _get_runner_user(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing runner token")
    token = authorization.removeprefix("Bearer ").strip()
    user = db.query(User).filter(User.runner_token == token).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid runner token")
    return user


@app.get("/health")
def health():
    return {"status": "ok", "app": APP_NAME}


@app.get("/", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db)):
    user = _get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    return RedirectResponse("/dashboard", status_code=302)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request, "auth.html", {"app_name": APP_NAME, "mode": "login", "error": None})


@app.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.email == email.strip().lower()).first()
    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request,
            "auth.html",
            {"app_name": APP_NAME, "mode": "login", "error": "Invalid email or password."},
            status_code=400,
        )
    request.session["user_id"] = user.id
    return RedirectResponse("/dashboard", status_code=302)


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    return templates.TemplateResponse(request, "auth.html", {"app_name": APP_NAME, "mode": "register", "error": None})


@app.post("/register", response_class=HTMLResponse)
def register_submit(
    request: Request,
    invite_code: str = Form(...),
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    if invite_code.strip() != INVITE_CODE:
        return templates.TemplateResponse(
            request,
            "auth.html",
            {"app_name": APP_NAME, "mode": "register", "error": "Invalid invite code."},
            status_code=403,
        )
    norm_email = email.strip().lower()
    if db.query(User).filter(User.email == norm_email).first():
        return templates.TemplateResponse(
            request,
            "auth.html",
            {"app_name": APP_NAME, "mode": "register", "error": "An account with that email already exists."},
            status_code=400,
        )
    user = User(
        email=norm_email,
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        runner_token=generate_runner_token(),
        is_admin=db.query(User).count() == 0,
    )
    db.add(user)
    db.flush()
    db.add(UserProfile(user_id=user.id))
    db.add(UserIntegration(user_id=user.id))
    db.commit()
    request.session["user_id"] = user.id
    return RedirectResponse("/setup", status_code=302)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=302)


@app.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, db: Session = Depends(get_db)):
    user = _get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    return templates.TemplateResponse(
        request,
        "setup.html",
        {
            "app_name": APP_NAME,
            "user": user,
            "profile": user.profile,
            "integration": user.integrations,
            "has_gemini": bool(user.integrations and user.integrations.gemini_api_key_enc),
            "has_telegram": bool(user.integrations and user.integrations.telegram_bot_token_enc),
            "has_smtp": bool(user.integrations and user.integrations.smtp_app_password_enc),
            "has_resume": bool(user.profile and user.profile.resume_text),
            "onboarding_completed": bool(user.profile and user.profile.onboarding_completed),
            "saved": request.query_params.get("saved") == "1",
            "step": 1,
        },
    )


@app.post("/setup")
def setup_save(
    request: Request,
    enable_scoring: Optional[str] = Form(None),
    enable_telegram: Optional[str] = Form(None),
    enable_email_outreach: Optional[str] = Form(None),
    enable_linkedin_outreach: Optional[str] = Form(None),
    enable_auto_audit: Optional[str] = Form(None),
    gemini_api_key: str = Form(""),
    telegram_bot_token: str = Form(""),
    telegram_chat_id: str = Form(""),
    smtp_email: str = Form(""),
    smtp_app_password: str = Form(""),
    resume_url: str = Form(""),
    daily_message_limit: int = Form(30),
    daily_connection_limit: int = Form(30),
    cooldown_days: int = Form(5),
    db: Session = Depends(get_db),
):
    user = _require_user(request, db)
    prof = user.profile
    integ = user.integrations

    prof.enable_scoring = bool(enable_scoring)
    prof.enable_telegram = bool(enable_telegram)
    prof.enable_email_outreach = bool(enable_email_outreach)
    prof.enable_linkedin_outreach = bool(enable_linkedin_outreach)
    prof.enable_auto_audit = bool(enable_auto_audit)
    prof.resume_url = resume_url.strip()
    prof.daily_message_limit = max(1, min(100, daily_message_limit))
    prof.daily_connection_limit = max(1, min(100, daily_connection_limit))
    prof.cooldown_days = max(1, min(60, cooldown_days))

    if gemini_api_key.strip():
        integ.gemini_api_key_enc = encrypt_secret(gemini_api_key.strip())
    if telegram_bot_token.strip():
        integ.telegram_bot_token_enc = encrypt_secret(telegram_bot_token.strip())
    if telegram_chat_id.strip():
        integ.telegram_chat_id = telegram_chat_id.strip()
    if smtp_email.strip():
        integ.smtp_email = smtp_email.strip()
    if smtp_app_password.strip():
        integ.smtp_app_password_enc = encrypt_secret(smtp_app_password.strip())

    db.commit()
    return RedirectResponse("/setup?saved=1", status_code=302)


class KeyTestRequest(BaseModel):
    api_key: str = ""


@app.post("/api/test-gemini")
def test_gemini_key(body: KeyTestRequest, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    key = body.api_key.strip() or decrypt_secret(user.integrations.gemini_api_key_enc)
    if not key:
        return JSONResponse({"ok": False, "error": "No Gemini API key entered."}, status_code=400)
    try:
        from google import genai

        client = genai.Client(api_key=key)
        client.models.list()
        return {"ok": True, "message": "Gemini key works!"}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:200]}, status_code=400)


def _public_base_url(request: Request) -> str:
    """Respect X-Forwarded-Proto/Host when running behind Render's reverse proxy."""
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    host = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    if proto and host:
        return f"{proto}://{host}".rstrip("/")
    return str(request.base_url).rstrip("/")


class TelegramTestRequest(BaseModel):
    bot_token: str = ""
    chat_id: str = ""


@app.post("/api/telegram/get-chat-id")
def telegram_get_chat_id(body: TelegramTestRequest, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    token = body.bot_token.strip() or decrypt_secret(user.integrations.telegram_bot_token_enc)
    if not token:
        return JSONResponse({"ok": False, "error": "Enter your Telegram bot token first."}, status_code=400)
    try:
        resp = httpx.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=10)
        data = resp.json()
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"Could not reach Telegram: {e}"}, status_code=502)
    if not data.get("ok"):
        return JSONResponse(
            {"ok": False, "error": data.get("description", "Invalid bot token.")},
            status_code=400,
        )
    results = data.get("result") or []
    for item in reversed(results):
        msg = item.get("message") or item.get("edited_message") or item.get("my_chat_member") or {}
        chat = msg.get("chat") or {}
        if chat.get("id") is not None:
            chat_id = str(chat["id"])
            label = chat.get("username") or chat.get("first_name") or chat.get("title") or chat_id
            return {"ok": True, "chat_id": chat_id, "label": label}
    return JSONResponse(
        {
            "ok": False,
            "error": "No messages found yet. Open your bot in Telegram, press Start (or send 'hi'), then click Find Chat ID again.",
        },
        status_code=404,
    )


@app.post("/api/test-telegram")
def test_telegram(body: TelegramTestRequest, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    token = body.bot_token.strip() or decrypt_secret(user.integrations.telegram_bot_token_enc)
    chat_id = body.chat_id.strip() or (user.integrations.telegram_chat_id or "").strip()
    if not token or not chat_id:
        return JSONResponse(
            {"ok": False, "error": "Enter both a Telegram bot token and Chat ID."},
            status_code=400,
        )
    ok = send_telegram_digest(
        token,
        chat_id,
        f"✅ {APP_NAME} test alert connected for {user.full_name}!",
    )
    if ok:
        return {"ok": True, "message": "Test message sent! Check Telegram."}
    return JSONResponse(
        {"ok": False, "error": "Telegram rejected the message. Double-check your token, Chat ID, and make sure you pressed Start in your bot."},
        status_code=400,
    )


@app.get("/api/runner/config-download")
def download_runner_config(request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    payload = {
        "server_url": _public_base_url(request),
        "runner_token": user.runner_token,
        "user_email": user.email,
    }
    return Response(
        content=json.dumps(payload, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="runner_config.json"'},
    )


@app.get("/api/runner/package-download")
def download_runner_package(request: Request, db: Session = Depends(get_db)):
    """Download a ready-to-run zip containing the local runner + pre-filled runner_config.json."""
    user = _require_user(request, db)
    config_payload = {
        "server_url": _public_base_url(request),
        "runner_token": user.runner_token,
        "user_email": user.email,
    }
    files_to_include = [
        "runner/__init__.py",
        "runner/run_outreach.py",
        "runner/linkedin_browser.py",
        "runner/requirements.txt",
        "runner/Start_Outreach.bat",
        "runner/Start_Outreach.command",
        "core/outreach/__init__.py",
        "core/outreach/message_templates.py",
    ]
    readme = (
        f"{APP_NAME} — Local Auto-LinkedIn Runner\n"
        "=========================================\n\n"
        "STEP 1: Unzip this folder anywhere (e.g. Desktop/JobHunter-Runner).\n"
        "STEP 2: Make sure Python 3.10+ is installed (https://www.python.org/downloads/).\n"
        "STEP 3: Start the runner:\n\n"
        "  Windows:\n"
        "    Double-click  runner\\Start_Outreach.bat\n\n"
        "  macOS:\n"
        "    1. Open the Terminal app (Cmd + Space -> type Terminal).\n"
        "    2. Type:  bash   (with a space after bash)\n"
        "    3. Drag  runner/Start_Outreach.command  into the Terminal window.\n"
        "    4. Press Enter.\n"
        "    (Dragging into Terminal avoids the macOS 'unidentified developer' block.)\n\n"
        "First run automatically installs Playwright + Chromium (~1-2 minutes)\n"
        "and opens Chrome so you can sign into LinkedIn once.\n\n"
        "Keep runner_config.json private — it contains your personal runner token.\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("core/__init__.py", "")
        zf.writestr("runner/runner_config.json", json.dumps(config_payload, indent=2))
        zf.writestr("README.txt", readme)
        for rel in files_to_include:
            full = BASE_DIR / rel
            if not full.exists():
                continue
            if rel.endswith(".command"):
                # Normalize to LF line endings and mark executable (0755) for macOS
                data = full.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
                zi = zipfile.ZipInfo(rel)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = 0o100755 << 16
                zf.writestr(zi, data)
            else:
                zf.write(full, arcname=rel)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="jobhunter-runner.zip"'},
    )


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    user = _get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    matches = (
        db.query(UserJobMatch)
        .filter(UserJobMatch.user_id == user.id)
        .order_by(UserJobMatch.match_score.desc(), UserJobMatch.created_at.desc())
        .limit(50)
        .all()
    )
    events = (
        db.query(OutreachEvent)
        .filter(OutreachEvent.user_id == user.id)
        .order_by(OutreachEvent.created_at.desc())
        .limit(20)
        .all()
    )
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "app_name": APP_NAME,
            "user": user,
            "profile": user.profile,
            "matches": matches,
            "events": events,
            "has_gemini": bool(user.integrations and user.integrations.gemini_api_key_enc),
            "onboarding_completed": bool(user.profile and user.profile.onboarding_completed),
            "step": 3 if (user.profile and user.profile.onboarding_completed) else 1,
        },
    )


# ---------------------------------------------------------------------------
# AI Consultation Chat + Optional Resume PDF Upload
# ---------------------------------------------------------------------------


@app.get("/consult", response_class=HTMLResponse)
def consult_page(request: Request, db: Session = Depends(get_db)):
    user = _get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    prof = user.profile
    return templates.TemplateResponse(
        request,
        "consult.html",
        {
            "app_name": APP_NAME,
            "user": user,
            "profile": prof,
            "history": prof.consultation_history or [],
            "has_gemini": bool(user.integrations and user.integrations.gemini_api_key_enc),
            "has_resume": bool(prof.resume_text),
            "onboarding_completed": bool(prof.onboarding_completed),
            "step": 2,
        },
    )


@app.post("/api/consult/upload-resume")
async def consult_upload_resume(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = _require_user(request, db)
    if not (file.filename or "").lower().endswith(".pdf"):
        return JSONResponse({"ok": False, "error": "Please upload a PDF file."}, status_code=400)
    dest = UPLOADS_DIR / f"user_{user.id}_resume.pdf"
    content = await file.read()
    dest.write_bytes(content)
    try:
        text = extract_resume_text(str(dest))
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"Could not read PDF: {e}"}, status_code=400)
    if len(text.strip()) < 20:
        return JSONResponse(
            {
                "ok": False,
                "error": "We couldn't extract text from this PDF (it may be a scanned image). Upload a text-based PDF or just type your background in the chat.",
            },
            status_code=400,
        )
    user.profile.resume_pdf_path = str(dest)
    user.profile.resume_text = text
    db.commit()
    return {"ok": True, "chars": len(text)}


class ConsultMessage(BaseModel):
    message: str


@app.post("/api/consult/chat")
def consult_chat(body: ConsultMessage, request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    api_key = decrypt_secret(user.integrations.gemini_api_key_enc)
    if not api_key:
        return JSONResponse({"ok": False, "error": "Please add your Gemini API key in Setup first."}, status_code=400)

    prof = user.profile
    history = list(prof.consultation_history or [])
    result = run_consultation_turn(
        api_key=api_key,
        history=history,
        user_message=body.message.strip(),
        resume_text=prof.resume_text or "",
    )

    history.append({"role": "user", "content": body.message.strip()})
    history.append({"role": "assistant", "content": result.get("reply", "")})
    prof.consultation_history = history[-30:]

    ext = result.get("extracted_profile") or {}
    for field in (
        "current_role",
        "current_company",
        "career_start_date",
        "degree",
        "outreach_intro",
        "min_compensation",
    ):
        if ext.get(field):
            setattr(prof, field, str(ext[field]))
    for list_field in (
        "core_skills",
        "highlights",
        "target_roles",
        "target_locations",
        "preferred_company_types",
        "dealbreakers",
    ):
        if ext.get(list_field):
            setattr(prof, list_field, list(ext[list_field]))
    if ext.get("max_yoe") is not None:
        try:
            prof.max_yoe = float(ext["max_yoe"])
        except Exception:
            pass
    if result.get("ready_to_save"):
        prof.onboarding_completed = True

    db.commit()
    return {
        "ok": True,
        "reply": result.get("reply", ""),
        "ready_to_save": bool(result.get("ready_to_save")),
        "model_used": result.get("model_used", ""),
        "profile": {
            "current_role": prof.current_role,
            "current_company": prof.current_company,
            "career_start_date": prof.career_start_date,
            "max_yoe": prof.max_yoe,
            "min_compensation": prof.min_compensation,
            "target_roles": prof.target_roles,
            "target_locations": prof.target_locations,
            "core_skills": prof.core_skills,
            "dealbreakers": prof.dealbreakers,
        },
    }


# ---------------------------------------------------------------------------
# Daily Scheduled Run Endpoint (hit once daily at 9 AM by cron-job.org / GH Actions)
# ---------------------------------------------------------------------------


logger = logging.getLogger(__name__)


def _ingest_new_jobs(db: Session) -> tuple[int, list[str]]:
    scraped, scrape_errors = poll_all_ats()
    existing_keys = {
        (row[0], row[1]) for row in db.query(Job.source, Job.external_id).all()
    }
    new_jobs_ingested = 0
    for item in scraped:
        ext_id = str(item.get("external_id") or "")[:500]
        src = str(item.get("source") or "")[:64]
        key = (src, ext_id)
        if key in existing_keys:
            continue
        db.add(
            Job(
                external_id=ext_id,
                source=src,
                company_name=str(item.get("company_name") or "")[:255],
                title=str(item.get("title") or ""),
                location=str(item.get("location") or ""),
                apply_url=str(item.get("apply_url") or ""),
                description=str(item.get("description") or ""),
            )
        )
        existing_keys.add(key)
        new_jobs_ingested += 1
    db.commit()
    return new_jobs_ingested, scrape_errors


def _process_user_pipeline(db: Session, u: User, recent_jobs: list[Job]) -> tuple[int, int]:
    """Score un-scored jobs for one user, escalate stale matches, and send optional digest."""
    prof = u.profile
    integ = u.integrations
    if not prof or not prof.enable_discovery:
        return 0, 0
    api_key = decrypt_secret(integ.gemini_api_key_enc) if (integ and prof.enable_scoring) else None
    existing_job_ids = {
        row[0]
        for row in db.query(UserJobMatch.job_id).filter(UserJobMatch.user_id == u.id).all()
    }
    user_new_matches: list[dict] = []
    matched_count = 0
    for job in recent_jobs:
        if job.id in existing_job_ids:
            continue
        try:
            score, reason = score_job_for_user(api_key, prof, job, model=SCORING_MODEL)
        except Exception:
            score, reason = score_job_for_user(None, prof, job)
        if score >= 60:
            db.add(
                UserJobMatch(
                    user_id=u.id,
                    job_id=job.id,
                    match_score=score,
                    match_reason=reason,
                    status="queued",
                )
            )
            user_new_matches.append({
                "company": job.company_name,
                "title": job.title,
                "location": job.location,
                "apply_url": job.apply_url,
                "match_score": score,
            })
            matched_count += 1

    # Day 3+ of opening (>= 48h, 0 replies): ALWAYS escalate to Direct Apply regardless of DMs/requests/0-found
    now_utc = datetime.now(timezone.utc)
    da_cutoff = now_utc - timedelta(days=2)
    stale_matches = (
        db.query(UserJobMatch)
        .filter(
            UserJobMatch.user_id == u.id,
            UserJobMatch.status.in_(["queued", "contacted"]),
        )
        .all()
    )
    direct_apply_list: list[dict] = []
    for sm in stale_matches:
        evs = (
            db.query(OutreachEvent)
            .filter(
                OutreachEvent.user_id == u.id,
                OutreachEvent.job_id == sm.job_id,
            )
            .all()
        )
        if any(e.status in ("responded", "referred") for e in evs):
            continue
        opened_at = (sm.job.discovered_at if sm.job and sm.job.discovered_at else sm.created_at) or now_utc
        if opened_at.tzinfo is None:
            opened_at = opened_at.replace(tzinfo=timezone.utc)
        if opened_at <= da_cutoff:
            sm.status = "direct_apply"
            direct_apply_list.append({
                "company": sm.job.company_name,
                "title": sm.job.title,
                "apply_url": sm.job.apply_url,
            })

    digests_sent = 0
    if (user_new_matches or direct_apply_list) and integ:
        user_new_matches.sort(key=lambda m: m["match_score"], reverse=True)
        digest_text = format_digest_text(u.full_name, user_new_matches, app_name=APP_NAME)
        if direct_apply_list:
            da_lines = [f"\n\nDirect Apply Recommended ({len(direct_apply_list)} — Day 3+ with 0 replies):"]
            for dj in direct_apply_list:
                da_lines.append(f"• {dj['company']} — {dj['title']}: {dj['apply_url']}")
            digest_text += "\n".join(da_lines)
        if prof.enable_telegram and integ.telegram_bot_token_enc and integ.telegram_chat_id:
            tok = decrypt_secret(integ.telegram_bot_token_enc)
            if tok and send_telegram_digest(tok, integ.telegram_chat_id, digest_text):
                digests_sent += 1
        if prof.enable_email_outreach and integ.smtp_email and integ.smtp_app_password_enc:
            pw = decrypt_secret(integ.smtp_app_password_enc)
            if pw and send_email_digest(
                integ.smtp_host or "smtp.gmail.com",
                integ.smtp_port or 587,
                integ.smtp_email,
                pw,
                u.email,
                f"{APP_NAME}: {len(user_new_matches)} new match(es), {len(direct_apply_list)} direct apply",
                digest_text,
            ):
                digests_sent += 1
    return matched_count, digests_sent


def _refresh_jobs_for_user(db: Session, user: User, max_age_hours: int = 6) -> dict:
    """Refresh shared ATS pool if stale (> max_age_hours), then score recent jobs for this user."""
    latest = db.query(Job.discovered_at).order_by(Job.discovered_at.desc()).first()
    is_stale = True
    if latest and latest[0]:
        latest_dt = latest[0]
        if latest_dt.tzinfo is None:
            latest_dt = latest_dt.replace(tzinfo=timezone.utc)
        is_stale = (datetime.now(timezone.utc) - latest_dt) > timedelta(hours=max_age_hours)

    new_jobs_ingested = 0
    if is_stale:
        new_jobs_ingested, _ = _ingest_new_jobs(db)

    recent_jobs = db.query(Job).order_by(Job.discovered_at.desc()).limit(150).all()
    matched_count, digests_sent = _process_user_pipeline(db, user, recent_jobs)
    db.commit()
    return {
        "ok": True,
        "scraped": is_stale,
        "new_jobs_ingested": new_jobs_ingested,
        "new_matches": matched_count,
        "digests_sent": digests_sent,
    }


def _execute_cron_pipeline(skip_scrape: bool = False) -> dict:
    db = SessionLocal()
    try:
        new_jobs_ingested = 0
        scrape_errors: list[str] = []
        if not skip_scrape:
            new_jobs_ingested, scrape_errors = _ingest_new_jobs(db)

        recent_jobs = db.query(Job).order_by(Job.discovered_at.desc()).limit(150).all()
        users = db.query(User).all()
        matched_count = 0
        digests_sent = 0

        for u in users:
            m, d = _process_user_pipeline(db, u, recent_jobs)
            matched_count += m
            digests_sent += d

        db.commit()
        summary = {
            "ok": True,
            "new_jobs_ingested": new_jobs_ingested,
            "scrape_error_count": len(scrape_errors),
            "users_processed": len(users),
            "new_matches": matched_count,
            "digests_sent": digests_sent,
        }
        logger.info("Cron pipeline complete: %s", summary)
        return summary
    except Exception:
        db.rollback()
        logger.exception("Cron pipeline failed")
        raise
    finally:
        db.close()


@app.post("/api/dashboard/refresh")
def dashboard_refresh(request: Request, db: Session = Depends(get_db)):
    user = _require_user(request, db)
    return _refresh_jobs_for_user(db, user)


@app.post("/api/runner/refresh")
def runner_refresh(user: User = Depends(_get_runner_user), db: Session = Depends(get_db)):
    return _refresh_jobs_for_user(db, user)


@app.post("/api/cron/run")
def cron_run(
    background_tasks: BackgroundTasks,
    skip_scrape: bool = False,
    sync: bool = False,
    x_cron_secret: Optional[str] = Header(default=None),
):
    if not CRON_SECRET or x_cron_secret != CRON_SECRET:
        raise HTTPException(status_code=403, detail="Invalid or missing X-Cron-Secret")

    if sync:
        return _execute_cron_pipeline(skip_scrape=skip_scrape)

    background_tasks.add_task(_execute_cron_pipeline, skip_scrape=skip_scrape)
    return {"ok": True, "status": "started"}


# ---------------------------------------------------------------------------
# Local Auto-LinkedIn Companion Runner API (authenticated with runner_token)
# ---------------------------------------------------------------------------


@app.get("/api/runner/queue")
def runner_queue(user: User = Depends(_get_runner_user), db: Session = Depends(get_db)):
    prof = user.profile
    if not prof.enable_linkedin_outreach:
        return {"enabled": False, "settings": {}, "jobs": [], "cooldown_urls": []}

    now = datetime.now(timezone.utc)
    unresponsive = (
        db.query(LinkedInConnection.linkedin_url)
        .filter(
            LinkedInConnection.user_id == user.id,
            LinkedInConnection.total_messages_sent >= 2,
            LinkedInConnection.total_responses == 0,
        )
        .all()
    )
    matches = (
        db.query(UserJobMatch)
        .join(Job, Job.id == UserJobMatch.job_id)
        .filter(
            UserJobMatch.user_id == user.id,
            UserJobMatch.status.in_(["queued", "contacted"]),
        )
        .order_by(UserJobMatch.match_score.desc())
        .limit(60)
        .all()
    )
    name_to_url = {
        c.full_name: c.linkedin_url
        for c in db.query(LinkedInConnection).filter(LinkedInConnection.user_id == user.id).all()
        if c.full_name
    }
    queue_jobs = []
    for m in matches:
        opened_at = (m.job.discovered_at if m.job and m.job.discovered_at else m.created_at) or now
        if opened_at.tzinfo is None:
            opened_at = opened_at.replace(tzinfo=timezone.utc)
        age_days = (now - opened_at).total_seconds() / 86400.0
        if age_days >= 2.0:
            continue
        sent_evs = (
            db.query(OutreachEvent)
            .filter(
                OutreachEvent.user_id == user.id,
                OutreachEvent.job_id == m.job_id,
                OutreachEvent.action_type == "referral_message",
                OutreachEvent.status == "sent",
            )
            .all()
        )
        already_urls = [name_to_url[e.target_name] for e in sent_evs if e.target_name in name_to_url]
        queue_jobs.append({
            "match_id": m.id,
            "job_id": m.job_id,
            "company": m.job.company_name,
            "title": m.job.title,
            "location": m.job.location,
            "apply_url": m.job.apply_url,
            "match_score": m.match_score,
            "age_days": round(age_days, 2),
            "is_day2_followup": (age_days >= 1.0 and len(sent_evs) > 0),
            "already_messaged_urls": already_urls,
        })
    return {
        "enabled": True,
        "settings": {
            "candidate_name": user.full_name,
            "current_company": prof.current_company,
            "outreach_intro": prof.outreach_intro,
            "resume_url": prof.resume_url,
            "daily_message_limit": prof.daily_message_limit,
            "daily_connection_limit": prof.daily_connection_limit,
        },
        "unresponsive_urls": [row[0] for row in unresponsive],
        "jobs": queue_jobs,
    }


class RunnerEvent(BaseModel):
    job_id: Optional[int] = None
    company_name: str = ""
    target_name: str = ""
    target_url: str = ""
    action_type: str  # referral_message | connect_request | cold_email
    status: str       # sent | skipped | no_reply | failed
    details: str = ""


class RunnerReport(BaseModel):
    events: list[RunnerEvent] = []
    unread_threads: list[dict] = []


@app.post("/api/runner/report")
def runner_report(
    report: RunnerReport,
    user: User = Depends(_get_runner_user),
    db: Session = Depends(get_db),
):
    prof = user.profile
    now = datetime.now(timezone.utc)
    recorded = 0
    for ev in report.events:
        db.add(
            OutreachEvent(
                user_id=user.id,
                job_id=ev.job_id,
                company_name=ev.company_name,
                target_name=ev.target_name,
                channel="linkedin",
                action_type=ev.action_type,
                status=ev.status,
                details=ev.details,
            )
        )
        if ev.job_id and ev.action_type == "referral_message" and ev.status == "sent":
            match = (
                db.query(UserJobMatch)
                .filter(UserJobMatch.user_id == user.id, UserJobMatch.job_id == ev.job_id)
                .first()
            )
            if match:
                if match.status == "queued":
                    match.status = "contacted"
                match.outreach_attempts = (match.outreach_attempts or 0) + 1

        if ev.target_url:
            conn = (
                db.query(LinkedInConnection)
                .filter(
                    LinkedInConnection.user_id == user.id,
                    LinkedInConnection.linkedin_url == ev.target_url,
                )
                .first()
            )
            if not conn:
                conn = LinkedInConnection(
                    user_id=user.id,
                    linkedin_url=ev.target_url,
                    full_name=ev.target_name,
                    current_company=ev.company_name,
                )
                db.add(conn)
            conn.last_contacted_at = now
            conn.cooldown_until = None
            if ev.details == "replied_in_prior_chat":
                conn.total_responses = (conn.total_responses or 0) + 1
            elif ev.action_type == "referral_message" and ev.status == "sent":
                conn.total_messages_sent = (conn.total_messages_sent or 0) + 1
        recorded += 1

    # Sync unread inbox reply previews back into DB so responders are marked warm & skip Direct Apply escalation
    replies_synced = 0
    if report.unread_threads:
        contacted = (
            db.query(LinkedInConnection)
            .filter(
                LinkedInConnection.user_id == user.id,
                LinkedInConnection.total_messages_sent > 0,
            )
            .all()
        )
        for thread in report.unread_threads:
            preview = (thread.get("preview") or "").strip()
            preview_l = preview.lower()
            if not preview_l:
                continue
            for conn in contacted:
                name_l = (conn.full_name or "").strip().lower()
                if len(name_l) < 4 or name_l not in preview_l:
                    continue
                latest = (
                    db.query(OutreachEvent)
                    .filter(
                        OutreachEvent.user_id == user.id,
                        OutreachEvent.target_name == conn.full_name,
                        OutreachEvent.action_type == "referral_message",
                        OutreachEvent.status == "sent",
                    )
                    .order_by(OutreachEvent.created_at.desc())
                    .first()
                )
                if not latest:
                    continue
                latest.status = "responded"
                latest.details = preview[:200]
                conn.total_responses = (conn.total_responses or 0) + 1
                conn.cooldown_until = None
                replies_synced += 1
                break

    db.commit()
    return {"ok": True, "recorded": recorded, "replies_synced": replies_synced}
