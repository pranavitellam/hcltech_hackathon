"""Apply backend/migrations/*.sql in order. Usage: python -m app.core.migrate

Each file runs in its own transaction and is recorded in schema_migrations with a
checksum; editing a file that was already applied is an error (add a new file instead).
Runs as the owner role (MIGRATION_DATABASE_URL, falling back to DATABASE_URL).
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import psycopg

from app.core.config import get_settings

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def migrate(url: str | None = None) -> list[str]:
    settings = get_settings()
    url = url or settings.migration_database_url or settings.database_url
    applied_now: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('secureshield.migrate'))")
        try:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                       version     text PRIMARY KEY,
                       checksum    char(64) NOT NULL,
                       applied_at  timestamptz NOT NULL DEFAULT now())"""
            )
            applied = dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())
            for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                version = path.stem.split("_", 1)[0]
                sql = path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                if version in applied:
                    if applied[version] != checksum:
                        raise SystemExit(
                            f"migration {path.name} was edited after it was applied; add a new migration instead"
                        )
                    continue
                with conn.transaction():
                    conn.execute(sql)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)", (version, checksum)
                    )
                applied_now.append(path.name)
        finally:
            conn.execute("SELECT pg_advisory_unlock(hashtext('secureshield.migrate'))")
    return applied_now


def main() -> None:
    done = migrate()
    print("migrations applied: " + (", ".join(done) if done else "none (up to date)"))


if __name__ == "__main__":
    sys.exit(main())
