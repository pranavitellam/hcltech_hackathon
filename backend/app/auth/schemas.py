"""Request and response models for sign-up, sign-in and accounts.

Field rules mirror frontend/src/shared/validation.js; the server is the authority.
Every message is written for the customer, and none of them repeats the value entered.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, ValidationInfo, field_validator

from app.core.clock import age_on, today

STAFF_ROLES = ("claims_officer", "senior_claims_manager", "underwriter")
ROLE_HOME = {
    "customer": "/customer",
    "claims_officer": "/staff",
    "senior_claims_manager": "/staff",
    "underwriter": "/staff",
    "admin": "/admin",
}

_NAME = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,119}$")
_PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_PIN = re.compile(r"^[1-9][0-9]{5}$")
_MOBILE = re.compile(r"^[6-9][0-9]{9}$")

MIN_AGE = 18
MAX_AGE = 100


def normalise_mobile(value: str) -> str:
    digits = re.sub(r"[\s-]", "", value)
    if digits.startswith("+91"):
        digits = digits[3:]
    elif len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits


def check_mobile(value: str) -> str:
    value = normalise_mobile(value)
    if not _MOBILE.match(value):
        raise ValueError("Enter a 10-digit Indian mobile number starting with 6, 7, 8 or 9.")
    return value


def check_password_strength(value: str) -> str:
    missing = []
    if len(value) < 8:
        missing.append("at least 8 characters")
    if not re.search(r"[A-Z]", value):
        missing.append("an uppercase letter")
    if not re.search(r"[a-z]", value):
        missing.append("a lowercase letter")
    if not re.search(r"[0-9]", value):
        missing.append("a number")
    if not re.search(r"[^A-Za-z0-9]", value):
        missing.append("a symbol")
    if missing:
        raise ValueError("Password needs " + ", ".join(missing[:-1]) + (" and " if len(missing) > 1 else "")
                         + missing[-1] + ".")
    if len(value) > 64:
        raise ValueError("Password can be at most 64 characters.")
    return value


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterRequest(_Strict):
    """Public sign-up. There is deliberately no role field: sign-up always creates a customer."""

    full_name: str
    dob: date
    mobile: str
    email: EmailStr
    pan: str
    pin_code: str
    password: str
    confirm_password: str
    consent_terms: bool
    consent_kyc: bool
    renewal_reminders_opt_in: bool = False
    otp_challenge_id: uuid.UUID | None = None

    @field_validator("full_name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = re.sub(r"\s+", " ", v)
        if not _NAME.match(v):
            raise ValueError("Enter your full name as on your PAN card (letters, spaces, . ' and - only).")
        return v

    @field_validator("dob")
    @classmethod
    def _dob(cls, v: date) -> date:
        now = today()
        if v >= now:
            raise ValueError("Date of birth must be in the past.")
        age = age_on(v, now)
        if age < MIN_AGE:
            raise ValueError("You must be at least 18 years old to buy a policy.")
        if age > MAX_AGE:
            raise ValueError("Check the date of birth.")
        return v

    @field_validator("mobile")
    @classmethod
    def _mobile(cls, v: str) -> str:
        return check_mobile(v)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return v.lower()

    @field_validator("pan")
    @classmethod
    def _pan(cls, v: str) -> str:
        v = v.replace(" ", "").upper()
        if len(v) != 10:
            raise ValueError(f"PAN must have 10 characters; you entered {len(v)}.")
        if not _PAN.match(v):
            raise ValueError("PAN format is 5 letters, 4 digits, then 1 letter (for example ABCDE1234F).")
        return v

    @field_validator("pin_code")
    @classmethod
    def _pin(cls, v: str) -> str:
        if not _PIN.match(v):
            raise ValueError("Enter a 6-digit PIN code.")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        return check_password_strength(v)

    @field_validator("confirm_password")
    @classmethod
    def _confirm(cls, v: str, info: ValidationInfo) -> str:
        if "password" in info.data and v != info.data["password"]:
            raise ValueError("Passwords do not match.")
        return v

    @field_validator("consent_terms")
    @classmethod
    def _terms(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Accept the terms and privacy policy to continue.")
        return v

    @field_validator("consent_kyc")
    @classmethod
    def _kyc(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Consent to the KYC check is required to buy a policy.")
        return v


class LoginRequest(_Strict):
    identifier: str          # email or mobile
    password: str

    @field_validator("identifier")
    @classmethod
    def _identifier(cls, v: str) -> str:
        if not 3 <= len(v) <= 254:
            raise ValueError("Enter your email or mobile number.")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        if not v or len(v) > 128:
            raise ValueError("Enter your password.")
        return v


class OtpSendRequest(_Strict):
    mobile: str
    purpose: Literal["register", "mobile_verify"]

    @field_validator("mobile")
    @classmethod
    def _mobile(cls, v: str) -> str:
        return check_mobile(v)


class OtpVerifyRequest(_Strict):
    challenge_id: uuid.UUID
    code: str

    @field_validator("code")
    @classmethod
    def _code(cls, v: str) -> str:
        if not re.fullmatch(r"\d{6}", v):
            raise ValueError("Enter the 6-digit code.")
        return v


class MobileVerifyRequest(_Strict):
    challenge_id: uuid.UUID


class PreferencesUpdate(_Strict):
    renewal_reminders_opt_in: bool


class StaffCreateRequest(_Strict):
    email: EmailStr
    display_name: str
    role: Literal["claims_officer", "senior_claims_manager", "underwriter", "admin"]
    password: str
    mobile: str | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return v.lower()

    @field_validator("display_name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not _NAME.match(v):
            raise ValueError("Enter a name (letters, spaces, . ' and - only).")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        return check_password_strength(v)

    @field_validator("mobile")
    @classmethod
    def _mobile(cls, v: str | None) -> str | None:
        return check_mobile(v) if v else None


# --- responses ---------------------------------------------------------------

class UserOut(BaseModel):
    id: uuid.UUID
    role: str
    display_name: str
    email: str
    home: str


class CustomerProfileOut(BaseModel):
    full_name: str
    dob: date
    age: int
    email: str
    mobile: str
    mobile_verified: bool
    pan_masked: str
    pin_code: str
    city: str | None
    state: str | None
    kyc_status: Literal["pending", "verified"]
    renewal_reminders_opt_in: bool
    customer_since: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserOut


class RegisterResponse(TokenResponse):
    profile: CustomerProfileOut


class OtpSendResponse(BaseModel):
    challenge_id: uuid.UUID
    expires_in: int
    sandbox_hint: str


class OtpVerifyResponse(BaseModel):
    verified: bool


class StaffUserOut(BaseModel):
    id: uuid.UUID
    role: str
    display_name: str
    email: str
    mobile_masked: str | None
    status: str
    created_at: datetime


class UserPage(BaseModel):
    items: list[StaffUserOut]
    total: int
    limit: int
    offset: int
