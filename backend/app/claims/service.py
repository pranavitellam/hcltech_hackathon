"""Claims: the customer raises one on their own policy, tracks it and uploads documents;
a claims officer or senior claims manager decides it.

Every status change writes a claim_event row (the tracker the customer sees) and an
audit_log row, on the request's connection, so the tracker and the audit trail can never
disagree with the stored status.
"""

from __future__ import annotations

import hashlib
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import Connection, text

from app.audit.service import record
from app.claims.eligibility import DISCLAIMER, DOC_LABELS, Check, readiness_checks
from app.claims.schemas import (
    CheckOut, ClaimCreate, ClaimOut, DecisionIn, DocumentOut, EventOut, QueueOut, QueueRowOut,
    ReadinessOut,
)
from app.core.clock import today
from app.core.config import get_settings
from app.core.errors import AppError

STATUS_LABELS = {
    "intimated": "Intimated",
    "documents_complete": "Documents complete",
    "eligibility_check": "Eligibility check",
    "decided": "Decided",
}
STEP_LABELS = {
    "intimated": "Claim intimated",
    "documents_complete": "Documents complete",
    "eligibility_check": "Eligibility check",
    "decision": "Decision",
}
STEP_ORDER = ["intimated", "documents_complete", "eligibility_check", "decision"]

# What we ask for at intimation, by claim mode. A discharge summary cannot exist before
# discharge, so it is recorded as due_after_discharge rather than as a missing document.
REQUIRED_DOCS = {
    "cashless": ("id_card", "doctors_advice", "cost_estimate", "discharge_summary"),
    "reimbursement": ("id_card", "doctors_advice", "discharge_summary", "final_bill"),
}


def _content_types() -> tuple[str, ...]:
    return tuple(t.strip() for t in get_settings().allowed_upload_types.split(",") if t.strip())


# --- Loading ---------------------------------------------------------------------------

def _load(conn: Connection, customer_id: uuid.UUID | None, claim_no: str):
    sql = """SELECT c.*, p.policy_no, p.status AS policy_status, p.start_date, p.end_date,
                    p.inception_date, p.wording_version, p.plan_id,
                    pl.name AS plan_name,
                    m.name AS member_name, m.declared_conditions,
                    u.display_name AS customer_name,
                    w.initial_waiting_days, w.ped_waiting_months, w.non_payable_items
             FROM claim c
             JOIN policy p ON p.id = c.policy_id
             JOIN plan pl ON pl.id = p.plan_id
             JOIN policy_member m ON m.id = c.member_id
             JOIN app_user u ON u.id = c.customer_id
             JOIN plan_wording w ON w.plan_id = p.plan_id AND w.version = p.wording_version
             WHERE c.claim_no = :no"""
    params: dict = {"no": claim_no}
    if customer_id is not None:
        sql += " AND c.customer_id = :cid"
        params["cid"] = customer_id
    row = conn.execute(text(sql), params).mappings().first()
    if row is None:
        raise AppError(404, "Claim not found.", code="not_found")
    return row


def _events(conn: Connection, claim_id) -> list[EventOut]:
    rows = conn.execute(text(
        "SELECT step, status, occurred_at, note FROM claim_event WHERE claim_id = :c "
        "ORDER BY occurred_at, id"
    ), {"c": claim_id}).mappings().all()
    latest: dict[str, dict] = {}
    for r in rows:
        latest[r["step"]] = dict(r)
    return [EventOut(step=s, label=STEP_LABELS[s], status=latest[s]["status"],
                     occurred_at=latest[s]["occurred_at"].isoformat(), note=latest[s]["note"])
            for s in STEP_ORDER if s in latest]


