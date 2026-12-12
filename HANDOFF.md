# JobHunter-App — Session Handoff

Read this file first to get fully up to date.

## Goal & Product Constraints
- **Audience:** Friends & family (~5–20 trusted non-technical users), invite-only (`INVITE_CODE`).
- **Privacy:** Built as a **brand-new sibling repo** at `C:\Users\salil\Projects\JobHunter-App`. Keep it 100% separate from the user's private live repo `C:\Users\salil\Projects\JobHunter`. Never copy personal data, resumes, DBs, `.env`, or git history from `JobHunter`.
- **Zero shared LLM / API key costs (BYOK):** The host runs the shared ATS scraper (plain HTTP, free) and web app only. Each user brings their own free Gemini key (and optional Telegram bot token / Gmail App Password), entered in `/setup`, validated live, and encrypted at rest with Fernet.
- **No-Key Mode:** If a user doesn't add a Gemini key, rule-based scoring (`core/pipeline/scorer.py:rule_based_score`) still matches jobs against their `UserProfile`.
- **Modular opt-in toggles:** Every feature can be turned on/off independently (`enable_discovery`, `enable_scoring`, `enable_telegram`, `enable_email_outreach`, `enable_linkedin_outreach`, `enable_auto_audit`).
- **Auto-LinkedIn is a first-class feature, but runs locally:** Never run Playwright LinkedIn DMs from a shared cloud server. Each user downloads `runner_config.json` from `/setup` and runs `runner/Start_Outreach.bat` on their own PC/IP/Chrome session, pulling `/api/runner/queue` and reporting to `/api/runner/report` with their personal `jhr_...` bearer token.
- **One daily 9 AM cron job for everyone:** External cron (`cron-job.org` or GitHub Actions) calls `POST /api/cron/run` with header `X-Cron-Secret: <CRON_SECRET>`.
- **Active Gemini models (free-tier friendly, env-configurable):**
  - `SCORING_MODEL=gemini-3.5-flash-lite` (bulk scoring — fastest, highest free-tier quota)
  - `CONSULT_MODEL=gemini-3.8-flash` (one-time AI consultation chat)
  - `CONSULT_FALLBACK_MODEL=gemini-3.5-flash-lite`
  - Do **not** use deprecated `gemini-2.0-flash`, `gemini-2.5-flash`, `gemini-2.5-pro`, or `gemini-4-argon`.

## What Is Built & Verified

### Commits (clean fresh history)
- `181f73c` — Initial scaffold: multi-user BYOK FastAPI app, setup UI, and runner API
- `36270ad` — Phase 2: AI consultation chat, generalized BYOK scorer, templates, Playwright runner, and cron API
- `c21736b` — Phase 3: shared ATS poller, per-user digests, env-driven models, and `render.yaml`

### Repo Layout & Key Files
- `app/config.py` — Env config (`APP_NAME`, `DATABASE_URL`, `SECRET_KEY`, `ENCRYPTION_KEY`, `INVITE_CODE`, `CRON_SECRET`, `SCORING_MODEL`, `CONSULT_MODEL`, `CONSULT_FALLBACK_MODEL`).
- `app/security.py` — PBKDF2-HMAC-SHA256 password hashing, Fernet `encrypt_secret`/`decrypt_secret`, `generate_runner_token()` (`jhr_...`).
- `app/models.py` — SQLAlchemy models: `User`, `UserProfile`, `UserIntegration`, `Job` (shared pool), `UserJobMatch`, `LinkedInConnection`, `OutreachEvent`.
- `app/consult.py` — AI Consultation turn handler (`run_consultation_turn`) using user's BYOK Gemini key (`CONSULT_MODEL` -> `CONSULT_FALLBACK_MODEL`) + `extract_resume_text` (`pypdf`).
- `app/main.py` — Routes:
  - Auth: `GET/POST /login`, `GET/POST /register`, `POST /logout`, `GET /health`
  - UI: `GET /`, `GET/POST /setup`, `GET /consult`, `GET /dashboard`
  - APIs: `POST /api/test-gemini`, `POST /api/consult/upload-resume`, `POST /api/consult/chat`, `GET /api/runner/config-download`, `GET /api/runner/queue`, `POST /api/runner/report`, `POST /api/cron/run` (`?skip_scrape=true` optional)
- `app/templates/` — Tailwind CDN HTML templates: `base.html`, `auth.html`, `setup.html`, `consult.html`, `dashboard.html`.
- `core/companies.yaml` + `core/ingestion/ats_poller.py` — Zero-auth shared poller for Greenhouse (14), Lever (5), Ashby (6).
- `core/pipeline/scorer.py` — Dynamic profile-driven scorer (BYOK Gemini or No-Key `rule_based_score`).
- `core/notifications/digest.py` — Per-user Telegram Bot API & SMTP email digest senders.
- `core/outreach/message_templates.py` — Generalized `generate_linkedin_message` (drops `outreach_intro` for warm contacts) & `generate_followup_bump`.
- `runner/linkedin_browser.py` — Generalized Playwright LinkedIn automation: intern/student headline skip, 1st-degree DM + 2nd-degree connect fallback (no notes), daily caps, and full-thread `inspect_chat_history()` with 3.5s wait for async history load.
- `runner/run_outreach.py`, `runner/requirements.txt`, `runner/Start_Outreach.bat` — Self-bootstrapping local companion runner.
- `render.yaml` — Render Web Service blueprint.
- `.env.example` — Server env template (never commit `.env` or `runner_config.json`).

### Local Environment & Tests
- Dedicated venv: `C:\Users\salil\Projects\JobHunter-App\.venv` (all `requirements.txt` packages installed).
- All Phase 1, Phase 2, and Phase 3 smoke tests passed using `fastapi.testclient.TestClient` against temp SQLite DBs (including Fernet round-trip, invite auth, `/setup`, `/consult`, `/api/runner/*`, and `/api/cron/run?skip_scrape=true` with mocked Telegram dispatch).

## Remaining Next Steps (Phase 4)
1. **Postgres readiness:** Add `psycopg[binary]` to `requirements.txt` and test against Postgres (`DATABASE_URL` from Neon or Render Postgres).
2. **Runner UX polish & packaging:**
   - Add a dashboard download button for a zipped runner package (or PyInstaller `.exe` build for non-technical friends without Python).
   - Add `Start_Outreach.command` for macOS friends.
   - Add retry/resume state + visible send countdown/skip prompt + error reporting back to `/api/runner/report`.
   - Port cold-email outreach (`sender.py`) & self-healing audit (`enable_auto_audit`) per user if desired.
3. **Additional job sources (optional):** Port Workday, Amazon/Google/Microsoft, or JobSpy pollers into `core/ingestion/` and expand `core/companies.yaml` (or let users add custom ATS tokens from `/setup`).
4. **Telegram `/start` helper:** Right now users paste their own Telegram bot token + chat ID in `/setup`. Add a guided "Test Telegram" button and a "Get my Chat ID" helper.
5. **Deploy & go live:**
   - Push `C:\Users\salil\Projects\JobHunter-App` to a **brand-new** GitHub repo.
   - Provision Postgres (Render Postgres or Neon) and deploy on Render using `render.yaml`.
   - Configure one daily 9:00 AM job on `cron-job.org` calling `POST https://<url>/api/cron/run` with `X-Cron-Secret: <CRON_SECRET>`.
6. **Verify live:** Register a test account with `INVITE_CODE`, run AI Consultation with a test resume, trigger `POST /api/cron/run`, verify matches on `/dashboard`, and test `runner/Start_Outreach.bat` end-to-end.
