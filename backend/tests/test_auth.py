"""Step 2: registration, sign-in, sessions, OTP and role guards (scenarios 1, 2 and the
role half of 3)."""

from __future__ import annotations

import itertools
import os
import re
import uuid

import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.routing import APIRoute

from tests.conftest import needs_db

pytestmark = needs_db

PASSWORD = "Demo@1234"
_counter = itertools.count(1)


def new_customer(**overrides) -> dict:
    """Valid registration data with a unique email, mobile and PAN."""
    n = next(_counter) + int(uuid.uuid4().int % 10_000) * 10
    body = {
        "full_name": "Asha Menon",
        "dob": "1990-05-20",
        "mobile": f"7{n:09d}"[:10],
        "email": f"asha.{uuid.uuid4().hex[:8]}@example.com",
        "pan": "ASHPM" + f"{n % 10_000:04d}" + "K",
        "pin_code": "411001",
        "password": PASSWORD,
        "confirm_password": PASSWORD,
        "consent_terms": True,
        "consent_kyc": True,
    }
    body.update(overrides)
    return body


def login(client, identifier, password=PASSWORD):
    return client.post("/api/auth/login", json={"identifier": identifier, "password": password})


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def q(url, sql, params=None):
    with psycopg.connect(url) as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


# --- scenario 1: registration ---------------------------------------------------

def test_register_creates_customer_with_masked_pan(client, seeded_once):
    body = new_customer()
    res = client.post("/api/auth/register", json=body)
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["user"]["role"] == "customer" and data["user"]["home"] == "/customer"
    profile = data["profile"]
    assert profile["pan_masked"] == body["pan"][:5] + "****" + body["pan"][-1]
    assert profile["kyc_status"] == "pending" and profile["mobile_verified"] is False
    assert profile["city"] == "Pune"
    assert body["pan"] not in res.text                      # never echoed
    assert "ss_refresh" in res.cookies                       # signed in straight away

    (enc, fp), = q(seeded_once["owner"], "SELECT pan_encrypted, pan_fingerprint FROM customer_profile p "
                                         "JOIN app_user u ON u.id = p.user_id WHERE u.email = %s", (body["email"],))
    assert body["pan"] not in enc and body["pan"] not in fp
    assert Fernet(os.environ["PAN_ENCRYPTION_KEY"].encode()).decrypt(enc.encode()).decode() == body["pan"]


def test_register_with_verified_otp_passes_kyc(client, seeded_once):
    body = new_customer()
    sent = client.post("/api/auth/otp/send", json={"mobile": body["mobile"], "purpose": "register"})
    assert sent.status_code == 201, sent.text
    cid = sent.json()["challenge_id"]
    assert client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": "000000"}).status_code == 400
    assert client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": "123456"}).json() == {"verified": True}
    res = client.post("/api/auth/register", json={**body, "otp_challenge_id": cid})
    assert res.status_code == 201, res.text
    assert res.json()["profile"]["kyc_status"] == "verified" and res.json()["profile"]["mobile_verified"] is True


def test_duplicate_email_is_rejected_clearly(client, seeded_once):
    res = client.post("/api/auth/register", json=new_customer(email="Neha.Kulkarni@example.com"))
    assert res.status_code == 409
    assert res.json()["errors"] == [{"field": "email",
                                     "message": "An account with this email already exists. Sign in instead."}]


def test_duplicate_pan_and_mobile_are_rejected(client, seeded_once):
    assert client.post("/api/auth/register", json=new_customer(pan="AQWPK4821M")).json()["code"] == "duplicate_pan"
    assert client.post("/api/auth/register", json=new_customer(mobile="9876500001")).json()["code"] == "duplicate_mobile"


# --- scenario 2: invalid data ---------------------------------------------------

def test_invalid_registration_lists_each_field_without_echoing_values(client, seeded_once):
    body = new_customer(pan="ABCDE123F", password="weakpass", confirm_password="weakpass", dob="2010-01-01")
    res = client.post("/api/auth/register", json=body)
    assert res.status_code == 422
    errors = {e["field"]: e["message"] for e in res.json()["errors"]}
    assert errors["pan"] == "PAN must have 10 characters; you entered 9."
    assert errors["password"].startswith("Password needs") and "uppercase" in errors["password"]
    assert errors["dob"] == "You must be at least 18 years old to buy a policy."
    assert "ABCDE123F" not in res.text and "weakpass" not in res.text
    assert not q(seeded_once["owner"], "SELECT 1 FROM app_user WHERE email = %s", (body["email"],))


