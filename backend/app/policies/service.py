"""Issuing, reading and free-look cancellation of policies.

issue() runs inside the payment transaction, so a policy exists only if the money was
taken, and money is only taken if the policy could be issued.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import Connection, text

from app.audit.service import record
from app.core.clock import age_on, inception_date, today
from app.core.errors import AppError
from app.policies.schemas import PolicyMemberOut, PolicyOut

FREE_LOOK_DAYS = 30


def term_dates(start: date) -> tuple[date, date]:
    """One year of cover: 26 Nov 2026 to 25 Nov 2027, and the free-look end.

    The 30 free-look days are counted inclusive of the start date, so cover starting on
    26 Nov 2026 can be cancelled up to and including 25 Dec 2026 (brief, scenario 11).
    """
    end = date(start.year + 1, start.month, start.day) - timedelta(days=1)
    return end, start + timedelta(days=FREE_LOOK_DAYS - 1)


def _wording_version(conn: Connection, plan_id, on: date) -> str:
    version = conn.execute(text(
        """SELECT version FROM plan_wording
           WHERE plan_id = :p AND effective_from <= :on
             AND (effective_to IS NULL OR effective_to >= :on)"""
    ), {"p": plan_id, "on": on}).scalar()
    if version is None:
        raise AppError(409, "This plan has no policy wording in force on the start date. "
                            "Please contact support.", code="no_wording")
    return version


def issue(conn: Connection, proposal, payment_id: uuid.UUID) -> str:
    """Create the policy and its members from an accepted, paid-for proposal."""
    start = inception_date()
    end, free_look_end = term_dates(start)
    version = _wording_version(conn, proposal["plan_id"], start)
    policy_no = conn.execute(text("SELECT next_policy_no(:on)"), {"on": start}).scalar()

    policy_id = conn.execute(text(
        """INSERT INTO policy (policy_no, customer_id, plan_id, proposal_id, payment_id, sum_insured,
               premium_paid, inception_date, start_date, end_date, free_look_end, wording_version,
               status, nominee_name, nominee_relationship, nominee_share)
           VALUES (:no, :cid, :plan, :prop, :pay, :si, :premium, :start, :start, :end, :fl, :version,
                   'active', :nn, :nr, :ns)
           RETURNING id"""
    ), {"no": policy_no, "cid": proposal["customer_id"], "plan": proposal["plan_id"],
        "prop": proposal["id"], "pay": payment_id, "si": proposal["sum_insured"],
        "premium": proposal["total"], "start": start, "end": end, "fl": free_look_end,
        "version": version, "nn": proposal["nominee_name"],
        "nr": proposal["nominee_relationship"], "ns": proposal["nominee_share"]}).scalar_one()

    conn.execute(text(
        """INSERT INTO policy_member (policy_id, name, dob, relationship, declared_conditions)
           SELECT :pol, name, dob, relationship, declared_conditions
           FROM proposal_member WHERE proposal_id = :prop"""
    ), {"pol": policy_id, "prop": proposal["id"]})

    record(conn, action="policy.issued", entity="policy", entity_id=policy_id,
           actor_id=proposal["customer_id"], actor_role="customer",
           details={"policy_no": policy_no, "proposal_no": proposal["proposal_no"],
                    "premium_paid": str(proposal["total"]), "start_date": str(start),
                    "end_date": str(end), "free_look_end": str(free_look_end),
                    "wording_version": version})
    return policy_no


# --- Reading ---------------------------------------------------------------------------

_SELECT = """
    SELECT po.*, pl.code AS plan_code, pl.name AS plan_name, i.name AS insurer,
           pr.proposal_no, pay.gateway_ref AS payment_ref, pay.method AS payment_method
    FROM policy po
    JOIN plan pl ON pl.id = po.plan_id
    JOIN insurer i ON i.id = pl.insurer_id
    LEFT JOIN proposal pr ON pr.id = po.proposal_id
    LEFT JOIN payment pay ON pay.id = po.payment_id
    WHERE po.customer_id = :cid
