"""Authentication hashing, session tokens, and Fernet encryption for per-user API keys."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from typing import Dict

from cryptography.fernet import Fernet, InvalidToken

import storage

SUPPORTED_KEY_PROVIDERS = ("google", "openai", "xai", "anthropic", "deepgram")


def hash_password(password: str) -> str:
    """Hash password with scrypt + random 16-byte salt."""
    salt = os.urandom(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(dk).decode("ascii")
    return f"scrypt${salt_b64}${dk_b64}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time scrypt password verification."""
    try:
        scheme, salt_b64, dk_b64 = stored.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(dk_b64.encode("ascii"))
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=16384,
            r=8,
            p=1,
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_session_token() -> tuple[str, str]:
    """Return (raw_token_for_cookie, sha256_hex_for_db)."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_session_token(raw)


def hash_session_token(raw: str) -> str:
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


def has_explicit_secret() -> bool:
    return bool(
        (os.environ.get("APP_SECRET_KEY") or os.environ.get("SONICVISION_SECRET_KEY") or "").strip()
    )


def _secret_material() -> str:
    explicit = (
        os.environ.get("APP_SECRET_KEY") or os.environ.get("SONICVISION_SECRET_KEY") or ""
    ).strip()
    if explicit:
        return explicit

    if os.environ.get("VERCEL"):
        # Stable across Vercel cold starts when APP_SECRET_KEY isn't explicitly set
        for env_name in ("MONGODB_URI", "BLOB_READ_WRITE_TOKEN", "VERCEL_PROJECT_ID"):
            val = (os.environ.get(env_name) or "").strip()
            if val:
                return f"sonicvision-vercel-{val}"

    # Local persistent secret file so keys remain readable across restarts
    key_file = storage.scratch_root() / ".secret_key"
    if key_file.exists():
        saved = key_file.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    generated = secrets.token_urlsafe(48)
    try:
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text(generated, encoding="utf-8")
    except Exception:
        pass
    return generated


def _get_fernet() -> Fernet:
    digest = hashlib.sha256(_secret_material().encode("utf-8")).digest()
    fernet_key = base64.urlsafe_b64encode(digest)
    return Fernet(fernet_key)


def encrypt_secret(plaintext: str) -> str:
    val = (plaintext or "").strip()
    if not val:
        return ""
    return _get_fernet().encrypt(val.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    token = (ciphertext or "").strip()
    if not token:
        return ""
    try:
        return _get_fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, Exception):
        return ""


def encrypt_keys(keys: Dict[str, str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for provider, val in (keys or {}).items():
        if provider in SUPPORTED_KEY_PROVIDERS and val and val.strip():
            out[provider] = encrypt_secret(val.strip())
    return out


def decrypt_keys(enc: Dict[str, str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for provider, cipher in (enc or {}).items():
        if provider in SUPPORTED_KEY_PROVIDERS and cipher:
            plain = decrypt_secret(cipher)
            if plain:
                out[provider] = plain
    return out


def mask_key(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if len(s) <= 10:
        return "••••"
    return f"{s[:4]}••••{s[-4:]}"
