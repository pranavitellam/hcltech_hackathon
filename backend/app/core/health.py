"""GET /health: liveness plus a database and schema check. Public, no secrets in the body."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.clock import today
from app.core.config import get_settings
from app.core.db import get_engine

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)


@router.get("/health")
def health() -> JSONResponse:
    settings = get_settings()
    body: dict = {
        "status": "ok",
        "database": "ok",
        "business_date": today().isoformat(),
        "ai_enabled": settings.ai_enabled,
    }
    try:
        with get_engine().connect() as conn:
            body["pgvector"] = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one_or_none()
            body["schema_ready"] = conn.execute(text("SELECT to_regclass('public.audit_log') IS NOT NULL")).scalar_one()
            body["active_plans"] = conn.execute(
                text("SELECT count(*) FROM plan WHERE status = 'active'")
            ).scalar_one() if body["schema_ready"] else 0
    except Exception:  # noqa: BLE001 - health must never raise; details go to the log only
        log.exception("health check: database unavailable")
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "unavailable", "business_date": body["business_date"]},
        )
    if not body["schema_ready"] or not body["pgvector"]:
        body["status"] = "degraded"
        return JSONResponse(status_code=503, content=body)
    return JSONResponse(content=body)
