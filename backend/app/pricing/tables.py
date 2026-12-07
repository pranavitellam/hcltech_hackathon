"""Load the active rating version from the database into engine.RatingTables.

Read on every call (a handful of small rows), so a change to the seed or to the rating
tables in the database is picked up at once without a cache to invalidate.
"""

from __future__ import annotations

from sqlalchemy import Connection, text

from app.core.errors import AppError
from app.pricing.engine import Addon, AgeBand, FamilyFactor, PlanRef, RatingTables


def load_tables(conn: Connection) -> RatingTables:
    rv = conn.execute(text(
        """SELECT version, online_discount_pct, tax_rate, quote_validity_days, max_rated_sum_insured
           FROM rating_version WHERE is_active"""
    )).mappings().first()
    if rv is None:
        raise AppError(503, "Prices are not available right now. Please try again later.", code="rating_unavailable")
    version = rv["version"]

    plans = {
        r["code"]: PlanRef(r["code"], r["short_code"], r["name"])
        for r in conn.execute(text(
            "SELECT code, short_code, name FROM plan WHERE status = 'active' AND product_line = 'health'"
        )).mappings()
    }
    base = {
        (r["code"], r["sum_insured"]): r["base_premium"]
        for r in conn.execute(text(
            """SELECT p.code, b.sum_insured, b.base_premium
               FROM rating_base b JOIN plan p ON p.id = b.plan_id
               WHERE b.rating_version = :v AND p.status = 'active'"""
        ), {"v": version}).mappings()
    }
    factors = conn.execute(text(
        """SELECT factor_type, key, label, value, adults, children, min_age, max_age
           FROM rating_factor WHERE rating_version = :v ORDER BY factor_type, min_age NULLS FIRST, key"""
    ), {"v": version}).mappings().all()
    family = tuple(
        FamilyFactor(f["key"], f["label"], f["adults"], f["children"], f["value"])
        for f in factors if f["factor_type"] == "family"
    )
    bands = tuple(
        AgeBand(f["key"], f["label"], f["min_age"], f["max_age"], f["value"])
        for f in factors if f["factor_type"] == "age_band"
    )
    addons = {
        r["code"]: Addon(r["code"], r["name"], r["price"])
        for r in conn.execute(text(
            "SELECT code, name, price FROM addon WHERE rating_version = :v AND status = 'active' ORDER BY price DESC"
        ), {"v": version}).mappings()
    }
    return RatingTables(
        version=version,
        online_discount_pct=rv["online_discount_pct"],
        tax_rate=rv["tax_rate"],
        quote_validity_days=rv["quote_validity_days"],
        max_rated_sum_insured=rv["max_rated_sum_insured"],
        plans=plans, base=base, family=family, age_bands=bands, addons=addons,
    )
