"""Sign-up, sign-in, refresh-token sessions and OTP. All functions take the request's
connection, so every write (and its audit row) shares the request transaction."""

from __future__ import annotations

import ipaddress
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import Connection, text

from app.audit.service import record
from app.auth.schemas import (
    ROLE_HOME,
    CustomerProfileOut,
    RegisterRequest,
    StaffCreateRequest,
    UserOut,
    normalise_mobile,
)
from app.core.clock import age_on, today
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.masking import mask_identifier, mask_mobile
from app.core.security import (
    burn_password_check,
    create_access_token,
    encrypt_pan,
    hash_password,
    keyed_hash,
    mask_pan,
    new_refresh_token,
    pan_fingerprint,
    sha256_hex,
    verify_password,
)
from app.notifications.sms import OtpUnavailable, get_sms_adapter

GENERIC_LOGIN_ERROR = "Sign-in failed. Check your details and try again."
SESSION_EXPIRED = "Your session has ended. Please sign in again."
OTP_TTL = timedelta(minutes=5)
OTP_VALID_FOR_SIGNUP = timedelta(minutes=30)
OTP_SENDS_PER_HOUR = 5


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ip(value: str | None) -> str | None:
    try:
        return str(ipaddress.ip_address(value)) if value else None
    except ValueError:
        return None


@dataclass
class IssuedSession:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime
    user: UserOut


# --- helpers -----------------------------------------------------------------

def _user_out(row) -> UserOut:
    return UserOut(id=row["id"], role=row["role"], display_name=row["display_name"],
                   email=row["email"], home=ROLE_HOME[row["role"]])


def _issue(conn: Connection, user_row, *, family_id: uuid.UUID | None, ip: str | None,
           user_agent: str | None) -> tuple[uuid.UUID, IssuedSession]:
    settings = get_settings()
    raw = new_refresh_token()
    expires_at = _now() + timedelta(days=settings.refresh_token_days)
    session_id = conn.execute(
        text("""INSERT INTO user_session (user_id, family_id, refresh_token_hash, expires_at,
                                          user_agent, ip_address)
                VALUES (:uid, :fid, :hash, :exp, :ua, CAST(:ip AS inet)) RETURNING id"""),
        {"uid": user_row["id"], "fid": family_id or uuid.uuid4(), "hash": sha256_hex(raw),
         "exp": expires_at, "ua": (user_agent or "")[:300] or None, "ip": _ip(ip)},
    ).scalar_one()
    access, ttl = create_access_token(user_row["id"], user_row["role"], session_id)
    return session_id, IssuedSession(access, ttl, raw, expires_at, _user_out(user_row))


def customer_profile(conn: Connection, user_id: uuid.UUID) -> CustomerProfileOut:
    row = conn.execute(
        text("""SELECT p.full_name, p.dob, u.email, u.mobile, u.mobile_verified_at, p.pan_masked,
                       p.pin_code, p.city, p.state, p.kyc_status, p.renewal_reminders_opt_in, u.created_at
                FROM customer_profile p JOIN app_user u ON u.id = p.user_id
                WHERE p.user_id = :uid"""),
        {"uid": user_id},
    ).mappings().one()
    return CustomerProfileOut(
        full_name=row["full_name"], dob=row["dob"], age=age_on(row["dob"], today()),
        email=row["email"], mobile=row["mobile"], mobile_verified=row["mobile_verified_at"] is not None,
        pan_masked=row["pan_masked"], pin_code=row["pin_code"], city=row["city"], state=row["state"],
        kyc_status=row["kyc_status"], renewal_reminders_opt_in=row["renewal_reminders_opt_in"],
        customer_since=row["created_at"],
    )


# --- registration -------------------------------------------------------------

