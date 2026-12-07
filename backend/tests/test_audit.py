"""The audit trail: append-only, hash-chained, and verifiable (step 7)."""

from __future__ import annotations

import psycopg
import pytest


def token_for(client, email="admin@secureshield.example"):
    r = client.post("/api/auth/login", json={"identifier": email, "password": "Demo@1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_admin_sees_the_trail_and_can_verify_the_chain(client, seeded):
    h = token_for(client)
    page = client.get("/api/admin/audit", headers=h).json()
    assert page["total"] >= 1
    assert page["rows"][0]["action"]

    v = client.get("/api/admin/audit/verify", headers=h).json()
    assert v["ok"] is True and v["first_bad_id"] is None
    assert v["rows_checked"] == page["total"]
    assert "unbroken" in v["message"]


def test_actions_are_recorded_as_they_happen(client, seeded):
    neha = {"identifier": "neha.kulkarni@example.com", "password": "Demo@1234"}
    token = client.post("/api/auth/login", json=neha).json()["access_token"]
    client.post("/api/customer/quotes", headers={"Authorization": f"Bearer {token}"}, json={
        "plan_code": "BG-FS", "sum_insured": 1000000,
        "members": [{"relationship": "self", "age": 35}]})

    h = token_for(client)
    page = client.get("/api/admin/audit?entity=quote", headers=h).json()
    assert page["total"] == 1
    row = page["rows"][0]
    assert row["action"] == "quote.saved" and row["actor"] == "Neha Kulkarni"
    assert row["actor_role"] == "customer" and row["details"]["plan"] == "BG-FS"


def test_only_admins_can_read_the_trail(client, seeded):
    assert client.get("/api/admin/audit").status_code == 401
    for email in ("neha.kulkarni@example.com", "meena.iyer@secureshield.example"):
        h = token_for(client, email)
        assert client.get("/api/admin/audit", headers=h).status_code == 403
        assert client.get("/api/admin/audit/verify", headers=h).status_code == 403


def test_the_api_role_cannot_change_or_delete_the_log(client, seeded):
    with psycopg.connect(seeded["app"]) as c:
        for sql in ("UPDATE audit_log SET action = 'tampered'",
                    "DELETE FROM audit_log",
                    "TRUNCATE audit_log"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.cursor() as cur:
                    cur.execute(sql)
            c.rollback()


def test_tampering_breaks_the_chain(client, seeded):
    """The owner role can still edit the table; the chain is what catches it."""
    h = token_for(client)
    assert client.get("/api/admin/audit/verify", headers=h).json()["ok"] is True

    with psycopg.connect(seeded["owner"], autocommit=True) as c:
        target = c.execute("SELECT id FROM audit_log ORDER BY id LIMIT 1").fetchone()[0]
        c.execute("ALTER TABLE audit_log DISABLE TRIGGER USER")
        c.execute("UPDATE audit_log SET action = 'tampered' WHERE id = %s", (target,))
        c.execute("ALTER TABLE audit_log ENABLE TRIGGER USER")

    v = client.get("/api/admin/audit/verify", headers=h).json()
    assert v["ok"] is False and v["first_bad_id"] == target
    assert "tampered with" in v["message"]