"""


def _display_status(row, on: date) -> str:
    if row["status"] == "cancelled":
        return "Cancelled"
    if row["end_date"] < on:
        return "Expired"
    if row["start_date"] > on:
        return f"Starts on {row['start_date']:%d %b %Y}"
    return "Active"


def _out(conn: Connection, row) -> PolicyOut:
    on = today()
    members = conn.execute(text(
        """SELECT name, relationship, dob FROM policy_member WHERE policy_id = :p
           ORDER BY CASE relationship WHEN 'self' THEN 0 WHEN 'spouse' THEN 1 ELSE 2 END, dob"""
    ), {"p": row["id"]}).mappings().all()
    return PolicyOut(
        policy_no=row["policy_no"], status=row["status"], display_status=_display_status(row, on),
        plan_code=row["plan_code"], plan_name=row["plan_name"], insurer=row["insurer"],
        sum_insured=row["sum_insured"], premium_paid=row["premium_paid"],
        inception_date=row["inception_date"], start_date=row["start_date"], end_date=row["end_date"],
        free_look_end=row["free_look_end"],
        in_free_look=row["status"] == "active" and on <= row["free_look_end"],
        wording_version=row["wording_version"], nominee_name=row["nominee_name"],
        nominee_relationship=row["nominee_relationship"], nominee_share=row["nominee_share"],
        members=[PolicyMemberOut(name=m["name"], relationship=m["relationship"], dob=m["dob"],
                                 age_at_start=age_on(m["dob"], row["start_date"])) for m in members],
        proposal_no=row["proposal_no"], payment_ref=row["payment_ref"],
        payment_method=row["payment_method"],
        issued_on=row["issued_at"].date() if row["issued_at"] else None,
        cancelled_on=row["cancelled_at"].date() if row["cancelled_at"] else None,
        cancel_reason=row["cancel_reason"], refund_amount=row["refund_amount"],
    )


def _load(conn: Connection, customer_id: uuid.UUID, policy_no: str):
    row = conn.execute(text(_SELECT + " AND po.policy_no = :no"),
                       {"cid": customer_id, "no": policy_no}).mappings().first()
    if row is None:
        raise AppError(404, "Policy not found.", code="not_found")
    return row


def get_policy(conn: Connection, customer_id: uuid.UUID, policy_no: str) -> PolicyOut:
    return _out(conn, _load(conn, customer_id, policy_no))


def list_policies(conn: Connection, customer_id: uuid.UUID, limit: int = 50) -> list[PolicyOut]:
    rows = conn.execute(text(_SELECT + " ORDER BY po.start_date DESC, po.issued_at DESC LIMIT :l"),
                        {"cid": customer_id, "l": limit}).mappings().all()
    return [_out(conn, r) for r in rows]


# --- Free-look cancellation --------------------------------------------------------------

def cancel(conn: Connection, customer_id: uuid.UUID, policy_no: str,
           reason: str | None) -> tuple[PolicyOut, Decimal]:
    row = _load(conn, customer_id, policy_no)
    if row["status"] == "cancelled":
        raise AppError(409, f"Policy {policy_no} was already cancelled.", code="already_cancelled")
    on = today()
    if on > row["free_look_end"]:
        raise AppError(409, f"The 30-day free-look period for {policy_no} ended on "
                            f"{row['free_look_end']:%d %b %Y}. This policy can no longer be cancelled "
                            "online; please contact support.", code="free_look_over")

    # Free-look refund rule: cancelled inside the 30-day free-look window and before any
    # claim, the customer gets the whole premium back — no pro-rata, no deductions.
    refund = Decimal(row["premium_paid"])
    conn.execute(text(
        """UPDATE policy SET status = 'cancelled', cancelled_at = now(), cancel_reason = :why,
               refund_amount = :refund
           WHERE id = :id"""
    ), {"why": reason or "Cancelled within the free-look period.", "refund": refund, "id": row["id"]})
    conn.execute(text(
        """INSERT INTO notification (user_id, channel, template, subject, body, entity, entity_id,
               status, sent_at)
           VALUES (:u, 'email', 'policy_cancelled', :subject, :body, 'policy', :p, 'sent', now())"""
    ), {"u": customer_id, "p": row["id"], "subject": f"Policy {policy_no} cancelled",
        "body": f"Policy {policy_no} has been cancelled within the free-look period. "
                f"A full refund of INR {refund:,.2f} will reach your account in 7 working days."})
    record(conn, action="policy.cancelled", entity="policy", entity_id=row["id"], actor_id=customer_id,
           actor_role="customer", details={"policy_no": policy_no, "reason": reason,
                                           "refund_amount": str(refund), "in_free_look": True,
                                           "free_look_end": str(row["free_look_end"])})
    return get_policy(conn, customer_id, policy_no), refund
