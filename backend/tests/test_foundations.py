"""Step 1 checks: schema, seed data, protections the later steps rely on."""

from __future__ import annotations

import os
import re
from decimal import ROUND_HALF_UP, Decimal

import psycopg
import pytest
from cryptography.fernet import Fernet

from tests.conftest import needs_db

pytestmark = needs_db


def q(url, sql, params=None):
    with psycopg.connect(url) as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


def test_migrations_are_idempotent(db_env):
    from app.core.migrate import migrate

    assert migrate(db_env["owner"]) == []


def test_seed_counts(seeded):
    url = seeded["owner"]
    counts = {
        t: q(url, f"SELECT count(*) FROM {t}")[0][0]
        for t in ["insurer", "plan", "plan_wording", "rating_base", "addon", "policy", "claim", "audit_log"]
    }
    assert counts == {
        "insurer": 3, "plan": 4, "plan_wording": 5, "rating_base": 11, "addon": 3,
        "policy": 2, "claim": 5, "audit_log": 1,
    }
    roles = dict(q(url, "SELECT role, count(*) FROM app_user GROUP BY role"))
    assert roles == {"customer": 2, "claims_officer": 1, "senior_claims_manager": 1, "underwriter": 1, "admin": 1}
    factors = dict(q(url, "SELECT key, value FROM rating_factor"))
    assert factors["2A1C"] == Decimal("1.6500") and factors["31-35"] == Decimal("1.1000")


def test_kulkarni_premiums_reproducible_from_seeded_tables(seeded):
    """The seed holds the right numbers: base x 1.65 x 1.10, half up (the engine itself is step 3)."""
    rows = q(seeded["owner"], """
        SELECT p.name, rb.sum_insured, rb.base_premium * ff.value * af.value
        FROM rating_base rb JOIN plan p ON p.id = rb.plan_id
        JOIN rating_factor ff ON ff.key = '2A1C' JOIN rating_factor af ON af.key = '31-35'""")
    got = {(name, int(si)): raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP) for name, si, raw in rows}
    assert got[("Care Basic", 1000000)] == 14883
    assert got[("Care Plus", 1000000)] == 19239
    assert got[("Family Shield", 1000000)] == 21417
    assert got[("Premier Health", 1000000)] == 27951
    assert got[("Family Shield", 2000000)] == 29948


def test_pan_is_encrypted_and_masked(seeded):
    rows = q(seeded["owner"], "SELECT pan_encrypted, pan_masked FROM customer_profile ORDER BY full_name")
    fernet = Fernet(os.environ["PAN_ENCRYPTION_KEY"].encode())
    plain = [fernet.decrypt(enc.encode()).decode() for enc, _ in rows]
    assert plain == ["AQWPK4821M", "BXRPN7314D"]
    for (enc, masked), pan in zip(rows, plain):
        assert pan not in enc
        assert re.fullmatch(r"[A-Z]{5}\*{4}[A-Z]", masked) and masked == pan[:5] + "****" + pan[-1]


def test_seeded_policies_and_wording(seeded):
    rows = dict(q(seeded["owner"], "SELECT policy_no, wording_version FROM policy"))
    assert rows == {"POL-HF-25-001207": "2025.1", "POL-HF-25-003108": "2025.2"}
    # Neha's renewal is 49 days after the demo date; CL-26-0388 is on day 679 of cover.
    (days_to_renewal, days_in_force), = q(seeded["owner"], """
        SELECT end_date - DATE '2026-11-25', DATE '2026-11-24' - inception_date
        FROM policy WHERE policy_no = 'POL-HF-25-001207'""")
    assert (days_to_renewal, days_in_force) == (49, 679)
    # Priya's knee claim (admitted 25 Nov 2026) is on day 399 of the 1,095-day waiting period.
    assert q(seeded["owner"], "SELECT DATE '2026-11-25' - inception_date FROM policy "
                              "WHERE policy_no = 'POL-HF-25-003108'")[0][0] == 399


def test_policy_terms_are_immutable(seeded):
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        q(seeded["app"], "UPDATE policy SET wording_version = '2026.1' WHERE policy_no = 'POL-HF-25-003108'")
    q(seeded["app"], "UPDATE policy SET status = 'active' WHERE policy_no = 'POL-HF-25-003108'")  # status may change


def test_only_one_wording_in_force_per_date(seeded):
    with pytest.raises(psycopg.errors.ExclusionViolation):
        q(seeded["owner"], """INSERT INTO plan_wording (plan_id, version, effective_from, ped_waiting_months,
                                                         initial_waiting_days)
                              SELECT id, '2026.9', DATE '2026-06-01', 24, 30 FROM plan WHERE code = 'BG-FS'""")


def test_number_allocation(seeded, seed_module):
    assert q(seeded["app"], "SELECT next_policy_no(DATE '2026-11-26')")[0][0] == "POL-HF-26-004581"
    assert q(seeded["app"], "SELECT next_claim_no(DATE '2026-11-25')")[0][0] == "CL-26-0393"
    seed_module.seed(live_claim=True)
    assert q(seeded["app"], "SELECT next_claim_no(DATE '2026-11-25')")[0][0] == "CL-26-0388"


def test_audit_log_append_only_and_chained(seeded):
    app, owner = seeded["app"], seeded["owner"]
    q(app, "INSERT INTO audit_log (actor_role, action, entity, entity_id, details) "
           "VALUES ('system', 'test.one', 'test', '1', '{\"a\": 1}')")
    q(app, "INSERT INTO audit_log (actor_role, action, entity, details) VALUES ('system', 'test.two', 'test', '{}')")
    assert q(app, "SELECT ok, rows_checked FROM audit_log_verify()")[0] == (True, 3)

    with pytest.raises(psycopg.errors.InsufficientPrivilege):   # app role: no UPDATE grant
        q(app, "UPDATE audit_log SET action = 'x'")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):   # app role: no DELETE grant
        q(app, "DELETE FROM audit_log")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):   # owner: blocked by trigger
        q(owner, "DELETE FROM audit_log")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):   # owner: TRUNCATE outside a reset
        q(owner, "TRUNCATE audit_log CASCADE")

    # Tampering (simulated by an owner bypassing the trigger) is detected, then rolled back.
    with psycopg.connect(owner) as conn:
        conn.execute("ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_no_update")
        conn.execute("UPDATE audit_log SET details = '{\"a\": 2}' WHERE action = 'test.one'")
        ok, _, bad_id, problem = conn.execute("SELECT * FROM audit_log_verify()").fetchone()
        assert ok is False and bad_id == 2 and "row_hash" in problem
        conn.rollback()
    assert q(app, "SELECT ok FROM audit_log_verify()")[0][0] is True


def test_customer_rows_cannot_point_at_another_customer(seeded):
    """claim.(policy_id, customer_id) must match the policy's owner."""
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        q(seeded["owner"], """
            INSERT INTO claim (claim_no, policy_id, customer_id, member_id, hospital_name, admission_date,
                               mode, estimate_amount)
            SELECT 'CL-26-9999', p.id, other.id, m.id, 'X', DATE '2026-11-20', 'cashless', 1000
            FROM policy p JOIN policy_member m ON m.policy_id = p.id
            JOIN app_user other ON other.email = 'priya.nair@example.com'
            WHERE p.policy_no = 'POL-HF-25-001207'""")


def test_health_endpoint(seeded):
    from fastapi.testclient import TestClient

    from app.main import create_app

    body = TestClient(create_app()).get("/health").json()
    assert body["status"] == "ok" and body["database"] == "ok"
    assert body["active_plans"] == 4 and body["business_date"] == "2026-11-25" and body["pgvector"]
