"""Shared fixtures.

Database tests need a throwaway database (they reset it with the seed):
    TEST_MIGRATION_DATABASE_URL  owner role (runs migrations and seed)
    TEST_DATABASE_URL            app role (secureshield_app), same database
Without them the database tests are skipped.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve()
# Repo checkout: backend/tests -> repo root holds db/. Docker image: /app/tests -> /app holds db/.
SEED_SCRIPT = next(
    p for p in (_HERE.parents[2] / "db/seed/seed.py", _HERE.parents[1] / "db/seed/seed.py") if p.exists()
)

OWNER_URL = os.environ.get("TEST_MIGRATION_DATABASE_URL")
APP_URL = os.environ.get("TEST_DATABASE_URL")

needs_db = pytest.mark.skipif(not (OWNER_URL and APP_URL), reason="TEST_*DATABASE_URL not set")


def _load_seed_module():
    spec = importlib.util.spec_from_file_location("secureshield_seed", SEED_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def db_env(tmp_path_factory):
    """Point settings at the test database, migrate it, and return the URLs."""
    if not (OWNER_URL and APP_URL):
        pytest.skip("TEST_*DATABASE_URL not set")
    from cryptography.fernet import Fernet

    os.environ["DATABASE_URL"] = APP_URL
    os.environ["MIGRATION_DATABASE_URL"] = OWNER_URL
    os.environ.setdefault("PAN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    os.environ.setdefault("PAN_HMAC_KEY", "test-hmac-key")
    os.environ.setdefault("JWT_SECRET", "test-jwt-secret-that-is-long-enough-0123456789")
    os.environ["UPLOAD_DIR"] = str(tmp_path_factory.mktemp("uploads"))
    os.environ["DEMO_TODAY"] = "2026-11-25"

    from app.core.config import get_settings
    from app.core.db import get_engine

    get_settings.cache_clear()
    get_engine.cache_clear()

    from app.core.migrate import migrate

    migrate(OWNER_URL)
    return {"owner": OWNER_URL, "app": APP_URL}


@pytest.fixture
def seeded(db_env):
    """Reset the test database to the full demo data."""
    _load_seed_module().seed(live_claim=False)
    return db_env


@pytest.fixture
def seed_module():
    return _load_seed_module()


@pytest.fixture(scope="module")
def seeded_once(db_env):
    """One reset per test module, for tests that only add their own rows."""
    _load_seed_module().seed(live_claim=False)
    return db_env


@pytest.fixture
def settings_override():
    """Temporarily change settings: settings_override(OTP_ADAPTER_MODE="fail")."""
    from app.core.config import get_settings

    saved: dict[str, str | None] = {}

    def apply(**values: str) -> None:
        for key, value in values.items():
            saved.setdefault(key, os.environ.get(key))
            os.environ[key] = value
        get_settings.cache_clear()

    yield apply
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()


@pytest.fixture
def client(db_env):
    from fastapi.testclient import TestClient

    from app.main import create_app

    return TestClient(create_app())