@pytest.mark.parametrize("field,value,message", [
    ("pan", "ABCD12345F", "PAN format is 5 letters, 4 digits, then 1 letter (for example ABCDE1234F)."),
    ("pin_code", "41101", "Enter a 6-digit PIN code."),
    ("mobile", "5876500001", "Enter a 10-digit Indian mobile number starting with 6, 7, 8 or 9."),
    ("email", "not-an-email", "Enter a valid email address."),
    ("consent_kyc", False, "Consent to the KYC check is required to buy a policy."),
    ("confirm_password", "Other@1234", "Passwords do not match."),
])
def test_field_rules(client, seeded_once, field, value, message):
    res = client.post("/api/auth/register", json=new_customer(**{field: value}))
    assert res.status_code == 422
    assert {"field": field, "message": message} in res.json()["errors"]


def test_sign_up_cannot_choose_a_role(client, seeded_once):
    body = new_customer(role="admin")
    res = client.post("/api/auth/register", json=body)
    assert res.status_code == 422
    assert {"field": "role", "message": "This field is not allowed."} in res.json()["errors"]
    assert not q(seeded_once["owner"], "SELECT 1 FROM app_user WHERE email = %s", (body["email"],))


# --- sign-in --------------------------------------------------------------------

def test_login_with_email_or_mobile(client, seeded_once):
    by_email = login(client, "neha.kulkarni@example.com")
    by_mobile = login(client, "+91 98765 00001")
    assert by_email.status_code == by_mobile.status_code == 200
    assert by_email.json()["user"]["home"] == "/customer"
    assert login(client, "admin@secureshield.example").json()["user"]["home"] == "/admin"
    assert login(client, "sunil.pawar@secureshield.example").json()["user"]["home"] == "/staff"


def test_login_errors_do_not_reveal_which_field_was_wrong(client, seeded_once):
    wrong_password = login(client, "neha.kulkarni@example.com", "Wrong@1234")
    unknown_user = login(client, "nobody@example.com")
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json() == {
        "detail": "Sign-in failed. Check your details and try again.", "code": "invalid_credentials", "errors": []}
    # The audit row keeps a masked identifier only.
    rows = q(seeded_once["owner"], "SELECT details->>'identifier' FROM audit_log WHERE action = 'auth.login_failed'")
    assert ("n***@example.com",) in rows and all("nobody@" not in r[0] for r in rows)


def test_repeated_failures_lock_the_account_quietly(client, seeded_once):
    body = new_customer()
    assert client.post("/api/auth/register", json=body).status_code == 201
    for _ in range(5):
        assert login(client, body["email"], "Wrong@1234").status_code == 401
    locked = login(client, body["email"])                     # right password, still refused
    assert locked.status_code == 401 and locked.json()["code"] == "invalid_credentials"
    assert q(seeded_once["owner"], "SELECT locked_until > now() FROM app_user WHERE email = %s",
             (body["email"],))[0][0] is True


# --- sessions -------------------------------------------------------------------

def test_refresh_rotates_and_survives_a_page_reload(client, seeded_once):
    first = login(client, "priya.nair@example.com")
    old_cookie = first.cookies["ss_refresh"]
    refreshed = client.post("/api/auth/refresh")             # what the SPA does after a reload
    assert refreshed.status_code == 200
    assert refreshed.cookies["ss_refresh"] != old_cookie
    assert client.get("/api/customer/me", headers=bearer(refreshed.json()["access_token"])).status_code == 200
    # The old cookie again within the grace window: a benign race, not an attack.
    client.cookies.set("ss_refresh", old_cookie, path="/api/auth")
    assert client.post("/api/auth/refresh").status_code == 409


def test_refresh_token_reuse_revokes_the_whole_sign_in(client, seeded_once, settings_override):
    settings_override(REFRESH_REUSE_GRACE_SECONDS="0")
    first = login(client, "priya.nair@example.com")
    old_cookie, access = first.cookies["ss_refresh"], first.json()["access_token"]
    assert client.post("/api/auth/refresh").status_code == 200
    client.cookies.set("ss_refresh", old_cookie, path="/api/auth")   # stolen, replayed
    assert client.post("/api/auth/refresh").status_code == 401
    assert client.get("/api/customer/me", headers=bearer(access)).status_code == 401
    assert q(seeded_once["owner"], "SELECT count(*) FROM audit_log WHERE action = 'auth.refresh_reuse_detected'")[0][0] >= 1


def test_logout_ends_access_and_refresh(client, seeded_once):
    res = login(client, "neha.kulkarni@example.com")
    access = res.json()["access_token"]
    assert client.post("/api/auth/logout", headers=bearer(access)).status_code == 204
    assert client.get("/api/customer/me", headers=bearer(access)).status_code == 401
    assert client.post("/api/auth/refresh").status_code == 401