def _documents(conn: Connection, claim_id) -> list[DocumentOut]:
    rows = conn.execute(text(
        """SELECT doc_type, status, original_filename, size_bytes, uploaded_at
           FROM claim_document WHERE claim_id = :c
           ORDER BY CASE doc_type WHEN 'id_card' THEN 0 WHEN 'doctors_advice' THEN 1
                                  WHEN 'cost_estimate' THEN 2 WHEN 'discharge_summary' THEN 3
                                  ELSE 4 END"""
    ), {"c": claim_id}).mappings().all()
    return [DocumentOut(
        doc_type=r["doc_type"], label=DOC_LABELS.get(r["doc_type"], r["doc_type"]), status=r["status"],
        due=r["status"] in ("due", "due_after_discharge"), original_filename=r["original_filename"],
        size_bytes=r["size_bytes"],
        uploaded_at=r["uploaded_at"].isoformat() if r["uploaded_at"] else None,
    ) for r in rows]


def _missing(docs: list[DocumentOut]) -> list[tuple[str, str]]:
    return [(d.doc_type, d.status) for d in docs if d.due]


def _readiness(row, docs: list[DocumentOut]) -> ReadinessOut:
    non_payable = list(row["non_payable_items"] or [])
    checks: list[Check] = readiness_checks(
        admission_date=row["admission_date"],
        policy_status=row["policy_status"], policy_start=row["start_date"], policy_end=row["end_date"],
        inception_date=row["inception_date"], wording_version=row["wording_version"],
        initial_waiting_days=row["initial_waiting_days"], ped_waiting_months=row["ped_waiting_months"],
        non_payable_items=non_payable,
        member_has_declared_condition=bool(row["declared_conditions"]),
        missing_documents=_missing(docs),
    )
    return ReadinessOut(
        claim_no=row["claim_no"],
        checks=[CheckOut(code=c.code, label=c.label, result=c.result, detail=c.detail) for c in checks],
        missing_documents=[DOC_LABELS.get(d, d) for d, _ in _missing(docs)],
        non_payable_items=non_payable, wording_version=row["wording_version"], disclaimer=DISCLAIMER,
    )


def _out(conn: Connection, row, *, with_readiness: bool = True) -> ClaimOut:
    docs = _documents(conn, row["id"])
    return ClaimOut(
        claim_no=row["claim_no"], policy_no=row["policy_no"], plan_name=row["plan_name"],
        member_name=row["member_name"], hospital_name=row["hospital_name"],
        hospital_city=row["hospital_city"], admission_date=row["admission_date"],
        discharge_date=row["discharge_date"], mode=row["mode"], diagnosis=row["diagnosis"],
        procedure_name=row["procedure_name"], estimate_amount=row["estimate_amount"],
        billed_amount=row["billed_amount"], status=row["status"],
        status_label=STATUS_LABELS.get(row["status"], row["status"]),
        decision=row["decision"], approved_amount=row["approved_amount"],
        decision_reason=row["decision_reason"],
        decided_at=row["decided_at"].isoformat() if row["decided_at"] else None,
        intimated_at=row["intimated_at"].isoformat(),
        events=_events(conn, row["id"]), documents=docs,
        documents_due=[DOC_LABELS.get(d, d) for d, _ in _missing(docs)],
        readiness=_readiness(row, docs) if with_readiness else None,
    )


# --- Customer ---------------------------------------------------------------------------

def _event(conn: Connection, claim_id, step: str, status: str, *, note: str | None = None,
           actor_id: uuid.UUID | None = None) -> None:
    conn.execute(text(
        "INSERT INTO claim_event (claim_id, step, status, note, actor_id) "
        "VALUES (:c, :s, :st, :n, :a)"
    ), {"c": claim_id, "s": step, "st": status, "n": note, "a": actor_id})


