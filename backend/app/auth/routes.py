"""Public /api/auth endpoints (no role guard) and the per-role account endpoints.

The refresh token travels only in an httpOnly cookie scoped to /api/auth; the access
token is returned in the body and kept in memory by the frontend. A page reload calls
/api/auth/refresh to get a new access token (the "refresh-safe" session).
"""

from __future__ import annotations

import uuid
from datetime import datetime

import jwt
from fastapi import APIRouter, Cookie, Depends, Query, Request, Response, status
from sqlalchemy import Connection, text

from app.auth import service
from app.auth.deps import Principal, get_principal
from app.auth.schemas import (
    STAFF_ROLES,
    ROLE_HOME,
    CustomerProfileOut,
    LoginRequest,
    MobileVerifyRequest,
    OtpSendRequest,
    OtpSendResponse,
    OtpVerifyRequest,
    OtpVerifyResponse,
    PreferencesUpdate,
    RegisterRequest,
    RegisterResponse,
    StaffCreateRequest,
    StaffUserOut,
    TokenResponse,
    UserOut,
    UserPage,
)
from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import AppError
from app.core.masking import mask_mobile
from app.core.security import decode_access_token

REFRESH_COOKIE = "ss_refresh"
REFRESH_COOKIE_PATH = "/api/auth"


def _client(request: Request) -> tuple[str | None, str | None]:
    return (request.client.host if request.client else None), request.headers.get("user-agent")


def _set_refresh_cookie(response: Response, token: str, expires_at: datetime) -> None:
    response.set_cookie(
        REFRESH_COOKIE, token, expires=expires_at, path=REFRESH_COOKIE_PATH,
        httponly=True, samesite="lax", secure=get_settings().is_production,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH, httponly=True, samesite="lax",
                           secure=get_settings().is_production)


def _token_response(response: Response, issued: service.IssuedSession) -> TokenResponse:
    _set_refresh_cookie(response, issued.refresh_token, issued.refresh_expires_at)
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(access_token=issued.access_token, expires_in=issued.expires_in, user=issued.user)


# --- public ------------------------------------------------------------------

public = APIRouter(prefix="/api/auth", tags=["auth"])


@public.post("/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, request: Request, response: Response, conn: Connection = Depends(get_db)):
    ip, ua = _client(request)
    issued, profile = service.register_customer(conn, body, ip=ip, user_agent=ua)
    tokens = _token_response(response, issued)
    return RegisterResponse(**tokens.model_dump(), profile=profile)


@public.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request, response: Response, conn: Connection = Depends(get_db)):
    ip, ua = _client(request)
    issued = service.login(conn, body.identifier, body.password, ip=ip, user_agent=ua)
    if issued is None:
        conn.commit()   # keep the failure count and the audit row
        raise AppError(401, service.GENERIC_LOGIN_ERROR, code="invalid_credentials")
    return _token_response(response, issued)


@public.post("/refresh", response_model=TokenResponse)
def refresh(request: Request, response: Response, conn: Connection = Depends(get_db),
            ss_refresh: str | None = Cookie(default=None)):
    if not ss_refresh:
        raise AppError(401, service.SESSION_EXPIRED, code="no_session")
    ip, ua = _client(request)
    try:
        issued = service.refresh(conn, ss_refresh, ip=ip, user_agent=ua)
    except service.RefreshRace:
        raise AppError(409, "Your session is being refreshed in another tab. Retry.", code="refresh_in_progress",
                       headers={"Retry-After": "1"}) from None
    if issued is None:
        conn.commit()   # keep any revocation (reuse detection) and its audit row
        raise AppError(401, service.SESSION_EXPIRED, code="session_ended",
                       headers={"Set-Cookie": f"{REFRESH_COOKIE}=; Max-Age=0; Path={REFRESH_COOKIE_PATH}; "
                                              "HttpOnly; SameSite=lax"})
    return _token_response(response, issued)


@public.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, conn: Connection = Depends(get_db), ss_refresh: str | None = Cookie(default=None)):
    session_id = None
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        try:
            session_id = uuid.UUID(decode_access_token(auth[7:])["sid"])
        except (jwt.PyJWTError, ValueError, KeyError):  # an expired access token must not block logout
            session_id = None
    service.logout(conn, raw_token=ss_refresh, session_id=session_id)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_refresh_cookie(response)
    return response


