"""Passwords, PAN protection and tokens. Nothing here logs or returns a secret."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import bcrypt
import jwt
from cryptography.fernet import Fernet

from app.core.config import get_settings

BCRYPT_ROUNDS = 12
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_TYPE = "access"


# --- passwords -------------------------------------------------------------

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode())
    except ValueError:
        return False


@lru_cache
def _dummy_hash() -> str:
    return hash_password(secrets.token_urlsafe(16))


def burn_password_check(password: str) -> None:
    """Spend the same bcrypt time when the account does not exist (no timing oracle)."""
    verify_password(password, _dummy_hash())


# --- PAN -------------------------------------------------------------------

def encrypt_pan(pan: str) -> str:
    return Fernet(get_settings().pan_encryption_key.encode()).encrypt(pan.encode()).decode()


def mask_pan(pan: str) -> str:
    return pan[:5] + "****" + pan[-1]


def pan_fingerprint(pan: str) -> str:
    """Deterministic keyed hash: finds a duplicate PAN without decrypting anything."""
    return hmac.new(get_settings().pan_hmac_key.encode(), pan.encode(), hashlib.sha256).hexdigest()


# --- tokens ----------------------------------------------------------------

def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def keyed_hash(value: str) -> str:
    return hmac.new(get_settings().jwt_secret.encode(), value.encode(), hashlib.sha256).hexdigest()


def new_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def create_access_token(user_id: uuid.UUID, role: str, session_id: uuid.UUID) -> tuple[str, int]:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    ttl = timedelta(minutes=settings.access_token_minutes)
    claims = {
        "sub": str(user_id),
        "role": role,
        "sid": str(session_id),
        "typ": ACCESS_TOKEN_TYPE,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=JWT_ALGORITHM), int(ttl.total_seconds())


def decode_access_token(token: str) -> dict:
    """Raises jwt.PyJWTError for anything invalid or expired."""
    claims = jwt.decode(
        token,
        get_settings().jwt_secret,
        algorithms=[JWT_ALGORITHM],
        options={"require": ["exp", "iat", "sub", "sid"]},
    )
    if claims.get("typ") != ACCESS_TOKEN_TYPE:
        raise jwt.InvalidTokenError("wrong token type")
    return claims