def raise_claim(conn: Connection, customer_id: uuid.UUID, req: ClaimCreate) -> ClaimOut:
    policy = conn.execute(text(
        """SELECT p.id, p.policy_no, p.status, p.start_date, p.end_date
           FROM policy p WHERE p.policy_no = :no AND p.customer_id = :cid"""
    ), {"no": req.policy_no.strip().upper(), "cid": customer_id}).mappings().first()
    if policy is None:
        raise AppError(404, "Policy not found.", code="not_found")
    if policy["status"] != "active":
        raise AppError(409, f"Policy {policy['policy_no']} is {policy['status']}, so a claim cannot be "
                            "raised on it.", code="policy_not_active")
    if req.admission_date > today():
        raise AppError(422, "Enter the date of admission, which cannot be in the future.",
                       code="validation_error", field="admission_date")

    member = conn.execute(text(
        "SELECT id, name FROM policy_member WHERE policy_id = :p AND lower(name) = lower(:n)"
    ), {"p": policy["id"], "n": req.member}).mappings().first()
    if member is None:
        raise AppError(404, f"{req.member} is not covered by policy {policy['policy_no']}.",
                       code="member_not_covered", field="member")

    claim_no = conn.execute(text("SELECT next_claim_no(CAST(:d AS date))"),
                            {"d": req.admission_date}).scalar()
    claim_id = conn.execute(text(
        """INSERT INTO claim (claim_no, policy_id, customer_id, member_id, hospital_name, hospital_city,
                              admission_date, discharge_date, mode, diagnosis, procedure_name,
                              estimate_amount, status)
           VALUES (:no, :p, :cid, :m, :h, :city, :adm, :dis, :mode, :diag, :proc, :est, 'intimated')
           RETURNING id"""
    ), {"no": claim_no, "p": policy["id"], "cid": customer_id, "m": member["id"],
        "h": req.hospital_name, "city": req.hospital_city, "adm": req.admission_date,
        "dis": req.discharge_date, "mode": req.mode, "diag": req.diagnosis,
        "proc": req.procedure_name, "est": req.estimate_amount}).scalar()

    for doc_type in REQUIRED_DOCS[req.mode]:
        status = ("due_after_discharge"
                  if doc_type in ("discharge_summary", "final_bill") and req.discharge_date is None
                  else "due")
        conn.execute(text(
            "INSERT INTO claim_document (claim_id, doc_type, status) VALUES (:c, :d, :s)"
        ), {"c": claim_id, "d": doc_type, "s": status})

    _event(conn, claim_id, "intimated", "done", note="Claim intimated online", actor_id=customer_id)
    for step in ("documents_complete", "eligibility_check", "decision"):
        _event(conn, claim_id, step, "pending", actor_id=customer_id)
    record(conn, action="claim.intimated", entity="claim", entity_id=claim_id, actor_id=customer_id,
           actor_role="customer", details={"claim_no": claim_no, "policy_no": policy["policy_no"],
                                           "mode": req.mode, "estimate": str(req.estimate_amount)})
    return get_claim(conn, customer_id, claim_no)


def get_claim(conn: Connection, customer_id: uuid.UUID, claim_no: str) -> ClaimOut:
    return _out(conn, _load(conn, customer_id, claim_no))


def readiness(conn: Connection, customer_id: uuid.UUID, claim_no: str) -> ReadinessOut:
    row = _load(conn, customer_id, claim_no)
    return _readiness(row, _documents(conn, row["id"]))


def list_claims(conn: Connection, customer_id: uuid.UUID, limit: int = 20) -> list[ClaimOut]:
    nos = conn.execute(text(
        "SELECT claim_no FROM claim WHERE customer_id = :c ORDER BY created_at DESC LIMIT :l"
    ), {"c": customer_id, "l": limit}).scalars().all()
    return [_out(conn, _load(conn, customer_id, no), with_readiness=False) for no in nos]


