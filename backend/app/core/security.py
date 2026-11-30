"""Password hashing and session-token helpers for the admin dashboard.

Passwords are hashed with bcrypt (never stored or logged in plaintext).
Session tokens are opaque random strings; only their SHA-256 digest is
persisted, so the database never contains a usable cookie value.
"""

import hashlib
import secrets

import bcrypt

_BCRYPT_ROUNDS = 12


def hash_password(password: str) -> str:
    """Return a bcrypt hash of ``password`` (per-call random salt)."""
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    """Return True when ``password`` matches ``password_hash``."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except ValueError:
        return False


def generate_session_token() -> str:
    """Return a new opaque session token for the browser cookie."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Return the SHA-256 digest stored for a session token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()