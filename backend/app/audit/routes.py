"""Admin view of the audit trail, and the chain-verify endpoint.

The log is append-only: the API's database role has no UPDATE, DELETE or TRUNCATE on
audit_log, and each row's hash covers the row before it. audit_log_verify() walks the
whole chain in the database, so tampering shows up as a broken row even if someone had
changed the table directly.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Connection, text

from app.core.db import get_db

admin = APIRouter(prefix="/audit", tags=["audit"])


class AuditRow(BaseModel):
    id: int
    at: str
    actor: str | None = None
    actor_role: str | None = None
    action: str
    entity: str
    entity_id: str | None = None
    details: dict = {}


class AuditPage(BaseModel):
    total: int
    rows: list[AuditRow]


class VerifyOut(BaseModel):
    ok: bool
    rows_checked: int
    first_bad_id: int | None = None
    problem: str | None = None
    message: str


@admin.get("", response_model=AuditPage)
def list_rows(
    action: str | None = Query(None, max_length=60),
    entity: str | None = Query(None, max_length=40),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    conn: Connection = Depends(get_db),
):
    # Postgres cannot infer a bare parameter's type in "$1 IS NULL", so the filters are
    # added to the WHERE clause only when they are actually used.
    clauses, params = [], {"limit": limit, "offset": offset}
    if action:
        clauses.append("a.action = :action")
        params["action"] = action
    if entity:
        clauses.append("a.entity = :entity")
        params["entity"] = entity
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    total = conn.execute(text(f"SELECT count(*) FROM audit_log a {where}"), params).scalar()
    rows = conn.execute(text(
        f"""SELECT a.id, a.at, u.display_name AS actor, a.actor_role, a.action, a.entity,
                   a.entity_id, a.details
            FROM audit_log a LEFT JOIN app_user u ON u.id = a.actor_id
            {where} ORDER BY a.id DESC LIMIT :limit OFFSET :offset"""
    ), params).mappings().all()
    return AuditPage(total=total, rows=[
        AuditRow(id=r["id"], at=r["at"].isoformat(), actor=r["actor"], actor_role=r["actor_role"],
                 action=r["action"], entity=r["entity"],
                 entity_id=str(r["entity_id"]) if r["entity_id"] else None, details=r["details"] or {})
        for r in rows
    ])


@admin.get("/verify", response_model=VerifyOut)
def verify(conn: Connection = Depends(get_db)):
    r = conn.execute(text(
        "SELECT ok, rows_checked, first_bad_id, problem FROM audit_log_verify()"
    )).mappings().one()
    return VerifyOut(
        ok=r["ok"], rows_checked=r["rows_checked"], first_bad_id=r["first_bad_id"], problem=r["problem"],
        message=(f"All {r['rows_checked']} entries verify: the hash chain is unbroken." if r["ok"]
                 else f"Entry {r['first_bad_id']} does not match the chain "
                      f"({r['problem']}). The log has been tampered with."),
    )