def upload_document(conn: Connection, customer_id: uuid.UUID, claim_no: str, doc_type: str,
                    filename: str, content_type: str | None, body: bytes) -> ClaimOut:
    row = _load(conn, customer_id, claim_no)
    if row["status"] == "decided":
        raise AppError(409, f"Claim {claim_no} has been decided; no more documents can be added.",
                       code="already_decided")

    allowed = _content_types()
    if (content_type or "").split(";")[0].strip() not in allowed:
        raise AppError(422, "Upload a PDF, JPEG or PNG file.", code="unsupported_type", field="file")
    limit = get_settings().max_upload_mb * 1024 * 1024
    if len(body) > limit:
        raise AppError(413, f"That file is larger than {get_settings().max_upload_mb} MB. "
                            "Please upload a smaller scan.", code="file_too_large", field="file")
    if not body:
        raise AppError(422, "That file is empty.", code="file_empty", field="file")

    exists = conn.execute(text(
        "SELECT status FROM claim_document WHERE claim_id = :c AND doc_type = :d"
    ), {"c": row["id"], "d": doc_type}).scalar()
    if exists is None:
        raise AppError(422, f"{DOC_LABELS.get(doc_type, doc_type)} is not needed for this claim.",
                       code="document_not_required", field="doc_type")

    rel = Path("claims") / claim_no / f"{doc_type}{Path(filename).suffix.lower() or '.bin'}"
    target = get_settings().upload_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(body)

    conn.execute(text(
        """UPDATE claim_document SET status = 'received', file_path = :path, original_filename = :name,
               content_type = :ct, size_bytes = :size, sha256 = :sha, uploaded_by = :by,
               uploaded_at = now()
           WHERE claim_id = :c AND doc_type = :d"""
    ), {"path": rel.as_posix(), "name": filename[:200], "ct": content_type.split(";")[0].strip(),
        "size": len(body), "sha": hashlib.sha256(body).hexdigest(), "by": customer_id,
        "c": row["id"], "d": doc_type})
    record(conn, action="claim.document_uploaded", entity="claim", entity_id=row["id"],
           actor_id=customer_id, actor_role="customer",
           details={"claim_no": claim_no, "doc_type": doc_type, "size_bytes": len(body)})

    _advance_if_complete(conn, row, customer_id, "customer")
    return get_claim(conn, customer_id, claim_no)


def _advance_if_complete(conn: Connection, row, actor_id: uuid.UUID, actor_role: str) -> None:
    """Once nothing is outstanding, the claim moves on to the eligibility check."""
    if row["status"] != "intimated":
        return
    still_due = conn.execute(text(
        "SELECT count(*) FROM claim_document WHERE claim_id = :c AND status = 'due'"
    ), {"c": row["id"]}).scalar()
    if still_due:
        return
    conn.execute(text("UPDATE claim SET status = 'eligibility_check' WHERE id = :id"), {"id": row["id"]})
    _event(conn, row["id"], "documents_complete", "done",
           note="Everything we need has been received", actor_id=actor_id)
    _event(conn, row["id"], "eligibility_check", "in_progress",
           note="Checked against the policy wording", actor_id=actor_id)
    record(conn, action="claim.documents_complete", entity="claim", entity_id=row["id"],
           actor_id=actor_id, actor_role=actor_role, details={"claim_no": row["claim_no"]})


# --- Staff --------------------------------------------------------------------------------

def _authority(conn: Connection, role: str) -> Decimal | None:
    return conn.execute(text("SELECT max_claim_amount FROM claim_authority WHERE role = :r"),
                        {"r": role}).scalar()


def _at_stake(row) -> Decimal:
    return Decimal(row["billed_amount"] if row["billed_amount"] is not None else row["estimate_amount"])


