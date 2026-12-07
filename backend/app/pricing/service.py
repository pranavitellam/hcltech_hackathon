"""Quote preview (public) and saved quotes (customer). A saved quote stores the engine's
numbers exactly; reading it back returns the stored row, never a fresh calculation, so the
same value appears on every screen and in the proposal (step 4)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import Connection, text

from app.audit.service import record
from app.core.clock import today
from app.core.errors import AppError
from app.pricing.engine import QuoteInputError, QuoteResult, inr, lakh_label, quote
from app.pricing.schemas import AddonLineOut, MemberIn, PremiumOut, QuotePreviewOut, QuoteRequest, SavedQuoteOut
from app.pricing.tables import load_tables


def city_for_pin(conn: Connection, pin: str | None) -> str | None:
    if not pin:
        return None
    return conn.execute(text("SELECT city FROM pin_region WHERE prefix = :p"), {"p": pin[:3]}).scalar()


def _plan_meta(conn: Connection, code: str) -> dict:
    row = conn.execute(text(
        """SELECT p.id, p.code, p.short_code, p.name, i.name AS insurer
           FROM plan p JOIN insurer i ON i.id = p.insurer_id
           WHERE p.code = :c AND p.status = 'active'"""
    ), {"c": code}).mappings().first()
    if row is None:
        raise AppError(404, "This plan is not available.", code="unknown_plan", field="plan_code")
    return dict(row)


def run_engine(conn: Connection, req: QuoteRequest) -> QuoteResult:
    try:
        return quote(load_tables(conn), req.to_input())
    except QuoteInputError as exc:
        raise AppError(422, str(exc), code=exc.code, field=exc.field) from exc


def preview(conn: Connection, req: QuoteRequest) -> QuotePreviewOut:
    meta = _plan_meta(conn, req.plan_code.strip().upper())
    result = run_engine(conn, req)
    return QuotePreviewOut(
        plan_name=meta["name"], insurer=meta["insurer"],
        city=city_for_pin(conn, req.pin_code), premium=PremiumOut.of(result),
    )


def _quote_ref_base(short_code: str, sum_insured: Decimal) -> str:
    lakhs = (sum_insured / Decimal(100000)).normalize()
    d = today()
    return f"{short_code}-{lakhs:f}L-{d:%Y}-{d:%m%d}"


def save_quote(conn: Connection, customer_id: uuid.UUID, req: QuoteRequest) -> SavedQuoteOut:
    meta = _plan_meta(conn, req.plan_code.strip().upper())
    tables = load_tables(conn)
    try:
        result = quote(tables, req.to_input())
    except QuoteInputError as exc:
        raise AppError(422, str(exc), code=exc.code, field=exc.field) from exc
    if not result.rated:
        raise AppError(422, result.not_rated_reason or "This combination cannot be priced online.",
                       code=result.not_rated_code or "not_rated")

    valid_till = today() + timedelta(days=tables.quote_validity_days)
    members = [{"relationship": m.relationship, "age": m.age} for m in req.members]
    base_ref = _quote_ref_base(meta["short_code"], result.sum_insured)

    # First quote of the day for this plan and cover gets the plain reference
    # (FS-10L-2026-1125); later ones get -2, -3 ... The unique index decides races.
    quote_id = None
    for n in range(1, 1000):
        ref = base_ref if n == 1 else f"{base_ref}-{n}"
        with conn.begin_nested():
            quote_id = conn.execute(text(
                """INSERT INTO quote (quote_ref, customer_id, plan_id, rating_version, sum_insured, members,
                       family_type, eldest_age, pin_code, base_premium, family_factor, age_factor,
                       plan_premium, discount, addons_total, tax_rate, taxes, total, monthly_equivalent, valid_till)
                   VALUES (:ref, :cid, :pid, :rv, :si, CAST(:members AS jsonb), :ft, :eldest, :pin, :base, :ff, :af,
                       :pp, :disc, :at, :tr, :tax, :total, :monthly, :vt)
                   ON CONFLICT (quote_ref) DO NOTHING
                   RETURNING id"""
            ), {
                "ref": ref, "cid": customer_id, "pid": meta["id"], "rv": result.rating_version,
                "si": result.sum_insured, "members": json.dumps(members), "ft": result.family_type,
                "eldest": result.eldest_age, "pin": req.pin_code, "base": result.base_premium,
                "ff": result.family_factor, "af": result.age_factor, "pp": result.plan_premium,
                "disc": result.discount, "at": result.addons_total, "tr": result.tax_rate,
                "tax": result.taxes, "total": result.total, "monthly": result.monthly_equivalent, "vt": valid_till,
            }).scalar()
        if quote_id:
            break
    if not quote_id:
        raise AppError(503, "Could not save the quote. Please try again.", code="quote_ref_exhausted")

    for a in result.addons:
        conn.execute(text(
            """INSERT INTO quote_addon (quote_id, addon_id, price)
               SELECT :q, id, :price FROM addon WHERE rating_version = :rv AND code = :code"""
        ), {"q": quote_id, "price": a.price, "rv": result.rating_version, "code": a.code})

    # SS-C5: "email" the quote. The mock channel records the message as sent.
    conn.execute(text(
        """INSERT INTO notification (user_id, channel, template, subject, body, entity, entity_id, status, sent_at)
           VALUES (:u, 'email', 'quote_saved', :subject, :body, 'quote', :q, 'sent', now())"""
    ), {
        "u": customer_id, "q": quote_id,
        "subject": f"Your SecureShield quote {ref}",
        "body": (f"{meta['name']} ({meta['insurer']}), cover {lakh_label(result.sum_insured)}: "
                 f"{inr(result.total)} a year. Quote {ref} is valid until {valid_till:%d %b %Y}."),
    })
    record(conn, action="quote.saved", entity="quote", entity_id=quote_id, actor_id=customer_id,
           actor_role="customer", details={"quote_ref": ref, "plan": meta["code"],
                                           "sum_insured": str(result.sum_insured), "total": str(result.total),
                                           "rating_version": result.rating_version})
    return get_quote(conn, customer_id, ref)


_SELECT = """
    SELECT q.id, q.quote_ref, p.code AS plan_code, p.name AS plan_name, i.name AS insurer, q.sum_insured,
           q.members, q.pin_code, q.rating_version, q.family_type, q.eldest_age, q.base_premium,
           q.family_factor, q.age_factor, q.plan_premium, q.discount, q.addons_total, q.tax_rate,
           q.taxes, q.total, q.monthly_equivalent, q.valid_till,
           EXISTS (SELECT 1 FROM notification n WHERE n.entity = 'quote' AND n.entity_id = q.id
                   AND n.channel = 'email' AND n.status = 'sent') AS emailed
    FROM quote q JOIN plan p ON p.id = q.plan_id JOIN insurer i ON i.id = p.insurer_id
    WHERE q.customer_id = :cid
