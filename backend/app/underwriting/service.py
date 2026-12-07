"""Proposals: draft, save, submit (which runs underwriting) and the underwriter's review.

The underwriting result is written in the same transaction as the proposal row and an
audit entry, so the stored status and the reason the customer saw can never disagree.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Connection, text

from app.audit.service import record
from app.core.clock import age_on, inception_date, today
from app.core.errors import AppError
from app.underwriting.engine import (
    CONDITIONS, DeclaredCondition, MemberFacts, UnderwritingDecision, assess,
)
from app.underwriting.schemas import (
    ConditionOut, FindingOut, MemberOut, ProposalOut, ProposalUpdate, QuoteSummary,
    ReferredProposalOut, ReviewDecision,
)

LIVE = ("draft", "accepted", "referred", "declined")


def _next_proposal_no(conn: Connection) -> str:
    n = conn.execute(text("SELECT nextval('proposal_no_seq')")).scalar()
    return f"PRP-{today():%y}-{n:06d}"


def _quote_row(conn: Connection, customer_id: uuid.UUID, *, quote_ref: str | None = None,
               quote_id: uuid.UUID | None = None):
    row = conn.execute(text(
        """SELECT q.id, q.quote_ref, q.members, q.sum_insured, q.total, q.valid_till,
                  p.code AS plan_code, p.name AS plan_name, i.name AS insurer
           FROM quote q JOIN plan p ON p.id = q.plan_id JOIN insurer i ON i.id = p.insurer_id
           WHERE q.customer_id = :cid AND (q.quote_ref = :ref OR q.id = :qid)"""
    ), {"cid": customer_id, "ref": quote_ref, "qid": quote_id}).mappings().first()
    if row is None:
        raise AppError(404, "Quote not found.", code="not_found")
    return row


def create_draft(conn: Connection, customer_id: uuid.UUID, quote_ref: str) -> ProposalOut:
    q = _quote_row(conn, customer_id, quote_ref=quote_ref)
    if q["valid_till"] < today():
        raise AppError(409, f"Quote {q['quote_ref']} expired on {q['valid_till']:%d %b %Y}. "
                            "Please get a new quote.", code="quote_expired")

    existing = conn.execute(text(
        "SELECT proposal_no, status FROM proposal WHERE quote_id = :q AND status <> 'withdrawn'"
    ), {"q": q["id"]}).mappings().first()
    if existing:
        if existing["status"] != "draft":
            raise AppError(409, f"Proposal {existing['proposal_no']} already covers this quote.",
                           code="proposal_exists")
        return get_proposal(conn, customer_id, existing["proposal_no"])

    no = _next_proposal_no(conn)
    conn.execute(text(
        """INSERT INTO proposal (proposal_no, quote_id, customer_id, status)
           VALUES (:no, :q, :cid, 'draft')"""
    ), {"no": no, "q": q["id"], "cid": customer_id})
    record(conn, action="proposal.started", entity="proposal", entity_id=None, actor_id=customer_id,
           actor_role="customer", details={"proposal_no": no, "quote_ref": q["quote_ref"]})
    return get_proposal(conn, customer_id, no)


def _load(conn: Connection, customer_id: uuid.UUID | None, proposal_no: str):
    sql = """SELECT p.*, q.quote_ref, q.members AS quote_members, q.sum_insured, q.total, q.valid_till,
                    pl.code AS plan_code, pl.name AS plan_name, i.name AS insurer,
                    u.display_name AS customer_name
             FROM proposal p
             JOIN quote q ON q.id = p.quote_id
             JOIN plan pl ON pl.id = q.plan_id
             JOIN insurer i ON i.id = pl.insurer_id
             JOIN app_user u ON u.id = p.customer_id
             WHERE p.proposal_no = :no"""
    params: dict = {"no": proposal_no}
    if customer_id is not None:
        sql += " AND p.customer_id = :cid"
        params["cid"] = customer_id
    row = conn.execute(text(sql), params).mappings().first()
    if row is None:
        raise AppError(404, "Proposal not found.", code="not_found")
    return row


def _members_of(conn: Connection, proposal_id) -> list[dict]:
    return [dict(r) for r in conn.execute(text(
        """SELECT name, relationship, dob, has_condition, declared_conditions, uw_result, uw_reason
           FROM proposal_member WHERE proposal_id = :p ORDER BY
             CASE relationship WHEN 'self' THEN 0 WHEN 'spouse' THEN 1 ELSE 2 END, dob"""
    ), {"p": proposal_id}).mappings()]


def _member_out(m: dict, on: date) -> MemberOut:
    return MemberOut(
        name=m["name"], relationship=m["relationship"], dob=m["dob"], age_at_start=age_on(m["dob"], on),
        has_condition=m["has_condition"],
        conditions=[ConditionOut(condition=c["condition"], label=CONDITIONS.get(c["condition"], c["condition"]),
                                 since_year=c["since_year"], detail=c.get("detail"))
                    for c in m["declared_conditions"]],
        uw_result=m["uw_result"], uw_reason=m["uw_reason"],
    )


def _missing(row, members: list[dict]) -> list[str]:
    out = []
    if not members:
        out.append("members")
    if not row["nominee_name"] or not row["nominee_relationship"] or row["nominee_share"] is None:
        out.append("nominee")
    if not row["address_line1"] or not row["city"] or not row["state"] or not row["pin_code"]:
        out.append("address")
    if not row["declaration_accepted_at"]:
        out.append("declaration")
    if not row["wording_read_at"]:
        out.append("wording")
    return out


def _out(conn: Connection, row) -> ProposalOut:
    on = inception_date()
    members = _members_of(conn, row["id"])
    return ProposalOut(
        proposal_no=row["proposal_no"], status=row["status"],
        quote=QuoteSummary(
            quote_ref=row["quote_ref"], plan_code=row["plan_code"], plan_name=row["plan_name"],
            insurer=row["insurer"], sum_insured=row["sum_insured"], total=row["total"],
            valid_till=row["valid_till"], expired=row["valid_till"] < today(),
        ),
        inception_date=on,
        members=[_member_out(m, on) for m in members],
        nominee_name=row["nominee_name"], nominee_relationship=row["nominee_relationship"],
        nominee_share=row["nominee_share"], address_line1=row["address_line1"],
        address_line2=row["address_line2"], city=row["city"], state=row["state"], pin_code=row["pin_code"],
        declaration_accepted=bool(row["declaration_accepted_at"]), wording_read=bool(row["wording_read_at"]),
        uw_result=_uw_result(row),
        uw_headline=(row["uw_reasons"] or {}).get("headline") if isinstance(row["uw_reasons"], dict) else None,
        uw_findings=[FindingOut(**f) for f in _findings_of(row)],
        uw_checked_at=row["uw_checked_at"].isoformat() if row["uw_checked_at"] else None,
        can_pay=row["status"] == "accepted",
        missing=_missing(row, members),
        review_note=row["review_note"],
        reviewed_at=row["reviewed_at"].isoformat() if row["reviewed_at"] else None,
    )


def _uw_result(row) -> str | None:
    """The underwriting outcome, which stays 'accepted' after the proposal is paid."""
    if row["uw_checked_at"] is None:
        return None
    return "accepted" if row["status"] == "paid" else row["status"]


def _findings_of(row) -> list[dict]:
    raw = row["uw_reasons"]
    if isinstance(raw, dict):
        return raw.get("findings", [])
    return raw or []


def get_proposal(conn: Connection, customer_id: uuid.UUID, proposal_no: str) -> ProposalOut:
    return _out(conn, _load(conn, customer_id, proposal_no))


def list_proposals(conn: Connection, customer_id: uuid.UUID, limit: int = 20) -> list[ProposalOut]:
    rows = conn.execute(text(
        "SELECT proposal_no FROM proposal WHERE customer_id = :c ORDER BY created_at DESC LIMIT :l"
    ), {"c": customer_id, "l": limit}).scalars().all()
    return [get_proposal(conn, customer_id, no) for no in rows]


def update_draft(conn: Connection, customer_id: uuid.UUID, proposal_no: str,
                 patch: ProposalUpdate) -> ProposalOut:
    row = _load(conn, customer_id, proposal_no)
    if row["status"] != "draft":
        raise AppError(409, f"Proposal {proposal_no} has already been submitted.", code="not_a_draft")

    if patch.members is not None:
        want = sorted(m["relationship"] for m in row["quote_members"])
        got = sorted(m.relationship for m in patch.members)
        if want != got:
            raise AppError(422, "The people covered must match the quote. Change the quote to add or "
                                "remove someone.", code="members_mismatch", field="members")
        conn.execute(text("DELETE FROM proposal_member WHERE proposal_id = :p"), {"p": row["id"]})
        for m in patch.members:
            conn.execute(text(
                """INSERT INTO proposal_member (proposal_id, name, dob, relationship, has_condition,
                       declared_conditions)
                   VALUES (:p, :n, :dob, :rel, :hc, CAST(:cond AS jsonb))"""
            ), {"p": row["id"], "n": m.name, "dob": m.dob, "rel": m.relationship, "hc": m.has_condition,
                "cond": json.dumps([c.model_dump() for c in m.conditions])})

    sets, params = [], {"id": row["id"]}
    for field_name in ("nominee_name", "nominee_relationship", "nominee_share", "address_line1",
                       "address_line2", "city", "state", "pin_code"):
        value = getattr(patch, field_name)
        if value is not None:
            sets.append(f"{field_name} = :{field_name}")
            params[field_name] = value
    for field_name, column in (("declaration_accepted", "declaration_accepted_at"),
                               ("wording_read", "wording_read_at")):
        value = getattr(patch, field_name)
        if value is not None:
            sets.append(f"{column} = {'now()' if value else 'NULL'}")
    if sets:
        conn.execute(text(f"UPDATE proposal SET {', '.join(sets)} WHERE id = :id"), params)
    return get_proposal(conn, customer_id, proposal_no)


def submit(conn: Connection, customer_id: uuid.UUID, proposal_no: str) -> ProposalOut:
    row = _load(conn, customer_id, proposal_no)
    if row["status"] != "draft":
        raise AppError(409, f"Proposal {proposal_no} has already been submitted.", code="not_a_draft")
    if row["valid_till"] < today():
        raise AppError(409, f"Quote {row['quote_ref']} has expired. Please get a new quote.",
                       code="quote_expired")

    members = _members_of(conn, row["id"])
    gaps = _missing(row, members)
    if gaps:
        labels = {"members": "the health declaration for each person", "nominee": "the nominee",
                  "address": "the communication address", "declaration": "the declaration that your "
                  "information is true", "wording": "confirmation that you have read the policy wording"}
        raise AppError(422, "Please complete " + ", ".join(labels[g] for g in gaps) + ".",
                       code="incomplete", field=gaps[0])

    quoted_age = {}
    for qm in row["quote_members"]:
        quoted_age.setdefault(qm["relationship"], []).append(qm["age"])
    facts = []
    for m in members:
        ages = quoted_age.get(m["relationship"], [])
        facts.append(MemberFacts(
            name=m["name"], relationship=m["relationship"], dob=m["dob"],
            conditions=tuple(DeclaredCondition(c["condition"], c["since_year"], c.get("detail"))
                             for c in m["declared_conditions"]),
            quoted_age=ages.pop(0) if ages else None,
        ))

    max_rated = conn.execute(text(
        "SELECT max_rated_sum_insured FROM rating_version WHERE is_active"
    )).scalar() or Decimal("2000000.00")
    decision = assess(tuple(facts), sum_insured=row["sum_insured"], max_rated_sum_insured=max_rated,
                      inception=inception_date())
    _store(conn, row, decision, customer_id)
    return get_proposal(conn, customer_id, proposal_no)


def _store(conn: Connection, row, decision: UnderwritingDecision, actor_id: uuid.UUID) -> None:
    payload = {
        "headline": decision.headline,
        "findings": [{"rule": f.rule, "member": f.member, "result": f.result, "reason": f.reason}
                     for f in decision.findings],
    }
    conn.execute(text(
        """UPDATE proposal SET status = :s, uw_reasons = CAST(:r AS jsonb), uw_checked_at = now()
           WHERE id = :id"""
    ), {"s": decision.result, "r": json.dumps(payload), "id": row["id"]})
    for m in decision.members:
        conn.execute(text(
            """UPDATE proposal_member SET uw_result = :r, uw_reason = :why
               WHERE proposal_id = :p AND name = :n AND relationship = :rel"""
        ), {"r": m.result, "why": m.reason, "p": row["id"], "n": m.name, "rel": m.relationship})
    record(conn, action="proposal.underwritten", entity="proposal", entity_id=row["id"], actor_id=actor_id,
           actor_role="customer", details={"proposal_no": row["proposal_no"], "result": decision.result,
                                           "rules": sorted({f.rule for f in decision.findings
                                                            if f.result != "accepted"})})


def withdraw(conn: Connection, customer_id: uuid.UUID, proposal_no: str) -> None:
    row = _load(conn, customer_id, proposal_no)
    if row["status"] == "paid":
        raise AppError(409, "This proposal has been paid for and cannot be withdrawn.", code="already_paid")
    conn.execute(text("UPDATE proposal SET status = 'withdrawn' WHERE id = :id"), {"id": row["id"]})
    record(conn, action="proposal.withdrawn", entity="proposal", entity_id=row["id"], actor_id=customer_id,
           actor_role="customer", details={"proposal_no": proposal_no, "was": row["status"]})


# --- Underwriter -----------------------------------------------------------------------

def list_referred(conn: Connection, limit: int = 50) -> list[ReferredProposalOut]:
    rows = conn.execute(text(
        """SELECT p.id, p.proposal_no, p.uw_reasons, p.uw_checked_at, u.display_name AS customer_name,
                  pl.name AS plan_name, q.sum_insured, q.total
           FROM proposal p JOIN quote q ON q.id = p.quote_id JOIN plan pl ON pl.id = q.plan_id
           JOIN app_user u ON u.id = p.customer_id
           WHERE p.status = 'referred' ORDER BY p.uw_checked_at LIMIT :l"""
    ), {"l": limit}).mappings().all()
    on = inception_date()
    out = []
    for r in rows:
        findings = _findings_of(r)
        out.append(ReferredProposalOut(
            proposal_no=r["proposal_no"], customer_name=r["customer_name"], plan_name=r["plan_name"],
            sum_insured=r["sum_insured"], total=r["total"],
            submitted_at=r["uw_checked_at"].isoformat(),
            reasons=[FindingOut(**f) for f in findings if f["result"] != "accepted"],
            members=[_member_out(m, on) for m in _members_of(conn, r["id"])],
        ))
    return out


def review(conn: Connection, reviewer_id: uuid.UUID, reviewer_role: str, proposal_no: str,
           decision: ReviewDecision) -> ProposalOut:
    row = _load(conn, None, proposal_no)
    if row["status"] != "referred":
        raise AppError(409, f"Proposal {proposal_no} is {row['status']}, not referred.",
                       code="not_referred")
    status = "accepted" if decision.decision == "accept" else "declined"
    conn.execute(text(
        """UPDATE proposal SET status = :s, reviewed_by = :by, reviewed_at = now(), review_note = :note
           WHERE id = :id"""
    ), {"s": status, "by": reviewer_id, "note": decision.note, "id": row["id"]})
    conn.execute(text(
        """INSERT INTO notification (user_id, channel, template, subject, body, entity, entity_id,
               status, sent_at)
           VALUES (:u, 'in_app', 'proposal_reviewed', :subject, :body, 'proposal', :p, 'sent', now())"""
    ), {"u": row["customer_id"], "p": row["id"],
        "subject": f"Proposal {proposal_no} {status}",
        "body": f"An underwriter has reviewed your proposal: {status}. {decision.note}"})
    record(conn, action="proposal.reviewed", entity="proposal", entity_id=row["id"], actor_id=reviewer_id,
           actor_role=reviewer_role, details={"proposal_no": proposal_no, "decision": status})
    return _out(conn, _load(conn, None, proposal_no))
