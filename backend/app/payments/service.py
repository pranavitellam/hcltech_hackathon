"""Paying for an accepted proposal, which issues the policy.

Everything below happens in the request's single transaction: the idempotency claim, the
payment row, the policy, its members, the proposal status, the audit rows and the
notification. Either the customer has a policy and a payment, or neither exists.

The only writes that survive a failure are the ones the declined path commits on purpose
(the 'failed' payment row and the audit trail), exactly as a failed sign-in does.
"""

from __future__ import annotations

import hashlib
import json
import uuid

from sqlalchemy import Connection, text

from app.audit.service import record
from app.core.errors import AppError
from app.payments import adapter
from app.payments.schemas import PaymentOut, PaymentRequest
from app.policies import service as policies
from app.pricing.engine import inr

SCOPE = "payment"
KEY_MIN, KEY_MAX = 8, 128

NOT_PAYABLE = {
    "draft": "Proposal {no} has not been submitted yet, so there is nothing to pay for.",
    "referred": "Proposal {no} is with an underwriter. You can pay once it has been accepted.",
    "declined": "Proposal {no} was declined, so it cannot be paid for.",
    "withdrawn": "Proposal {no} was withdrawn, so it cannot be paid for.",
    "paid": "Proposal {no} has already been paid for.",
}

RETRY_MESSAGE = ("Your payment was not completed and you have not been charged. "
                 "Your proposal is still accepted, so you can try again.")


def check_key(key: str | None) -> str:
    if not key or not (KEY_MIN <= len(key.strip()) <= KEY_MAX):
        raise AppError(400, "This request needs an Idempotency-Key header "
                            f"({KEY_MIN}-{KEY_MAX} characters) so a payment is never taken twice.",
                       code="idempotency_key_required")
    return key.strip()


def request_hash(req: PaymentRequest) -> str:
    """Same key + different body must be refused, so the hash covers what is charged."""
    payload = {"proposal_no": req.proposal_no.strip().upper(), "method": req.method,
               "payer_ref": req.payer_ref}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _proposal(conn: Connection, customer_id: uuid.UUID, proposal_no: str):
    row = conn.execute(text(
        """SELECT p.id, p.proposal_no, p.customer_id, p.status, p.nominee_name,
                  p.nominee_relationship, p.nominee_share,
                  q.plan_id, q.sum_insured, q.total, q.quote_ref,
                  pl.name AS plan_name, i.name AS insurer
           FROM proposal p
           JOIN quote q ON q.id = p.quote_id
           JOIN plan pl ON pl.id = q.plan_id
           JOIN insurer i ON i.id = pl.insurer_id
           WHERE p.proposal_no = :no AND p.customer_id = :cid
           FOR UPDATE OF p"""
    ), {"no": proposal_no, "cid": customer_id}).mappings().first()
    if row is None:
        raise AppError(404, "Proposal not found.", code="not_found")
    return row


def _claim_key(conn: Connection, customer_id: uuid.UUID, key: str, digest: str):
    """Claim the key before charging. Returns the stored row when it is a repeat."""
    claimed = conn.execute(text(
        """INSERT INTO idempotency_key (customer_id, scope, key, request_hash)
           VALUES (:cid, :scope, :key, :hash)
           ON CONFLICT (customer_id, scope, key) DO NOTHING
           RETURNING key"""
    ), {"cid": customer_id, "scope": SCOPE, "key": key, "hash": digest}).first()
    if claimed is not None:
        return None
    existing = conn.execute(text(
        """SELECT request_hash, status, response_status, response_body
           FROM idempotency_key WHERE customer_id = :cid AND scope = :scope AND key = :key
           FOR UPDATE"""
    ), {"cid": customer_id, "scope": SCOPE, "key": key}).mappings().first()
    if existing["request_hash"] != digest:
        raise AppError(409, "This Idempotency-Key has already been used for a different payment. "
                            "Use a new key.", code="idempotency_conflict")
    if existing["status"] == "in_progress":
        raise AppError(409, "This payment is already being processed. Please wait a moment.",
                       code="payment_in_progress", headers={"Retry-After": "2"})
    return existing


def _finish_key(conn: Connection, customer_id: uuid.UUID, key: str, status: str,
                response_status: int, body: dict) -> None:
    conn.execute(text(
        """UPDATE idempotency_key SET status = :s, response_status = :rs,
               response_body = CAST(:rb AS jsonb), completed_at = now()
           WHERE customer_id = :cid AND scope = :scope AND key = :key"""
    ), {"s": status, "rs": response_status, "rb": json.dumps(body, default=str),
        "cid": customer_id, "scope": SCOPE, "key": key})


