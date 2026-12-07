"""The one premium engine. Every screen, the saved quote, the proposal and the AI
advisor get their numbers from quote() and nothing else.

Formula (Use Case 2, SS-C1 and section 3.12):
    plan premium = base(plan, cover) x family-type factor x age-band factor of the eldest,
                   rounded to the rupee, half up
    discount     = online discount % of the plan premium, rounded to the rupee, half up
    add-ons      = sum of fixed add-on prices
    taxes        = tax rate x (plan premium - discount + add-ons), rounded to the rupee
    total        = plan premium - discount + add-ons + taxes
    monthly      = total / 12, rounded to the rupee (display only)

The function is pure: it takes the rating tables as data (RatingTables, loaded from the
database by tables.load_tables) so it can be unit-tested without a database. Money is
Decimal throughout; no float ever touches a premium.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

RUPEE = Decimal("1")
PAISA = Decimal("0.01")

ADULT_RELATIONSHIPS = ("self", "spouse")
CHILD_RELATIONSHIPS = ("son", "daughter")
RELATIONSHIPS = ADULT_RELATIONSHIPS + CHILD_RELATIONSHIPS


def round_rupee(value: Decimal) -> Decimal:
    """Nearest rupee, half up (29,947.50 -> 29,948), kept with two decimals for NUMERIC(12,2)."""
    return value.quantize(RUPEE, rounding=ROUND_HALF_UP).quantize(PAISA)


# ---------------------------------------------------------------------------
# Rating tables (data, loaded from the database)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FamilyFactor:
    key: str
    label: str
    adults: int
    children: int
    value: Decimal


@dataclass(frozen=True)
class AgeBand:
    key: str
    label: str
    min_age: int
    max_age: int
    value: Decimal


@dataclass(frozen=True)
class Addon:
    code: str
    name: str
    price: Decimal


@dataclass(frozen=True)
class PlanRef:
    code: str
    short_code: str
    name: str


@dataclass(frozen=True)
class RatingTables:
    version: str
    online_discount_pct: Decimal
    tax_rate: Decimal
    quote_validity_days: int
    max_rated_sum_insured: Decimal
    plans: dict[str, PlanRef]                              # by plan code
    base: dict[tuple[str, Decimal], Decimal]               # (plan code, sum insured) -> base premium
    family: tuple[FamilyFactor, ...]
    age_bands: tuple[AgeBand, ...]
    addons: dict[str, Addon]                               # by add-on code

    def covers_for(self, plan_code: str) -> list[Decimal]:
        return sorted(si for (code, si) in self.base if code == plan_code)

    def all_covers(self) -> list[Decimal]:
        return sorted({si for (_, si) in self.base})


# ---------------------------------------------------------------------------
# Input and output
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Member:
    relationship: Literal["self", "spouse", "son", "daughter"]
    age: int

    @property
    def is_adult(self) -> bool:
        return self.relationship in ADULT_RELATIONSHIPS


@dataclass(frozen=True)
class QuoteInput:
    plan_code: str
    sum_insured: Decimal
    members: tuple[Member, ...]
    addon_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class TraceStep:
    """One line of the "Why?" explanation: what was used, its value, and where it came from."""
    step: str
    label: str
    value: str
    source: str


@dataclass(frozen=True)
class AddonLine:
    code: str
    name: str
    price: Decimal


@dataclass(frozen=True)
class QuoteResult:
    rated: bool
    plan_code: str
    sum_insured: Decimal
    rating_version: str
    # Set when rated is False: a stable code and a sentence for the customer.
    not_rated_code: str | None = None
    not_rated_reason: str | None = None
    family_type: str | None = None
    family_label: str | None = None
    eldest_age: int | None = None
    age_band: str | None = None
    base_premium: Decimal | None = None
    family_factor: Decimal | None = None
    age_factor: Decimal | None = None
    plan_premium_unrounded: Decimal | None = None
    plan_premium: Decimal | None = None
    discount_pct: Decimal | None = None
    discount: Decimal | None = None
    addons: tuple[AddonLine, ...] = ()
    addons_total: Decimal | None = None
    tax_rate: Decimal | None = None
    taxes: Decimal | None = None
    total: Decimal | None = None
    monthly_equivalent: Decimal | None = None
    trace: tuple[TraceStep, ...] = field(default_factory=tuple)


class QuoteInputError(ValueError):
    """The request itself is malformed (unknown plan or add-on, impossible family)."""

    def __init__(self, message: str, field: str | None = None, code: str = "invalid_quote"):
        super().__init__(message)
        self.field = field
        self.code = code


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def lakh_label(amount: Decimal) -> str:
    lakhs = amount / Decimal(100000)
    text = f"{lakhs.normalize():f}"
    return f"INR {text} lakh"


def inr(amount: Decimal) -> str:
    """Indian digit grouping: 1250000 -> 12,50,000. Shows paise only when present."""
    q = amount.quantize(PAISA)
    whole, frac = f"{q:f}".split(".")
    sign = ""
    if whole.startswith("-"):
        sign, whole = "-", whole[1:]
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"INR {sign}{whole}" + (f".{frac}" if frac != "00" else "")


def _validate_members(members: tuple[Member, ...]) -> tuple[int, int]:
    if not members:
        raise QuoteInputError("Add at least one person to cover.", "members", "members_required")
    if len(members) > 4:
        raise QuoteInputError("Cover up to two adults and two children.", "members", "too_many_members")
    for m in members:
        if m.relationship not in RELATIONSHIPS:
            raise QuoteInputError(f"Unknown relationship '{m.relationship}'.", "members", "bad_relationship")
        if not 0 <= m.age <= 120:
            raise QuoteInputError("Enter an age between 0 and 120.", "members", "bad_age")
    rels = [m.relationship for m in members]
    if rels.count("self") > 1 or rels.count("spouse") > 1:
        raise QuoteInputError("Add yourself and your spouse at most once each.", "members", "duplicate_member")
    adults = sum(1 for m in members if m.is_adult)
    children = len(members) - adults
    if adults == 0:
        raise QuoteInputError("At least one adult (you or your spouse) must be covered.", "members", "adult_required")
    if children > 2:
        raise QuoteInputError("Cover up to two children.", "members", "too_many_children")
    return adults, children


def _not_rated(inp: QuoteInput, tables: RatingTables, code: str, reason: str, **extra) -> QuoteResult:
    return QuoteResult(
        rated=False, plan_code=inp.plan_code, sum_insured=inp.sum_insured,
        rating_version=tables.version, not_rated_code=code, not_rated_reason=reason, **extra,
    )


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------

def quote(tables: RatingTables, inp: QuoteInput) -> QuoteResult:
    plan = tables.plans.get(inp.plan_code)
    if plan is None:
        raise QuoteInputError("This plan is not available.", "plan_code", "unknown_plan")

    unknown = [c for c in inp.addon_codes if c not in tables.addons]
    if unknown:
        raise QuoteInputError(f"Unknown add-on: {', '.join(unknown)}.", "addons", "unknown_addon")
    if len(set(inp.addon_codes)) != len(inp.addon_codes):
        raise QuoteInputError("Each add-on can be chosen once.", "addons", "duplicate_addon")

    adults, children = _validate_members(inp.members)
    eldest = max(m.age for m in inp.members)
    si = inp.sum_insured
    cover = lakh_label(si)

    # Cover above the rated limit is never priced online; it goes to underwriting.
    if si > tables.max_rated_sum_insured:
        return _not_rated(
            inp, tables, "cover_needs_underwriting",
            f"Cover above {lakh_label(tables.max_rated_sum_insured)} is not priced online; "
            "it needs medical tests and an underwriter's review.",
            eldest_age=eldest,
        )

    base = tables.base.get((plan.code, si))
    if base is None:
        offered = ", ".join(lakh_label(c) for c in tables.covers_for(plan.code)) or "none"
        return _not_rated(
            inp, tables, "cover_not_offered",
            f"{plan.name} is not offered at {cover}. Available: {offered}.",
            eldest_age=eldest,
        )

    fam = next((f for f in tables.family if f.adults == adults and f.children == children), None)
    if fam is None:
        return _not_rated(
            inp, tables, "family_not_rated",
            f"A family of {adults} adult{'s' if adults > 1 else ''} and {children} "
            f"child{'ren' if children != 1 else ''} is not in the rating table; "
            "an underwriter can quote it.",
            eldest_age=eldest,
        )

    band = next((b for b in tables.age_bands if b.min_age <= eldest <= b.max_age), None)
    if band is None:
        top = max(b.max_age for b in tables.age_bands)
        return _not_rated(
            inp, tables, "age_not_rated",
            f"The eldest member is {eldest}. Online prices cover ages up to {top}; "
            "older members are priced by an underwriter after the proposal.",
            family_type=fam.key, family_label=fam.label, eldest_age=eldest,
        )

    unrounded = base * fam.value * band.value
    plan_premium = round_rupee(unrounded)
    discount = round_rupee(plan_premium * tables.online_discount_pct)
    lines = tuple(
        AddonLine(a.code, a.name, a.price)
        for a in (tables.addons[c] for c in inp.addon_codes)
    )
    addons_total = sum((a.price for a in lines), Decimal("0.00")).quantize(PAISA)
    taxable = plan_premium - discount + addons_total
    taxes = round_rupee(taxable * tables.tax_rate)
    total = (taxable + taxes).quantize(PAISA)
    monthly = round_rupee(total / 12)

    pct = (tables.online_discount_pct * 100).normalize()
    tax_pct = (tables.tax_rate * 100).normalize()
    rt = f"rating table {tables.version}"
    trace = [
        TraceStep("base", f"Base premium, {plan.name} at {cover}", inr(base), rt),
        TraceStep("family_factor", f"Family type: {fam.label}", f"x {fam.value.quantize(PAISA)}", rt),
        TraceStep("age_factor", f"Age band of the eldest member ({eldest}): {band.label}",
                  f"x {band.value.quantize(PAISA)}", rt),
        TraceStep("plan_premium", "Plan premium, rounded to the rupee (half up)",
                  inr(plan_premium) + ("" if unrounded == plan_premium else f" (from {unrounded.normalize():f})"),
                  "calculated"),
        TraceStep("discount", f"Online purchase discount ({pct:f}% of the plan premium)",
                  f"- {inr(discount)}", rt),
    ]
    for a in lines:
        trace.append(TraceStep(f"addon:{a.code}", a.name, f"+ {inr(a.price)}", rt))
    trace += [
        TraceStep("taxes", f"Taxes ({tax_pct:f}%, configured)", inr(taxes), rt),
        TraceStep("total", "Total payable for 1 year", inr(total), "calculated"),
        TraceStep("monthly", "About this much a month", inr(monthly), "calculated"),
    ]

    return QuoteResult(
        rated=True, plan_code=plan.code, sum_insured=si, rating_version=tables.version,
        family_type=fam.key, family_label=fam.label, eldest_age=eldest, age_band=band.key,
        base_premium=base, family_factor=fam.value, age_factor=band.value,
        plan_premium_unrounded=unrounded, plan_premium=plan_premium,
        discount_pct=tables.online_discount_pct, discount=discount,
        addons=lines, addons_total=addons_total, tax_rate=tables.tax_rate, taxes=taxes,
        total=total, monthly_equivalent=monthly, trace=tuple(trace),
    )
