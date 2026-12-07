"""FastAPI entry point.

Routes:
  /health          public health check
  /api/auth/*      public sign-up, sign-in, refresh, logout, OTP
  /api/customer/*  role: customer                (guarded at router level)
  /api/staff/*     roles: claims officer, senior claims manager, underwriter
  /api/admin/*     role: admin
"""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.health import router as health_router
from app.core.routing import build_api_router


def create_app() -> FastAPI:
    settings = get_settings()
    settings.check_secrets()
    logging.basicConfig(level=logging.INFO)
    app = FastAPI(title="SecureShield API", version="0.3.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_error_handlers(app)
    app.include_router(health_router)
    app.include_router(build_api_router())
    return app


app = create_app()