@public.get("/me", response_model=UserOut)
def me(principal: Principal = Depends(get_principal), conn: Connection = Depends(get_db)):
    email = conn.execute(text("SELECT email FROM app_user WHERE id = :id"), {"id": principal.user_id}).scalar_one()
    return UserOut(id=principal.user_id, role=principal.role, display_name=principal.display_name,
                   email=email, home=ROLE_HOME[principal.role])


@public.post("/otp/send", response_model=OtpSendResponse, status_code=status.HTTP_201_CREATED)
def otp_send(body: OtpSendRequest, conn: Connection = Depends(get_db)):
    challenge_id = service.send_otp(conn, body.mobile, body.purpose)
    return OtpSendResponse(challenge_id=challenge_id, expires_in=int(service.OTP_TTL.total_seconds()),
                           sandbox_hint="Sandbox: no SMS is sent. Use code " + get_settings().mock_otp_code + ".")


@public.post("/otp/verify", response_model=OtpVerifyResponse)
def otp_verify(body: OtpVerifyRequest, conn: Connection = Depends(get_db)):
    if not service.verify_otp(conn, body.challenge_id, body.code):
        conn.commit()   # keep the attempt count
        raise AppError(400, "That code is not right or has expired.", code="otp_invalid", field="code")
    return OtpVerifyResponse(verified=True)


# --- /api/customer (mounted under the customer guard) --------------------------

customer = APIRouter(tags=["customer: account"])


@customer.get("/me", response_model=CustomerProfileOut)
def customer_me(principal: Principal = Depends(get_principal), conn: Connection = Depends(get_db)):
    return service.customer_profile(conn, principal.user_id)


@customer.post("/me/mobile/verify", response_model=CustomerProfileOut)
def customer_verify_mobile(body: MobileVerifyRequest, principal: Principal = Depends(get_principal),
                           conn: Connection = Depends(get_db)):
    service.confirm_customer_mobile(conn, principal.user_id, body.challenge_id)
    return service.customer_profile(conn, principal.user_id)


@customer.patch("/me/preferences", response_model=CustomerProfileOut)
def customer_preferences(body: PreferencesUpdate, principal: Principal = Depends(get_principal),
                         conn: Connection = Depends(get_db)):
    conn.execute(text("UPDATE customer_profile SET renewal_reminders_opt_in = :v WHERE user_id = :id"),
                 {"v": body.renewal_reminders_opt_in, "id": principal.user_id})
    return service.customer_profile(conn, principal.user_id)


# --- /api/staff ----------------------------------------------------------------

staff = APIRouter(tags=["staff: account"])


@staff.get("/me", response_model=UserOut)
def staff_me(principal: Principal = Depends(get_principal), conn: Connection = Depends(get_db)):
    return me(principal, conn)


# --- /api/admin ----------------------------------------------------------------

admin = APIRouter(tags=["admin: users"])


@admin.post("/staff", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def admin_create_staff(body: StaffCreateRequest, principal: Principal = Depends(get_principal),
                       conn: Connection = Depends(get_db)):
    return service.create_staff(conn, body, admin_id=principal.user_id)


@admin.get("/users", response_model=UserPage)
def admin_users(role: str | None = Query(default=None, pattern="^(customer|claims_officer|senior_claims_manager"
                                                                 "|underwriter|admin|staff)$"),
                limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
                conn: Connection = Depends(get_db)):
    roles = list(STAFF_ROLES) if role == "staff" else ([role] if role else None)
    where = "WHERE role = ANY(:roles)" if roles else ""
    params = {"roles": roles, "limit": limit, "offset": offset}
    total = conn.execute(text(f"SELECT count(*) FROM app_user {where}"), params).scalar_one()
    rows = conn.execute(
        text(f"""SELECT id, role, display_name, email, mobile, status, created_at FROM app_user {where}
                 ORDER BY created_at DESC, id LIMIT :limit OFFSET :offset"""),
        params,
    ).mappings().all()
    items = [StaffUserOut(id=r["id"], role=r["role"], display_name=r["display_name"], email=r["email"],
                          mobile_masked=mask_mobile(r["mobile"]) if r["mobile"] else None, status=r["status"],
                          created_at=r["created_at"]) for r in rows]
    return UserPage(items=items, total=total, limit=limit, offset=offset)
