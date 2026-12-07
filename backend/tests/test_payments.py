"""Payment, policy issue and free-look cancellation (scenarios 10 and 11, SS-E1 to SS-E5).

The payment and policy routers are not yet listed in core.routing, so the client fixture
here mounts them on a fresh app.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.test_underwriting import FULL_FORM, member, saved_quote, token_for

TOTAL = "23296.00"
POLICY_NO = "POL-HF-26-004581"


@pytest.fixture
def client(db_env):
    from fastapi.testclient import TestClient

    from app.core import routing
    from app.main import create_app
    from app.payments import routes as payment_routes
    from app.policies import routes as policy_routes

    saved = list(routing.CUSTOMER_MODULES)
    for router in (payment_routes.customer, policy_routes.customer):
        if router not in routing.CUSTOMER_MODULES:
            routing.CUSTOMER_MODULES.append(router)
    try:
        app = create_app()
        app.include_router(payment_routes.public)
        yield TestClient(app)
    finally:
        routing.CUSTOMER_MODULES[:] = saved


def key() -> str:
    return str(uuid.uuid4())


def accepted_proposal(client, headers, members=None):
    ref = saved_quote(client, headers)
    no = client.post("/api/customer/proposals", headers=headers,
                     json={"quote_ref": ref}).json()["proposal_no"]
    members = members or [member("Neha Kulkarni", "self", 35),
                          member("Aditya Kulkarni", "spouse", 33, [("hypertension", 2023)]),
                          member("Aarav Kulkarni", "son", 6)]
    r = client.patch(f"/api/customer/proposals/{no}", headers=headers,
                     json={**FULL_FORM, "members": members})
    assert r.status_code == 200, r.text
    submitted = client.post(f"/api/customer/proposals/{no}/submit", headers=headers)
    assert submitted.status_code == 200, submitted.text
    return no, submitted.json()["status"]


def pay(client, headers, no, k, method="upi", **extra):
    body = {"proposal_no": no, "method": method, **extra}
    if method == "upi":
        body.setdefault("vpa", "neha.kulkarni@okbank")
    return client.post("/api/customer/payments", headers={**headers, "Idempotency-Key": k}, json=body)


def audit_ok(url) -> bool:
    with psycopg.connect(url) as c:
        return c.execute("SELECT bool_and(ok) FROM audit_log_verify()").fetchone()[0]


# --- Scenarios 10 and 11: the demo numbers ------------------------------------------------

def test_scenario11_payment_issues_the_policy(client, seeded):
    h = token_for(client)
    no, status = accepted_proposal(client, h)
    assert status == "accepted"

    r = pay(client, h, no, key())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "succeeded"
    assert body["amount"] == TOTAL
    assert body["policy_no"] == POLICY_NO
    assert (body["start_date"], body["end_date"]) == ("2026-11-26", "2027-11-25")
    assert body["free_look_end"] == "2026-12-25"
    assert body["payer_ref_masked"] == "ne***@okbank"

    policy = client.get(f"/api/customer/policies/{POLICY_NO}", headers=h).json()
    assert policy["premium_paid"] == TOTAL
    assert policy["sum_insured"] == "1000000.00"
    assert policy["plan_name"] == "Family Shield" and policy["insurer"] == "Bluecrest General"
    assert policy["wording_version"] == "2026.1"
    assert policy["display_status"] == "Starts on 26 Nov 2026"
    assert policy["status"] == "active" and policy["in_free_look"] is True
    assert policy["nominee_name"] == "Aditya Kulkarni" and policy["nominee_relationship"] == "spouse"
    assert [m["name"] for m in policy["members"]] == ["Neha Kulkarni", "Aditya Kulkarni",
                                                      "Aarav Kulkarni"]
    assert policy["proposal_no"] == no

    listed = client.get("/api/customer/policies", headers=h).json()
    assert listed[0]["policy_no"] == POLICY_NO   # newest first, ahead of the seeded policy

    assert client.get(f"/api/customer/proposals/{no}", headers=h).json()["status"] == "paid"

    with psycopg.connect(seeded["owner"]) as c:
        payments = c.execute("SELECT status, amount, payer_ref_masked FROM payment").fetchall()
        actions = [r[0] for r in c.execute(
            "SELECT action FROM audit_log WHERE action LIKE 'payment.%' OR action LIKE 'policy.%' "
            "ORDER BY id").fetchall()]
        notes = c.execute("SELECT template FROM notification WHERE template = 'policy_issued'").fetchall()
        ok = c.execute("SELECT bool_and(ok) FROM audit_log_verify()").fetchone()[0]
    assert len(payments) == 1 and payments[0][0] == "succeeded"
    assert actions == ["payment.succeeded", "policy.issued"] or actions == ["policy.issued",
                                                                            "payment.succeeded"]
    assert len(notes) == 1 and ok


def test_sandbox_banner_details(client, seeded):
    body = client.get("/api/payments/sandbox").json()
    assert body["test_upi_id"] == "neha.kulkarni@okbank" and body["sandbox"] is True


# --- Idempotency ----------------------------------------------------------------------------

def test_double_click_takes_one_payment_and_issues_one_policy(client, seeded):
    h = token_for(client)
    no, _ = accepted_proposal(client, h)
    k = key()

    first = pay(client, h, no, k)
    second = pay(client, h, no, k)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json() == second.json()

    with psycopg.connect(seeded["owner"]) as c:
        assert c.execute("SELECT count(*) FROM payment").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM policy WHERE proposal_id IS NOT NULL"
                         ).fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM audit_log WHERE action = 'policy.issued'"
                         ).fetchone()[0] == 1
    assert audit_ok(seeded["owner"])


def test_same_key_different_body_is_refused(client, seeded):
    h = token_for(client)
    no, _ = accepted_proposal(client, h)
    k = key()
    assert pay(client, h, no, k).status_code == 200
    clash = pay(client, h, no, k, method="card")
    assert clash.status_code == 409 and clash.json()["code"] == "idempotency_conflict"


def test_the_idempotency_key_header_is_required(client, seeded):
    h = token_for(client)
    no, _ = accepted_proposal(client, h)
    r = client.post("/api/customer/payments", headers=h,
                    json={"proposal_no": no, "method": "upi", "vpa": "neha.kulkarni@okbank"})
    assert r.status_code == 400 and r.json()["code"] == "idempotency_key_required"
    short = pay(client, h, no, "abc")
    assert short.status_code == 400


# --- A declined payment, then a successful retry ---------------------------------------------

def test_declined_payment_issues_no_policy_and_can_be_retried(client, seeded, settings_override):
    h = token_for(client)
    no, _ = accepted_proposal(client, h)

    settings_override(PAYMENT_ADAPTER_MODE="fail")
    declined = pay(client, h, no, key())
    assert declined.status_code == 402
    assert declined.json()["code"] == "payment_declined"
    assert "try again" in declined.json()["detail"]

    with psycopg.connect(seeded["owner"]) as c:
        rows = c.execute("SELECT status FROM payment").fetchall()
        assert rows == [("failed",)]
        assert c.execute("SELECT count(*) FROM policy WHERE proposal_id IS NOT NULL"
                         ).fetchone()[0] == 0
    assert client.get(f"/api/customer/proposals/{no}", headers=h).json()["status"] == "accepted"
    assert all(p["proposal_no"] is None
               for p in client.get("/api/customer/policies", headers=h).json())

    settings_override(PAYMENT_ADAPTER_MODE="success")
    ok = pay(client, h, no, key())
    assert ok.status_code == 200, ok.text
    assert ok.json()["policy_no"] == POLICY_NO

    with psycopg.connect(seeded["owner"]) as c:
        statuses = sorted(r[0] for r in c.execute("SELECT status FROM payment").fetchall())
        assert statuses == ["failed", "succeeded"]
    assert audit_ok(seeded["owner"])


# --- Only an accepted proposal can be paid for -------------------------------------------------

def test_a_referred_proposal_cannot_be_paid_for(client, seeded):
    h = token_for(client)
    no, status = accepted_proposal(client, h, [
        member("Neha Kulkarni", "self", 35),
        member("Aditya Kulkarni", "spouse", 33, [("heart_disease", 2024)]),
        member("Aarav Kulkarni", "son", 6)])
    assert status == "referred"
    r = pay(client, h, no, key())
    assert r.status_code == 409 and r.json()["code"] == "not_payable"
    assert "underwriter" in r.json()["detail"]


def test_a_declined_proposal_cannot_be_paid_for(client, seeded):
    h = token_for(client)
    no, status = accepted_proposal(client, h, [
        member("Neha Kulkarni", "self", 35), member("Ramesh Kulkarni", "spouse", 70),
        member("Aarav Kulkarni", "son", 6)])
    assert status == "declined"
    r = pay(client, h, no, key())
    assert r.status_code == 409 and r.json()["code"] == "not_payable"


def test_paying_a_second_time_with_a_new_key_is_refused(client, seeded):
    h = token_for(client)
    no, _ = accepted_proposal(client, h)
    assert pay(client, h, no, key()).status_code == 200
    again = pay(client, h, no, key())
    assert again.status_code == 409 and again.json()["code"] == "not_payable"
    assert "already been paid" in again.json()["detail"]


# --- Privacy ------------------------------------------------------------------------------------

def test_policies_are_private_to_their_customer(client, seeded):
    h = token_for(client)
    no, _ = accepted_proposal(client, h)
    assert pay(client, h, no, key()).status_code == 200

    priya = token_for(client, "priya.nair@example.com")
    assert client.get(f"/api/customer/policies/{POLICY_NO}", headers=priya).status_code == 404
    assert client.post(f"/api/customer/policies/{POLICY_NO}/cancel", headers=priya,
                       json={}).status_code == 404
    assert all(p["policy_no"] != POLICY_NO
               for p in client.get("/api/customer/policies", headers=priya).json())
    assert pay(client, priya, no, key()).status_code == 404


# --- Free look -------------------------------------------------------------------------------

def test_free_look_cancellation_refunds_the_whole_premium(client, seeded):
    h = token_for(client)
    no, _ = accepted_proposal(client, h)
    assert pay(client, h, no, key()).status_code == 200

    r = client.post(f"/api/customer/policies/{POLICY_NO}/cancel", headers=h,
                    json={"reason": "Changed my mind"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["refund_amount"] == TOTAL
    assert body["policy"]["status"] == "cancelled"
    assert body["policy"]["display_status"] == "Cancelled"
    assert body["policy"]["refund_amount"] == TOTAL

    again = client.post(f"/api/customer/policies/{POLICY_NO}/cancel", headers=h, json={})
    assert again.status_code == 409 and again.json()["code"] == "already_cancelled"

    with psycopg.connect(seeded["owner"]) as c:
        details = c.execute("SELECT details FROM audit_log WHERE action = 'policy.cancelled'"
                            ).fetchone()[0]
    assert details["refund_amount"] == TOTAL
    assert audit_ok(seeded["owner"])


def test_cancellation_after_the_free_look_is_refused(client, seeded, settings_override):
    h = token_for(client)
    no, _ = accepted_proposal(client, h)
    assert pay(client, h, no, key()).status_code == 200

    settings_override(DEMO_TODAY="2026-12-26")       # one day after the free-look end
    r = client.post(f"/api/customer/policies/{POLICY_NO}/cancel", headers=h, json={})
    assert r.status_code == 409 and r.json()["code"] == "free_look_over"
    assert "25 Dec 2026" in r.json()["detail"]

    policy = client.get(f"/api/customer/policies/{POLICY_NO}", headers=h).json()
    assert policy["status"] == "active" and policy["display_status"] == "Active"
    assert policy["in_free_look"] is False
    assert audit_ok(seeded["owner"])
