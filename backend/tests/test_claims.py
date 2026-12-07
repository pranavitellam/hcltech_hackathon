"""Claims (step 6): raising a claim, the tracker, documents, the readiness check and the
staff decision with its authority limit.

Acceptance scenario 12 runs twice: once on the seeded CL-26-0388 and once through the
seed's --live-claim mode, where the same claim is raised through the API.

The claims routers are mounted here the same way core.routing mounts them, so this file
also pins down the wiring step 7 needs.
"""

from __future__ import annotations

from decimal import Decimal

import psycopg
import pytest
from fastapi import APIRouter, Depends

from app.auth.deps import require_roles
from app.auth.schemas import STAFF_ROLES
from app.claims import routes as claim_routes

NEHA = "neha.kulkarni@example.com"
PRIYA = "priya.nair@example.com"
OFFICER = "sunil.pawar@secureshield.example"
MANAGER = "rahul.verma@secureshield.example"

PDF = b"%PDF-1.4\n% a tiny test document\n" + b"x" * 200


@pytest.fixture
def client(db_env):
    """The app with the claims routers mounted (step 7 adds them to core.routing)."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()
    api = APIRouter()
    api.include_router(claim_routes.public)
    for prefix, roles, router in (("/api/customer", ("customer",), claim_routes.customer),
                                  ("/api/staff", STAFF_ROLES, claim_routes.staff)):
        guarded = APIRouter(prefix=prefix, dependencies=[Depends(require_roles(*roles))])
        guarded.include_router(router)
        api.include_router(guarded)
    app.include_router(api)
    return TestClient(app)


def token_for(client, email=NEHA):
    r = client.post("/api/auth/login", json={"identifier": email, "password": "Demo@1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


NEW_CLAIM = {
    "policy_no": "POL-HF-25-001207", "member": "Neha Kulkarni",
    "hospital_name": "Sunrise Care Hospital", "hospital_city": "Pune",
    "admission_date": "2026-11-24", "mode": "cashless", "estimate_amount": "125000.00",
}


def verify_audit(url) -> bool:
    with psycopg.connect(url) as c:
        return c.execute("SELECT bool_and(ok) FROM audit_log_verify()").fetchone()[0]


# --- Raising a claim --------------------------------------------------------------------

def test_scenario12_raise_the_live_claim_and_get_cl_26_0388(client, db_env, seed_module):
    seed_module.seed(live_claim=True)
    h = token_for(client)
    r = client.post("/api/customer/claims", headers=h, json=NEW_CLAIM)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["claim_no"] == "CL-26-0388"
    assert body["status"] == "intimated" and body["mode"] == "cashless"
    assert Decimal(body["estimate_amount"]) == Decimal("125000.00")

    steps = {e["step"]: e["status"] for e in body["events"]}
    assert steps == {"intimated": "done", "documents_complete": "pending",
                     "eligibility_check": "pending", "decision": "pending"}
    # A cashless claim cannot have a discharge summary before discharge.
    docs = {d["doc_type"]: d["status"] for d in body["documents"]}
    assert docs == {"id_card": "due", "doctors_advice": "due", "cost_estimate": "due",
                    "discharge_summary": "due_after_discharge"}
    assert "Discharge summary" in body["documents_due"]

    with psycopg.connect(db_env["owner"]) as c:
        events = c.execute("SELECT count(*) FROM claim_event e JOIN claim cl ON cl.id = e.claim_id "
                           "WHERE cl.claim_no = 'CL-26-0388'").fetchone()[0]
        actions = [r[0] for r in c.execute(
            "SELECT action FROM audit_log WHERE entity = 'claim' ORDER BY id").fetchall()]
    assert events == 4 and actions == ["claim.intimated"]
    assert verify_audit(db_env["owner"])


def test_a_claim_can_only_be_raised_on_your_own_policy(client, seeded):
    priya = token_for(client, PRIYA)
    r = client.post("/api/customer/claims", headers=priya, json=NEW_CLAIM)
    assert r.status_code == 404 and r.json()["code"] == "not_found"

    neha = token_for(client)
    r = client.post("/api/customer/claims", headers=neha,
                    json={**NEW_CLAIM, "member": "Priya Nair"})
    assert r.status_code == 404 and r.json()["code"] == "member_not_covered"


def test_another_customers_claim_is_not_visible(client, seeded):
    priya = token_for(client, PRIYA)
    assert client.get("/api/customer/claims/CL-26-0388", headers=priya).status_code == 404
    neha = token_for(client)
    assert client.get("/api/customer/claims/CL-26-0391", headers=neha).status_code == 404
    mine = client.get("/api/customer/claims", headers=neha).json()
    assert {c["claim_no"] for c in mine} == {"CL-26-0388", "CL-26-0390"}


# --- Scenario 12: the tracker ------------------------------------------------------------

def test_scenario12_tracker_shows_steps_dates_and_the_discharge_summary_due(client, seeded):
    h = token_for(client)
    body = client.get("/api/customer/claims/CL-26-0388", headers=h).json()
    assert body["mode"] == "cashless" and Decimal(body["estimate_amount"]) == Decimal("125000.00")
    assert body["hospital_name"] == "Sunrise Care Hospital"

    steps = [(e["step"], e["status"], e["occurred_at"][:10]) for e in body["events"]]
    assert steps == [("intimated", "done", "2026-11-24"),
                     ("documents_complete", "done", "2026-11-25"),
                     ("eligibility_check", "in_progress", "2026-11-25"),
                     ("decision", "pending", "2026-11-25")]

    discharge = next(d for d in body["documents"] if d["doc_type"] == "discharge_summary")
    assert discharge["status"] == "due_after_discharge" and discharge["due"] is True
    assert discharge["label"] == "Discharge summary"
    assert body["documents_due"] == ["Discharge summary"]
    assert [d["doc_type"] for d in body["documents"] if not d["due"]] == [
        "id_card", "doctors_advice", "cost_estimate"]


# --- The readiness check ------------------------------------------------------------------

def test_readiness_check_content_and_its_disclaimer(client, seeded):
    h = token_for(client)
    r = client.get("/api/customer/claims/CL-26-0388/readiness", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    checks = {c["code"]: c for c in body["checks"]}
    assert set(checks) == {"policy_active", "initial_waiting", "existing_condition_waiting",
                           "documents", "non_payable"}

    assert checks["policy_active"]["result"] == "ok"
    assert "14 Jan 2026" in checks["policy_active"]["detail"]
    assert checks["initial_waiting"]["result"] == "ok"
    assert "30-day initial waiting period" in checks["initial_waiting"]["label"]
    # Wording 2025.1 is frozen on the policy: 36 months from inception on 14 Jan 2025.
    assert "36-month" in checks["existing_condition_waiting"]["label"]
    assert "2025.1" in checks["existing_condition_waiting"]["detail"]
    assert "14 Jan 2028" in checks["existing_condition_waiting"]["detail"]

    assert "Discharge summary" in checks["documents"]["detail"]
    assert "consumables" in checks["non_payable"]["detail"]
    assert body["non_payable_items"] == ["consumables"]
    assert body["missing_documents"] == ["Discharge summary"]
    assert body["wording_version"] == "2025.1"

    # It must never promise payment.
    assert "does not promise" in body["disclaimer"] and "not a decision" in body["disclaimer"]
    blob = " ".join([body["disclaimer"]] + [c["detail"] for c in body["checks"]]).lower()
    assert "will be paid" not in blob.replace("that your claim will be paid", "")

    # The detail view carries the same check.
    detail = client.get("/api/customer/claims/CL-26-0388", headers=h).json()
    assert detail["readiness"]["checks"] == body["checks"]


# --- Documents -------------------------------------------------------------------------

def test_uploading_a_document_stores_it_and_completes_the_claim(client, seeded, db_env):
    h = token_for(client, PRIYA)
    before = client.get("/api/customer/claims/CL-26-0391", headers=h).json()
    assert before["status"] == "intimated" and before["documents_due"] == ["Discharge summary"]

    r = client.post("/api/customer/claims/CL-26-0391/documents", headers=h,
                    data={"doc_type": "discharge_summary"},
                    files={"file": ("discharge.pdf", PDF, "application/pdf")})
    assert r.status_code == 201, r.text
    body = r.json()
    doc = next(d for d in body["documents"] if d["doc_type"] == "discharge_summary")
    assert doc["status"] == "received" and doc["size_bytes"] == len(PDF)
    assert doc["original_filename"] == "discharge.pdf" and doc["uploaded_at"]
    assert body["documents_due"] == []
    # Nothing outstanding, so the claim moves on and the tracker records it.
    assert body["status"] == "eligibility_check"
    steps = {e["step"]: e["status"] for e in body["events"]}
    assert steps["documents_complete"] == "done" and steps["eligibility_check"] == "in_progress"

    from app.core.config import get_settings

    stored = get_settings().upload_path / "claims" / "CL-26-0391" / "discharge_summary.pdf"
    assert stored.exists() and stored.read_bytes() == PDF

    with psycopg.connect(db_env["owner"]) as c:
        actions = [r[0] for r in c.execute(
            "SELECT action FROM audit_log WHERE entity = 'claim' ORDER BY id").fetchall()]
    assert actions == ["claim.document_uploaded", "claim.documents_complete"]
    assert verify_audit(db_env["owner"])


def test_a_file_of_the_wrong_type_is_rejected(client, seeded):
    h = token_for(client, PRIYA)
    r = client.post("/api/customer/claims/CL-26-0391/documents", headers=h,
                    data={"doc_type": "discharge_summary"},
                    files={"file": ("notes.txt", b"not a scan", "text/plain")})
    assert r.status_code == 422 and r.json()["code"] == "unsupported_type"
    assert "PDF, JPEG or PNG" in r.json()["detail"]
    still = client.get("/api/customer/claims/CL-26-0391", headers=h).json()
    assert still["documents_due"] == ["Discharge summary"]


def test_a_file_that_is_too_large_is_rejected(client, seeded):
    h = token_for(client, PRIYA)
    big = b"%PDF-1.4\n" + b"0" * (6 * 1024 * 1024)
    r = client.post("/api/customer/claims/CL-26-0391/documents", headers=h,
                    data={"doc_type": "discharge_summary"},
                    files={"file": ("huge.pdf", big, "application/pdf")})
    assert r.status_code == 413 and r.json()["code"] == "file_too_large"
    assert "5 MB" in r.json()["detail"]


# --- Staff queue and decisions --------------------------------------------------------------

def test_the_queue_is_for_claims_staff_only(client, seeded):
    assert client.get("/api/staff/claims").status_code == 401
    for email in (NEHA, "meena.iyer@secureshield.example", "admin@secureshield.example"):
        assert client.get("/api/staff/claims", headers=token_for(client, email)).status_code == 403


def test_queue_filters_by_status_and_shows_the_authority_limit(client, seeded):
    officer = token_for(client, OFFICER)
    body = client.get("/api/staff/claims", headers=officer).json()
    assert body["my_role"] == "claims_officer"
    assert Decimal(body["max_claim_amount"]) == Decimal("100000.00")
    assert "100,000" in body["authority_note"] and "senior claims manager" in body["authority_note"]
    assert {c["claim_no"] for c in body["claims"]} == {
        "CL-26-0388", "CL-26-0389", "CL-26-0390", "CL-26-0391", "CL-26-0392"}
    row = next(c for c in body["claims"] if c["claim_no"] == "CL-26-0388")
    assert row["customer_name"] == "Neha Kulkarni" and row["beyond_my_authority"] is True
    assert Decimal(row["amount_at_stake"]) == Decimal("125000.00")

    only_intimated = client.get("/api/staff/claims?status=intimated", headers=officer).json()
    assert [c["claim_no"] for c in only_intimated["claims"]] == ["CL-26-0391"]
    assert only_intimated["claims"][0]["documents_due"] == ["Discharge summary"]

    manager = client.get("/api/staff/claims", headers=token_for(client, MANAGER)).json()
    assert manager["max_claim_amount"] is None
    assert "no upper limit" in manager["authority_note"]
    assert all(c["beyond_my_authority"] is False for c in manager["claims"])


def test_scenario12_officer_must_escalate_and_the_manager_decides(client, seeded, db_env):
    officer = token_for(client, OFFICER)
    r = client.post("/api/staff/claims/CL-26-0388/decision", headers=officer,
                    json={"decision": "approve", "amount": "112500.00",
                          "reason": "Consumables of INR 12,500 are not payable."})
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "beyond_authority"
    assert "senior claims manager" in r.json()["detail"] and "125,000" in r.json()["detail"]

    # An officer may still decide a claim inside the limit.
    small = client.post("/api/staff/claims/CL-26-0391/decision", headers=officer,
                        json={"decision": "approve", "amount": "42000.00",
                              "reason": "Dengue admission, covered in full."}).json()
    assert small["decision"] == "approved" and small["status"] == "decided"

    manager = token_for(client, MANAGER)
    r = client.post("/api/staff/claims/CL-26-0388/decision", headers=manager,
                    json={"decision": "approve", "amount": "112500.00",
                          "reason": "Consumables of INR 12,500 are not payable."})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "decided" and body["decision"] == "partially_approved"
    assert Decimal(body["approved_amount"]) == Decimal("112500.00")
    assert {e["step"]: e["status"] for e in body["events"]}["decision"] == "done"

    seen = client.get("/api/customer/claims/CL-26-0388", headers=token_for(client)).json()
    assert seen["decision"] == "partially_approved" and seen["decided_at"]
    assert "not payable" in seen["decision_reason"]

    again = client.post("/api/staff/claims/CL-26-0388/decision", headers=manager,
                        json={"decision": "reject", "reason": "Changed my mind."})
    assert again.status_code == 409 and again.json()["code"] == "already_decided"

    with psycopg.connect(db_env["owner"]) as c:
        decided = c.execute("SELECT decision, approved_amount FROM claim WHERE claim_no = 'CL-26-0388'"
                            ).fetchone()
        actions = [r[0] for r in c.execute(
            "SELECT action FROM audit_log WHERE entity = 'claim' ORDER BY id").fetchall()]
        note = c.execute("SELECT count(*) FROM notification WHERE template = 'claim_decided'").fetchone()[0]
    assert decided == ("partially_approved", Decimal("112500.00"))
    assert actions == ["claim.decided", "claim.decided"] and note == 2
    assert verify_audit(db_env["owner"])


def test_reject_and_query_decisions(client, seeded, db_env):
    manager = token_for(client, MANAGER)
    r = client.post("/api/staff/claims/CL-26-0389/decision", headers=manager,
                    json={"decision": "query",
                          "reason": "Please send the orthopaedic consultation notes."}).json()
    assert r["status"] == "eligibility_check" and r["decision"] is None
    assert "consultation notes" in next(
        e["note"] for e in r["events"] if e["step"] == "eligibility_check")

    r = client.post("/api/staff/claims/CL-26-0389/decision", headers=manager,
                    json={"decision": "reject",
                          "reason": "Inside the 36-month waiting period under wording 2025.2."})
    assert r.status_code == 200, r.text
    assert r.json()["decision"] == "rejected" and Decimal(r.json()["approved_amount"]) == 0

    bad = client.post("/api/staff/claims/CL-26-0392/decision", headers=manager,
                      json={"decision": "approve", "reason": "No amount given."})
    assert bad.status_code == 422

    with psycopg.connect(db_env["owner"]) as c:
        actions = [r[0] for r in c.execute(
            "SELECT action FROM audit_log WHERE entity = 'claim' ORDER BY id").fetchall()]
    assert actions == ["claim.queried", "claim.decided"]
    assert verify_audit(db_env["owner"])
