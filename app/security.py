"""Security helpers: password hashing (PBKDF2) and Fernet encryption for BYOK API keys."""

import base64
import hashlib
import hmac
import secrets
from cryptography.fernet import Fernet, InvalidToken

from app.config import ENCRYPTION_KEY, SECRET_KEY


def _get_fernet() -> Fernet:
    """Return a Fernet instance using ENCRYPTION_KEY (or deterministic dev key derived from SECRET_KEY)."""
    if ENCRYPTION_KEY:
        key_bytes = ENCRYPTION_KEY.encode("utf-8")
    else:
        digest = hashlib.sha256(SECRET_KEY.encode("utf-8")).digest()
        key_bytes = base64.urlsafe_b64encode(digest)
    return Fernet(key_bytes)


def encrypt_secret(plaintext: str | None) -> str | None:
    if not plaintext:
        return None
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str | None) -> str | None:
    if not ciphertext:
        return None
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return None


def hash_password(password: str) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random salt (stdlib, zero extra binary deps)."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt, expected_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def generate_runner_token() -> str:
    return f"jhr_{secrets.token_urlsafe(32)}"