def register_customer(conn: Connection, req: RegisterRequest, *, ip: str | None,
                      user_agent: str | None) -> tuple[IssuedSession, CustomerProfileOut]:
    if conn.execute(text("SELECT 1 FROM app_user WHERE lower(email) = :e"), {"e": req.email}).first():
        raise AppError(409, "An account with this email already exists. Sign in instead.",
                       code="duplicate_email", field="email")
    if conn.execute(text("SELECT 1 FROM app_user WHERE mobile = :m"), {"m": req.mobile}).first():
        raise AppError(409, "This mobile number is already registered. Sign in instead.",
                       code="duplicate_mobile", field="mobile")
    fingerprint = pan_fingerprint(req.pan)
    if conn.execute(text("SELECT 1 FROM customer_profile WHERE pan_fingerprint = :f"), {"f": fingerprint}).first():
        raise AppError(409, "This PAN is already linked to an account.", code="duplicate_pan", field="pan")

    mobile_verified = False
    if req.otp_challenge_id:
        ok = conn.execute(
            text("""SELECT 1 FROM otp_challenge
                    WHERE id = :id AND mobile = :m AND purpose = 'register'
                      AND verified_at IS NOT NULL AND verified_at > :since"""),
            {"id": req.otp_challenge_id, "m": req.mobile, "since": _now() - OTP_VALID_FOR_SIGNUP},
        ).first()
        if not ok:
            raise AppError(400, "Mobile verification has expired. Request a new code.",
                           code="otp_not_verified", field="mobile")
        mobile_verified = True

    # Simulated KYC: PAN format and age are already validated; the check passes once the
    # mobile is OTP-verified. Until then the profile stays Pending.
    kyc_status = "verified" if mobile_verified else "pending"
    region = conn.execute(text("SELECT city, state FROM pin_region WHERE prefix = :p"),
                          {"p": req.pin_code[:3]}).mappings().first()

    user = conn.execute(
        text("""INSERT INTO app_user (role, email, mobile, display_name, password_hash, mobile_verified_at)
                VALUES ('customer', :email, :mobile, :name, :pw, CASE WHEN :mv THEN now() END)
                RETURNING id, role, display_name, email"""),
        {"email": req.email, "mobile": req.mobile, "name": req.full_name,
         "pw": hash_password(req.password), "mv": mobile_verified},
    ).mappings().one()
    conn.execute(
        text("""INSERT INTO customer_profile (user_id, full_name, dob, pan_encrypted, pan_masked, pan_fingerprint,
                                             pin_code, city, state, kyc_status, kyc_verified_at,
                                             consent_terms_at, consent_kyc_at, renewal_reminders_opt_in)
                VALUES (:uid, :name, :dob, :enc, :masked, :fp, :pin, :city, :state, :kyc,
                        CASE WHEN :kyc = 'verified' THEN now() END, now(), now(), :reminders)"""),
        {"uid": user["id"], "name": req.full_name, "dob": req.dob, "enc": encrypt_pan(req.pan),
         "masked": mask_pan(req.pan), "fp": fingerprint, "pin": req.pin_code,
         "city": region["city"] if region else None, "state": region["state"] if region else None,
         "kyc": kyc_status, "reminders": req.renewal_reminders_opt_in},
    )
    record(conn, action="user.registered", entity="app_user", entity_id=user["id"],
           actor_id=user["id"], actor_role="customer",
           details={"kyc_status": kyc_status, "mobile_verified": mobile_verified})
    _, issued = _issue(conn, user, family_id=None, ip=ip, user_agent=user_agent)
    return issued, customer_profile(conn, user["id"])


def create_staff(conn: Connection, req: StaffCreateRequest, *, admin_id: uuid.UUID) -> UserOut:
    if conn.execute(text("SELECT 1 FROM app_user WHERE lower(email) = :e"), {"e": req.email}).first():
        raise AppError(409, "An account with this email already exists.", code="duplicate_email", field="email")
    if req.mobile and conn.execute(text("SELECT 1 FROM app_user WHERE mobile = :m"), {"m": req.mobile}).first():
        raise AppError(409, "This mobile number is already registered.", code="duplicate_mobile", field="mobile")
    row = conn.execute(
        text("""INSERT INTO app_user (role, email, mobile, display_name, password_hash)
                VALUES (:role, :email, :mobile, :name, :pw) RETURNING id, role, display_name, email"""),
        {"role": req.role, "email": req.email, "mobile": req.mobile, "name": req.display_name,
         "pw": hash_password(req.password)},
    ).mappings().one()
    record(conn, action="staff.created", entity="app_user", entity_id=row["id"],
           actor_id=admin_id, actor_role="admin", details={"role": req.role})
    return _user_out(row)


# --- sign-in -----------------------------------------------------------------