def pay(conn: Connection, customer_id: uuid.UUID, key: str, req: PaymentRequest) -> PaymentOut:
    proposal_no = req.proposal_no.strip().upper()
    digest = request_hash(req)
    proposal = _proposal(conn, customer_id, proposal_no)

    repeat = _claim_key(conn, customer_id, key, digest)
    if repeat is not None:
        # Same key, same body, already settled: replay the first answer. No second charge.
        if repeat["status"] == "completed":
            return PaymentOut.model_validate(repeat["response_body"])
        raise AppError(402, RETRY_MESSAGE, code="payment_declined")

    if proposal["status"] != "accepted":
        raise AppError(409, NOT_PAYABLE.get(proposal["status"], "Proposal {no} cannot be paid for.")
                       .format(no=proposal_no), code="not_payable")

    amount = proposal["total"]
    masked = adapter.mask_payer(req.method, req.payer_ref)
    result = adapter.charge(req.method, amount, req.payer_ref)

    if not result.ok:
        conn.execute(text(
            """INSERT INTO payment (proposal_id, customer_id, idempotency_key, method,
                   payer_ref_masked, amount, status, failure_reason, completed_at)
               VALUES (:prop, :cid, :key, :m, :masked, :amt, 'failed', :why, now())"""
        ), {"prop": proposal["id"], "cid": customer_id, "key": key, "m": req.method,
            "masked": masked, "amt": amount, "why": result.failure_reason})
        _finish_key(conn, customer_id, key, "failed", 402,
                    {"detail": RETRY_MESSAGE, "code": "payment_declined", "errors": []})
        record(conn, action="payment.failed", entity="proposal", entity_id=proposal["id"],
               actor_id=customer_id, actor_role="customer",
               details={"proposal_no": proposal_no, "method": req.method, "amount": str(amount),
                        "reason": result.failure_reason})
        conn.commit()   # keep the failed attempt and its audit row; the proposal stays accepted
        raise AppError(402, RETRY_MESSAGE, code="payment_declined")

    payment_id = conn.execute(text(
        """INSERT INTO payment (proposal_id, customer_id, idempotency_key, method, payer_ref_masked,
               amount, status, gateway_ref, completed_at)
           VALUES (:prop, :cid, :key, :m, :masked, :amt, 'succeeded', :ref, now())
           RETURNING id"""
    ), {"prop": proposal["id"], "cid": customer_id, "key": key, "m": req.method, "masked": masked,
        "amt": amount, "ref": result.gateway_ref}).scalar_one()

    policy_no = policies.issue(conn, proposal, payment_id)
    conn.execute(text("UPDATE proposal SET status = 'paid' WHERE id = :id"), {"id": proposal["id"]})
    policy = policies.get_policy(conn, customer_id, policy_no)
    policy_id = conn.execute(text("SELECT id FROM policy WHERE policy_no = :no"),
                             {"no": policy_no}).scalar_one()

    record(conn, action="payment.succeeded", entity="payment", entity_id=payment_id,
           actor_id=customer_id, actor_role="customer",
           details={"proposal_no": proposal_no, "policy_no": policy_no, "method": req.method,
                    "amount": str(amount), "gateway_ref": result.gateway_ref,
                    "payer_ref_masked": masked})
    conn.execute(text(
        """INSERT INTO notification (user_id, channel, template, subject, body, entity, entity_id,
               status, sent_at)
           VALUES (:u, 'email', 'policy_issued', :subject, :body, 'policy', :p, 'sent', now())"""
    ), {"u": customer_id, "p": policy_id, "subject": f"Your policy {policy_no} is issued",
        "body": (f"Thank you. {inr(amount)} received for {proposal['plan_name']} "
                 f"({proposal['insurer']}). Policy {policy_no} runs from "
                 f"{policy.start_date:%d %b %Y} to {policy.end_date:%d %b %Y}. "
                 f"You may cancel within the free-look period, until "
                 f"{policy.free_look_end:%d %b %Y}, for a full refund.")})

    out = PaymentOut(
        payment_ref=result.gateway_ref, status="succeeded", method=req.method, amount=amount,
        payer_ref_masked=masked, proposal_no=proposal_no, policy_no=policy_no,
        start_date=policy.start_date, end_date=policy.end_date, free_look_end=policy.free_look_end,
        message=(f"Payment of {inr(amount)} received. Policy {policy_no} is issued and your cover "
                 f"starts on {policy.start_date:%d %b %Y}."),
    )
    _finish_key(conn, customer_id, key, "completed", 200, out.model_dump(mode="json"))
    return out