def test_bad_or_missing_tokens(client, seeded_once):
    assert client.get("/api/customer/me").json()["code"] == "not_authenticated"
    assert client.get("/api/customer/me", headers=bearer("not.a.jwt")).json()["code"] == "token_invalid"


# --- scenario 3 (role half): every role router is guarded ------------------------

def _guarded_routes(app):
    for route in app.routes:
        if isinstance(route, APIRoute):
            for prefix in ("/api/customer", "/api/staff", "/api/admin"):
                if route.path.startswith(prefix):
                    path = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), route.path)
                    for method in route.methods:
                        yield prefix, method, path


def test_every_role_route_is_guarded(client, seeded_once):
    # One sign-in per role. Several staff sign-ins, because /api/staff is guarded again
    # inside the router: the claims queue is for claims staff, the referral queue for an
    # underwriter. So a staff route only has to admit *some* staff role, not every one.
    tokens = {
        "customer": login(client, "neha.kulkarni@example.com").json()["access_token"],
        "underwriter": login(client, "meena.iyer@secureshield.example").json()["access_token"],
        "claims_officer": login(client, "sunil.pawar@secureshield.example").json()["access_token"],
        "senior_claims_manager": login(client, "rahul.verma@secureshield.example").json()["access_token"],
        "admin": login(client, "admin@secureshield.example").json()["access_token"],
    }
    allowed = {
        "/api/customer": {"customer"},
        "/api/staff": {"underwriter", "claims_officer", "senior_claims_manager"},
        "/api/admin": {"admin"},
    }
    routes = list(_guarded_routes(client.app))
    assert routes, "no role routes found"
    for prefix, method, path in routes:
        assert client.request(method, path).status_code == 401, (method, path)
        admitted = []
        for who, token in tokens.items():
            code = client.request(method, path, headers=bearer(token)).status_code
            if who in allowed[prefix]:
                if code != 403:
                    admitted.append(who)
            else:
                assert code == 403, (who, method, path, code)
        assert admitted, ("no role of the right kind may reach it", prefix, method, path)


def test_customer_profile_shows_kyc_and_masked_pan(client, seeded_once):
    token = login(client, "neha.kulkarni@example.com").json()["access_token"]
    res = client.get("/api/customer/me", headers=bearer(token))
    assert res.json()["pan_masked"] == "AQWPK****M" and res.json()["kyc_status"] == "verified"
    assert "AQWPK4821M" not in res.text


def test_mobile_verification_after_sign_up(client, seeded_once):
    body = new_customer()
    token = client.post("/api/auth/register", json=body).json()["access_token"]
    cid = client.post("/api/auth/otp/send", json={"mobile": body["mobile"], "purpose": "mobile_verify"}).json()["challenge_id"]
    assert client.post("/api/customer/me/mobile/verify", json={"challenge_id": cid},
                       headers=bearer(token)).status_code == 400          # code not entered yet
    client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": "123456"})
    res = client.post("/api/customer/me/mobile/verify", json={"challenge_id": cid}, headers=bearer(token))
    assert res.json()["kyc_status"] == "verified" and res.json()["mobile_verified"] is True


# --- staff accounts ---------------------------------------------------------------

def test_only_admin_creates_staff(client, seeded_once):
    admin = login(client, "admin@secureshield.example").json()["access_token"]
    customer = login(client, "neha.kulkarni@example.com").json()["access_token"]
    body = {"email": f"officer.{uuid.uuid4().hex[:6]}@secureshield.example", "display_name": "Kiran Rao",
            "role": "claims_officer", "password": PASSWORD}
    assert client.post("/api/admin/staff", json=body, headers=bearer(customer)).status_code == 403
    created = client.post("/api/admin/staff", json=body, headers=bearer(admin))
    assert created.status_code == 201 and created.json()["home"] == "/staff"
    as_customer = client.post("/api/admin/staff", json={**body, "email": "x@secureshield.example", "role": "customer"},
                              headers=bearer(admin))
    assert as_customer.status_code == 422
    listing = client.get("/api/admin/users?role=staff", headers=bearer(admin)).json()
    assert body["email"] in {u["email"] for u in listing["items"]}


def test_otp_adapter_fail_switch(client, seeded_once, settings_override):
    settings_override(OTP_ADAPTER_MODE="fail")
    res = client.post("/api/auth/otp/send", json={"mobile": "7000000999", "purpose": "register"})
    assert res.status_code == 503 and res.json()["code"] == "otp_unavailable"


def test_audit_chain_still_verifies(seeded_once):
    assert q(seeded_once["app"], "SELECT ok FROM audit_log_verify()")[0][0] is True
