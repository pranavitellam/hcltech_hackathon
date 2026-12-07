"""Who is calling, and may they? Used as router-level dependencies.

The access token is only trusted as far as its session: the role and status are read
from the database on every request, and the token stops working as soon as its sign-in
(the session family) is logged out or revoked for refresh-token reuse.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Connection, text

from app.core.db import get_db
from app.core.errors import AppError
from app.core.security import decode_access_token

_bearer = HTTPBearer(auto_error=False)
_CHALLENGE = {"WWW-Authenticate": "Bearer"}


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    role: str
    display_name: str
    session_id: uuid.UUID


def get_principal(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    conn: Connection = Depends(get_db),
) -> Principal:
    if creds is None:
        raise AppError(401, "Please sign in to continue.", code="not_authenticated", headers=_CHALLENGE)
    try:
        claims = decode_access_token(creds.credentials)
        user_id, session_id = uuid.UUID(claims["sub"]), uuid.UUID(claims["sid"])
    except (jwt.PyJWTError, ValueError):
        raise AppError(401, "Your session has ended. Please sign in again.", code="token_invalid",
                       headers=_CHALLENGE) from None
    row = conn.execute(
        text("""SELECT u.role, u.display_name, u.status
                FROM user_session s JOIN app_user u ON u.id = s.user_id
                WHERE s.id = :sid AND s.user_id = :uid
                  AND EXISTS (SELECT 1 FROM user_session f
                              WHERE f.family_id = s.family_id AND f.revoked_at IS NULL AND f.expires_at > now())"""),
        {"sid": session_id, "uid": user_id},
    ).mappings().first()
    if row is None or row["status"] != "active":
        raise AppError(401, "Your session has ended. Please sign in again.", code="session_ended",
                       headers=_CHALLENGE)
    return Principal(user_id=user_id, role=row["role"], display_name=row["display_name"], session_id=session_id)


def require_roles(*roles: str):
    allowed = frozenset(roles)

    def _guard(principal: Principal = Depends(get_principal)) -> Principal:
        if principal.role not in allowed:
            raise AppError(403, "You do not have access to this area.", code="forbidden")
        return principal

    _guard.__name__ = f"require_{'_or_'.join(sorted(allowed))}"
    return _guard