def login(conn: Connection, identifier: str, password: str, *, ip: str | None,
          user_agent: str | None) -> IssuedSession | None:
    """Returns None for every kind of failure; the caller answers with one generic message."""
    settings = get_settings()
    ident = identifier.strip()
    if "@" in ident:
        where, value = "lower(email) = :v", ident.lower()
    else:
        where, value = "mobile = :v", normalise_mobile(ident)
    user = conn.execute(
        text(f"""SELECT id, role, display_name, email, password_hash, status, failed_login_count, locked_until
                 FROM app_user WHERE {where} FOR UPDATE"""),
        {"v": value},
    ).mappings().first()

    def fail(reason: str, user_id=None) -> None:
        record(conn, action="auth.login_failed", entity="app_user", entity_id=user_id,
               details={"identifier": mask_identifier(ident), "reason": reason, "ip": _ip(ip)})

    if user is None:
        burn_password_check(password)
        fail("unknown_account")
        return None
    if user["locked_until"] and user["locked_until"] > _now():
        burn_password_check(password)
        fail("locked", user["id"])
        return None
    if user["status"] != "active":
        burn_password_check(password)
        fail("inactive", user["id"])
        return None
    if not verify_password(password, user["password_hash"]):
        failures = user["failed_login_count"] + 1
        locked = failures >= settings.login_max_failures
        conn.execute(
            text("""UPDATE app_user SET failed_login_count = :n, locked_until = :until WHERE id = :id"""),
            {"n": 0 if locked else failures,
             "until": _now() + timedelta(minutes=settings.login_lock_minutes) if locked else None,
             "id": user["id"]},
        )
        fail("locked_after_failures" if locked else "bad_password", user["id"])
        return None

    conn.execute(
        text("""UPDATE app_user SET failed_login_count = 0, locked_until = NULL, last_login_at = now()
                WHERE id = :id"""),
        {"id": user["id"]},
    )
    session_id, issued = _issue(conn, user, family_id=None, ip=ip, user_agent=user_agent)
    record(conn, action="auth.login_succeeded", entity="user_session", entity_id=session_id,
           actor_id=user["id"], actor_role=user["role"], details={"ip": _ip(ip)})
    return issued


class RefreshRace(Exception):
    """A just-rotated token arrived again within the grace window."""


def refresh(conn: Connection, raw_token: str, *, ip: str | None, user_agent: str | None) -> IssuedSession | None:
    """Rotate a refresh token. None = rejected (the caller commits, then answers 401)."""
    settings = get_settings()
    row = conn.execute(
        text("""SELECT s.id, s.family_id, s.expires_at, s.revoked_at, s.revoked_reason,
                       u.id AS user_id, u.role, u.display_name, u.email, u.status
                FROM user_session s JOIN app_user u ON u.id = s.user_id
                WHERE s.refresh_token_hash = :h FOR UPDATE OF s"""),
        {"h": sha256_hex(raw_token)},
    ).mappings().first()
    if row is None:
        return None
    if row["revoked_at"] is not None:
        if row["revoked_reason"] == "rotated":
            if _now() - row["revoked_at"] <= timedelta(seconds=settings.refresh_reuse_grace_seconds):
                raise RefreshRace
            revoke_family(conn, row["family_id"], reason="reuse_detected")
            record(conn, action="auth.refresh_reuse_detected", entity="user_session", entity_id=row["id"],
                   actor_id=row["user_id"], actor_role=row["role"], details={"ip": _ip(ip)})
        return None
    if row["expires_at"] <= _now():
        conn.execute(text("UPDATE user_session SET revoked_at = now(), revoked_reason = 'expired' WHERE id = :id"),
                     {"id": row["id"]})
        return None
    if row["status"] != "active":
        revoke_family(conn, row["family_id"], reason="admin")
        return None

    user = {"id": row["user_id"], "role": row["role"], "display_name": row["display_name"], "email": row["email"]}
    new_id, issued = _issue(conn, user, family_id=row["family_id"], ip=ip, user_agent=user_agent)
    conn.execute(
        text("""UPDATE user_session SET revoked_at = now(), revoked_reason = 'rotated', replaced_by = :new,
                                        last_used_at = now()
                WHERE id = :id"""),
        {"new": new_id, "id": row["id"]},
    )
    return issued


def revoke_family(conn: Connection, family_id: uuid.UUID, *, reason: str) -> None:
    conn.execute(
        text("""UPDATE user_session SET revoked_at = now(), revoked_reason = :r
                WHERE family_id = :f AND revoked_at IS NULL"""),
        {"f": family_id, "r": reason},
    )


