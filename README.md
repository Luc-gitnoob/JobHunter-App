# JobHunter-App

A private, invite-only **JobHunter** web app built for friends & family:

- **Zero shared LLM bill (BYOK):** Every user brings their own free Gemini key (guided 30-second setup inside the UI). Keys are encrypted at rest with Fernet.
- **Modular opt-in features:** Users pick only what they want — Job Discovery, AI Scoring, Daily Alerts (Dashboard / Telegram / Email), Cold Email, Auto-LinkedIn Outreach, and Self-Healing AI Audit.
- **One-time AI Consultation:** Interactive chat (with optional resume PDF upload) that builds a tailored profile, target roles, dealbreakers, and outreach intro automatically.
- **Safe Auto-LinkedIn:** Runs locally on each user's own computer via the lightweight `runner/` companion paired with a personal token — LinkedIn cookies never touch the server.

## Quickstart (Local)

```bash
python -m venv .venv
.venv\Scripts\activate      # Windows (or: source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
copy .env.example .env      # Fill in SECRET_KEY, ENCRYPTION_KEY, INVITE_CODE
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` in your browser.
