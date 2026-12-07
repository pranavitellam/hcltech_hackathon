"""One error shape for the whole API, with plain-language messages.

    {"detail": "<summary>", "code": "<machine code>", "errors": [{"field": "pan", "message": "..."}]}

Validation errors never echo the submitted value (a PAN or password must not come back
in a response or a log line).
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

log = logging.getLogger(__name__)


class AppError(Exception):
    def __init__(self, status: int, message: str, *, code: str = "error", field: str | None = None,
                 headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.field = field
        self.headers = headers


def error_body(message: str, code: str, errors: list[dict] | None = None) -> dict:
    return {"detail": message, "code": code, "errors": errors or []}


_TYPE_MESSAGES = {
    "missing": "This field is required.",
    "extra_forbidden": "This field is not allowed.",
    "json_invalid": "The request body is not valid JSON.",
    "bool_type": "Choose yes or no.",
    "bool_parsing": "Choose yes or no.",
    "uuid_parsing": "This reference is not valid.",
    "uuid_type": "This reference is not valid.",
}


def _friendly(err: dict) -> str:
    kind = err.get("type", "")
    field = str(err.get("loc", [""])[-1])
    if kind in _TYPE_MESSAGES:
        return _TYPE_MESSAGES[kind]
    if kind.startswith("date"):
        return "Enter a valid date (YYYY-MM-DD)."
    if field == "email" and kind == "value_error":
        return "Enter a valid email address."
    if kind == "literal_error":
        return "Choose one of the allowed values."
    msg = str(err.get("msg", "This value is not valid."))
    return msg.removeprefix("Value error, ")


def _field(loc: tuple) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "header", "cookie")]
    return ".".join(parts)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        errors = [{"field": exc.field, "message": exc.message}] if exc.field else []
        return JSONResponse(error_body(exc.message, exc.code, errors), status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        errors = [{"field": _field(tuple(e.get("loc", ()))), "message": _friendly(e)} for e in exc.errors()]
        return JSONResponse(error_body("Please correct the highlighted fields.", "validation_error", errors),
                            status_code=422)

    @app.exception_handler(IntegrityError)
    async def _integrity(_: Request, exc: IntegrityError):
        # Pre-checks give specific messages; this catches the race between two requests.
        log.warning("integrity error: %s", type(exc.orig).__name__)
        return JSONResponse(error_body("This record already exists or conflicts with another one.", "conflict"),
                            status_code=409)