def logout(conn: Connection, *, raw_token: str | None, session_id: uuid.UUID | None) -> None:
    """End this sign-in everywhere it was rotated to (all sessions of the family)."""
    row = None
    if raw_token:
        row = conn.execute(text("SELECT id, family_id, user_id FROM user_session WHERE refresh_token_hash = :h"),
                           {"h": sha256_hex(raw_token)}).mappings().first()
    if row is None and session_id:
        row = conn.execute(text("SELECT id, family_id, user_id FROM user_session WHERE id = :id"),
                           {"id": session_id}).mappings().first()
    if row is None:
        return
    revoke_family(conn, row["family_id"], reason="logout")
    record(conn, action="auth.logout", entity="user_session", entity_id=row["id"], actor_id=row["user_id"])


# --- OTP -----------------------------------------------------------------------

def send_otp(conn: Connection, mobile: str, purpose: str) -> uuid.UUID:
    sent = conn.execute(
        text("SELECT count(*) FROM otp_challenge WHERE mobile = :m AND created_at > now() - interval '1 hour'"),
        {"m": mobile},
    ).scalar_one()
    if sent >= OTP_SENDS_PER_HOUR:
        raise AppError(429, "Too many codes requested. Try again in an hour.", code="otp_rate_limited",
                       field="mobile")
    if purpose == "register" and conn.execute(text("SELECT 1 FROM app_user WHERE mobile = :m"), {"m": mobile}).first():
        raise AppError(409, "This mobile number is already registered. Sign in instead.",
                       code="duplicate_mobile", field="mobile")
    adapter = get_sms_adapter()
    code = adapter.issue_code()
    challenge_id = uuid.uuid4()
    try:
        adapter.send_otp(mobile, code)
    except OtpUnavailable:
        raise AppError(503, "We could not send a code right now. Please try again in a few minutes.",
                       code="otp_unavailable") from None
    conn.execute(
        text("""INSERT INTO otp_challenge (id, mobile, purpose, code_hash, expires_at)
                VALUES (:id, :m, :p, :h, :exp)"""),
        {"id": challenge_id, "m": mobile, "p": purpose, "h": keyed_hash(f"{challenge_id}:{code}"),
         "exp": _now() + OTP_TTL},
    )
    record(conn, action="otp.sent", entity="otp_challenge", entity_id=challenge_id,
           details={"mobile": mask_mobile(mobile), "purpose": purpose})
    return challenge_id


def verify_otp(conn: Connection, challenge_id: uuid.UUID, code: str) -> bool:
    """True when verified. Wrong codes are counted; the caller commits before answering."""
    row = conn.execute(
        text("""SELECT id, code_hash, attempts, max_attempts, expires_at, verified_at FROM otp_challenge
                WHERE id = :id FOR UPDATE"""),
        {"id": challenge_id},
    ).mappings().first()
    if row is None or row["expires_at"] <= _now() or row["attempts"] >= row["max_attempts"]:
        return False
    if row["verified_at"] is not None:
        return True
    if keyed_hash(f"{challenge_id}:{code}") != row["code_hash"]:
        conn.execute(text("UPDATE otp_challenge SET attempts = attempts + 1 WHERE id = :id"), {"id": challenge_id})
        return False
    conn.execute(text("UPDATE otp_challenge SET verified_at = now() WHERE id = :id"), {"id": challenge_id})
    return True


def confirm_customer_mobile(conn: Connection, user_id: uuid.UUID, challenge_id: uuid.UUID) -> None:
    """Mark the signed-in customer's own mobile verified (and pass simulated KYC)."""
    ok = conn.execute(
        text("""SELECT 1 FROM otp_challenge c JOIN app_user u ON u.mobile = c.mobile
                WHERE c.id = :cid AND u.id = :uid AND c.purpose = 'mobile_verify'
                  AND c.verified_at IS NOT NULL AND c.verified_at > :since"""),
        {"cid": challenge_id, "uid": user_id, "since": _now() - OTP_VALID_FOR_SIGNUP},
    ).first()
    if not ok:
        raise AppError(400, "Verify the code sent to your registered mobile first.", code="otp_not_verified",
                       field="challenge_id")
    conn.execute(text("UPDATE app_user SET mobile_verified_at = coalesce(mobile_verified_at, now()) WHERE id = :id"),
                 {"id": user_id})
    conn.execute(
        text("""UPDATE customer_profile SET kyc_status = 'verified', kyc_verified_at = coalesce(kyc_verified_at, now())
                WHERE user_id = :id"""),
        {"id": user_id},
    )
    record(conn, action="kyc.verified", entity="app_user", entity_id=user_id, actor_id=user_id,
           actor_role="customer", details={"method": "mobile_otp"})
