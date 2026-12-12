"""Server configuration loaded from environment variables."""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

APP_NAME = os.getenv("APP_NAME", "JobHunter")
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'data' / 'jobhunter_app.db').as_posix()}")
SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me-in-env")
ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY", "")
INVITE_CODE = os.getenv("INVITE_CODE", "family-invite")
CRON_SECRET = os.getenv("CRON_SECRET", "")

# Configurable Gemini models (easy 1-line swap when Google rotates models)
SCORING_MODEL = os.getenv("SCORING_MODEL", "gemini-3.5-flash-lite")
CONSULT_MODEL = os.getenv("CONSULT_MODEL", "gemini-3.8-flash")
CONSULT_FALLBACK_MODEL = os.getenv("CONSULT_FALLBACK_MODEL", "gemini-3.5-flash-lite")

DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