"""


def _out(conn: Connection, row) -> SavedQuoteOut:
    addons = conn.execute(text(
        """SELECT a.code, a.name, qa.price FROM quote_addon qa JOIN addon a ON a.id = qa.addon_id
           WHERE qa.quote_id = :q ORDER BY qa.price DESC"""
    ), {"q": row["id"]}).mappings().all()
    data = {k: row[k] for k in SavedQuoteOut.model_fields if k in row.keys()}
    data["members"] = [MemberIn(**m) for m in row["members"]]
    data["addons"] = [AddonLineOut(**a) for a in addons]
    data["city"] = city_for_pin(conn, row["pin_code"])
    data["expired"] = row["valid_till"] < today()
    return SavedQuoteOut(**data)


def get_quote(conn: Connection, customer_id: uuid.UUID, quote_ref: str) -> SavedQuoteOut:
    row = conn.execute(text(_SELECT + " AND q.quote_ref = :ref"),
                       {"cid": customer_id, "ref": quote_ref}).mappings().first()
    if row is None:
        # Same answer whether the quote does not exist or belongs to someone else.
        raise AppError(404, "Quote not found.", code="not_found")
    return _out(conn, row)


def list_quotes(conn: Connection, customer_id: uuid.UUID, limit: int = 20) -> list[SavedQuoteOut]:
    rows = conn.execute(text(_SELECT + " ORDER BY q.created_at DESC LIMIT :lim"),
                        {"cid": customer_id, "lim": limit}).mappings().all()
    return [_out(conn, r) for r in rows]