def queue(conn: Connection, role: str, status: str | None = None, limit: int = 50) -> QueueOut:
    limit_amount = _authority(conn, role)
    sql = """SELECT c.claim_no, c.policy_id, c.status, c.mode, c.admission_date, c.hospital_name,
                    c.hospital_city, c.estimate_amount, c.billed_amount, c.intimated_at, c.id,
                    p.policy_no, pl.name AS plan_name, m.name AS member_name,
                    u.display_name AS customer_name
             FROM claim c
             JOIN policy p ON p.id = c.policy_id
             JOIN plan pl ON pl.id = p.plan_id
             JOIN policy_member m ON m.id = c.member_id
             JOIN app_user u ON u.id = c.customer_id
             WHERE (CAST(:st AS text) IS NULL AND c.status <> 'decided' OR c.status = CAST(:st AS text))
             ORDER BY c.intimated_at LIMIT :l"""
    rows = conn.execute(text(sql), {"st": status, "l": limit}).mappings().all()
    out = []
    for r in rows:
        due = [d for d, _ in _missing(_documents(conn, r["id"]))]
        stake = _at_stake(r)
        out.append(QueueRowOut(
            claim_no=r["claim_no"], customer_name=r["customer_name"], policy_no=r["policy_no"],
            plan_name=r["plan_name"], member_name=r["member_name"], hospital_name=r["hospital_name"],
            hospital_city=r["hospital_city"], admission_date=r["admission_date"], mode=r["mode"],
            estimate_amount=r["estimate_amount"], billed_amount=r["billed_amount"],
            amount_at_stake=stake, status=r["status"],
            status_label=STATUS_LABELS.get(r["status"], r["status"]),
            intimated_at=r["intimated_at"].isoformat(),
            documents_due=[DOC_LABELS.get(d, d) for d in due],
            beyond_my_authority=limit_amount is not None and stake > limit_amount,
        ))
    note = ("You can decide any claim, with no upper limit."
            if limit_amount is None
            else f"You can decide claims up to INR {limit_amount:,.0f}. Anything above that must be "
                 "escalated to a senior claims manager.")
    return QueueOut(my_role=role, max_claim_amount=limit_amount, authority_note=note, claims=out)


def decide(conn: Connection, actor_id: uuid.UUID, role: str, claim_no: str,
           decision: DecisionIn) -> ClaimOut:
    row = _load(conn, None, claim_no)
    if row["status"] == "decided":
        raise AppError(409, f"Claim {claim_no} has already been decided.", code="already_decided")

    limit_amount = _authority(conn, role)
    stake = max(_at_stake(row), Decimal(decision.amount or 0))
    if limit_amount is not None and stake > limit_amount:
        raise AppError(403, f"Claim {claim_no} is for INR {stake:,.0f}, above your authority of "
                            f"INR {limit_amount:,.0f}. Escalate it to a senior claims manager.",
                       code="beyond_authority")

    if decision.decision == "query":
        _event(conn, row["id"], "eligibility_check", "in_progress", note=decision.reason,
               actor_id=actor_id)
        record(conn, action="claim.queried", entity="claim", entity_id=row["id"], actor_id=actor_id,
               actor_role=role, details={"claim_no": claim_no, "reason": decision.reason})
        return _out(conn, _load(conn, None, claim_no))

    if decision.decision == "reject":
        outcome, amount = "rejected", Decimal("0")
    else:
        amount = Decimal(decision.amount)
        outcome = "approved" if amount >= _at_stake(row) else "partially_approved"

    conn.execute(text(
        """UPDATE claim SET status = 'decided', decision = :d, approved_amount = :amt,
               decision_reason = :why, decided_by = :by, decided_at = now()
           WHERE id = :id"""
    ), {"d": outcome, "amt": amount, "why": decision.reason, "by": actor_id, "id": row["id"]})
    _event(conn, row["id"], "eligibility_check", "done", actor_id=actor_id)
    _event(conn, row["id"], "decision", "done", note=decision.reason, actor_id=actor_id)
    conn.execute(text(
        """INSERT INTO notification (user_id, channel, template, subject, body, entity, entity_id,
               status, sent_at)
           VALUES (:u, 'in_app', 'claim_decided', :subject, :body, 'claim', :c, 'sent', now())"""
    ), {"u": row["customer_id"], "c": row["id"],
        "subject": f"Claim {claim_no} {outcome.replace('_', ' ')}",
        "body": f"Your claim {claim_no} has been {outcome.replace('_', ' ')}. {decision.reason}"})
    record(conn, action="claim.decided", entity="claim", entity_id=row["id"], actor_id=actor_id,
           actor_role=role, details={"claim_no": claim_no, "decision": outcome,
                                     "approved_amount": str(amount)})
    return _out(conn, _load(conn, None, claim_no))


def staff_claim(conn: Connection, claim_no: str) -> ClaimOut:
    return _out(conn, _load(conn, None, claim_no))


__all__ = ["raise_claim", "get_claim", "list_claims", "readiness", "upload_document", "queue",
           "decide", "staff_claim"]
