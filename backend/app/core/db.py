"""Database engine and the per-request transaction dependency.

Every request gets one connection inside one transaction: commit when the endpoint
returns, rollback if it raises. Business actions and their audit_log row are written on
that same connection, so they commit or roll back together.

A handler that must keep some writes even though it then fails (e.g. a failed sign-in
is counted and audited, then answered with 401) calls conn.commit() before raising.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Connection, Engine, create_engine

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.sqlalchemy_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        # READ COMMITTED (the default) is required by the audit_log hash-chain trigger.
        isolation_level="READ COMMITTED",
    )


def get_db() -> Iterator[Connection]:
    """FastAPI dependency: one transaction per request."""
    with get_engine().connect() as conn:
        try:
            yield conn
        except BaseException:
            conn.rollback()
            raise
        else:
            conn.commit()
