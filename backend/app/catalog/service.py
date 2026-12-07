"""Plan catalogue: list with premiums, filter and sort, side-by-side comparison.

Premiums come only from pricing.engine.quote(), one call per plan, with the same tables,
so the list, the comparison and the breakdown always agree. The filter/sort helpers are
plain functions so the AI plan advisor (step 10) can reuse them in code.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import Connection, text

from app.core.clock import today
from app.core.errors import AppError
from app.pricing.engine import Member, QuoteInput, QuoteInputError, RatingTables, quote
from app.pricing.schemas import PremiumOut
from app.pricing.service import city_for_pin
from app.pricing.tables import load_tables

MAX_COMPARE = 3
SortKey = Literal["recommended", "premium", "waiting", "hospitals"]


class PlanOut(BaseModel):
    code: str
    name: str
    insurer: str
    insurer_code: str
    room_rent_rule: str
    copay_pct: Decimal
    ped_waiting_months: int
    restoration: str
    maternity_cover: str
    maternity_covered: bool
    cashless_hospitals: int
    claim_settlement_ratio: Decimal
    is_popular: bool
    cover_options: list[Decimal]
    current_wording_version: str | None = None
    premium: PremiumOut | None = None


class PlanListOut(BaseModel):
    rating_version: str
    online_discount_pct: Decimal
    cover_options: list[Decimal]
    addons: list[dict]
    city: str | None = None
    family_label: str | None = None
    total_plans: int
    plans: list[PlanOut]


class CompareOut(BaseModel):
    rating_version: str
    plans: list[PlanOut]
    # Which feature is "best" on each row, by plan code (for highlighting).
    best: dict[str, list[str]]


@dataclass(frozen=True)
class PlanFilters:
    no_copay: bool = False
    maternity: bool = False
    max_waiting_months: int | None = None
    max_premium: Decimal | None = None


def parse_members(raw: str | None) -> tuple[Member, ...] | None:
    """'self:35,spouse:33,son:6' -> members. None or empty -> no premiums requested."""
    if raw is None or not raw.strip():
        return None
    members = []
    for part in raw.split(","):
        rel, sep, age = part.strip().partition(":")
        rel = rel.strip().lower()
        if not sep or rel not in ("self", "spouse", "son", "daughter") or not age.strip().isdigit():
            raise AppError(422, "Members must look like self:35,spouse:33,son:6.", code="bad_members",
                           field="members")
        members.append(Member(rel, int(age)))  # type: ignore[arg-type]
    if len(members) > 4:
        raise AppError(422, "Cover up to two adults and two children.", code="too_many_members", field="members")
    return tuple(members)


def _load_plans(conn: Connection, codes: list[str] | None = None) -> list[dict]:
    sql = """
        SELECT p.code, p.name, i.name AS insurer, i.code AS insurer_code, p.room_rent_rule, p.copay_pct,
               p.ped_waiting_months, p.restoration, p.maternity_cover, p.maternity_covered,
               p.cashless_hospitals, p.claim_settlement_ratio, p.is_popular, p.display_order,
               (SELECT w.version FROM plan_wording w
                 WHERE w.plan_id = p.id AND w.effective_from <= :d
                   AND (w.effective_to IS NULL OR w.effective_to >= :d)) AS current_wording_version
        FROM plan p JOIN insurer i ON i.id = p.insurer_id
        WHERE p.status = 'active' AND p.product_line = 'health'
    """
    params: dict = {"d": today()}
    if codes is not None:
        sql += " AND p.code = ANY(:codes)"
        params["codes"] = codes
    return [dict(r) for r in conn.execute(text(sql + " ORDER BY p.display_order, p.code"), params).mappings()]


def _price(tables: RatingTables, plan_code: str, members, sum_insured) -> PremiumOut | None:
    if members is None or sum_insured is None:
        return None
    try:
        return PremiumOut.of(quote(tables, QuoteInput(plan_code, sum_insured, members)))
    except QuoteInputError as exc:
        raise AppError(422, str(exc), code=exc.code, field=exc.field) from exc


def _to_out(row: dict, tables: RatingTables, members, sum_insured) -> PlanOut:
    return PlanOut(
        **{k: row[k] for k in PlanOut.model_fields if k in row},
        cover_options=tables.covers_for(row["code"]),
        premium=_price(tables, row["code"], members, sum_insured),
    )


def apply_filters(plans: list[PlanOut], f: PlanFilters) -> list[PlanOut]:
    out = []
    for p in plans:
        if f.no_copay and p.copay_pct > 0:
            continue
        if f.maternity and not p.maternity_covered:
            continue
        if f.max_waiting_months is not None and p.ped_waiting_months > f.max_waiting_months:
            continue
        if f.max_premium is not None and (p.premium is None or not p.premium.rated
                                          or p.premium.plan_premium > f.max_premium):
            continue
        out.append(p)
    return out


def sort_plans(plans: list[PlanOut], key: SortKey) -> list[PlanOut]:
    unrated = Decimal("Infinity")

    def premium(p: PlanOut) -> Decimal:
        return p.premium.plan_premium if p.premium and p.premium.rated else unrated

    if key == "premium":
        return sorted(plans, key=lambda p: (premium(p), p.code))
    if key == "waiting":
        return sorted(plans, key=lambda p: (p.ped_waiting_months, premium(p), p.code))
    if key == "hospitals":
        return sorted(plans, key=lambda p: (-p.cashless_hospitals, premium(p), p.code))
    return plans  # recommended = catalogue display order


def list_plans(conn: Connection, *, members=None, sum_insured: Decimal | None = None,
               pin: str | None = None, filters: PlanFilters = PlanFilters(),
               sort: SortKey = "recommended") -> PlanListOut:
    tables = load_tables(conn)
    if sum_insured is not None:
        sum_insured = sum_insured.quantize(Decimal("0.01"))
    rows = _load_plans(conn)
    plans = [_to_out(r, tables, members, sum_insured) for r in rows]
    shown = sort_plans(apply_filters(plans, filters), sort)
    family_label = next((p.premium.family_label for p in plans if p.premium and p.premium.family_label), None)
    return PlanListOut(
        rating_version=tables.version,
        online_discount_pct=tables.online_discount_pct,
        cover_options=tables.all_covers(),
        addons=[{"code": a.code, "name": a.name, "price": a.price} for a in tables.addons.values()],
        city=city_for_pin(conn, pin),
        family_label=family_label,
        total_plans=len(plans),
        plans=shown,
    )


def get_plan(conn: Connection, code: str, *, members=None, sum_insured=None) -> PlanOut:
    rows = _load_plans(conn, [code.upper()])
    if not rows:
        raise AppError(404, "This plan is not available.", code="not_found")
    tables = load_tables(conn)
    return _to_out(rows[0], tables, members, sum_insured.quantize(Decimal("0.01")) if sum_insured else None)


def compare(conn: Connection, codes: list[str], *, members=None, sum_insured=None) -> CompareOut:
    codes = list(dict.fromkeys(c.strip().upper() for c in codes if c.strip()))
    if len(codes) < 2:
        raise AppError(422, "Choose at least two plans to compare.", code="too_few_plans", field="ids")
    if len(codes) > MAX_COMPARE:
        raise AppError(422, f"Compare up to {MAX_COMPARE} plans at a time.", code="too_many_plans", field="ids")
    rows = {r["code"]: r for r in _load_plans(conn, codes)}
    missing = [c for c in codes if c not in rows]
    if missing:
        raise AppError(404, f"Plan not found: {', '.join(missing)}.", code="not_found", field="ids")
    tables = load_tables(conn)
    si = sum_insured.quantize(Decimal("0.01")) if sum_insured else None
    plans = [_to_out(rows[c], tables, members, si) for c in codes]

    def winners(values: dict[str, Decimal | int], best_is_low: bool) -> list[str]:
        if not values:
            return []
        target = min(values.values()) if best_is_low else max(values.values())
        return [c for c, v in values.items() if v == target]

    rated = {p.code: p.premium.plan_premium for p in plans if p.premium and p.premium.rated}
    best = {
        "premium": winners(rated, True),
        "copay": winners({p.code: p.copay_pct for p in plans}, True),
        "waiting": winners({p.code: p.ped_waiting_months for p in plans}, True),
        "hospitals": winners({p.code: p.cashless_hospitals for p in plans}, False),
        "claims": winners({p.code: p.claim_settlement_ratio for p in plans}, False),
        "maternity": [p.code for p in plans if p.maternity_covered],
    }
    return CompareOut(rating_version=tables.version, plans=plans, best=best)
