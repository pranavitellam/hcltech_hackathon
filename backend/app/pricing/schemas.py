"""API shapes for quotes. Requests carry only what the customer chooses (plan, cover,
members, add-ons, PIN); they have no price fields at all, so a client can never send a
premium. Every number in a response comes from engine.quote()."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.pricing.engine import Member, QuoteInput, QuoteResult

Relationship = Literal["self", "spouse", "son", "daughter"]


class MemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relationship: Relationship
    age: int = Field(ge=0, le=120)


def check_pin(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    value = value.strip()
    if not re.fullmatch(r"[1-9][0-9]{5}", value):
        raise ValueError("Enter a 6-digit PIN code.")
    return value


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_code: str = Field(min_length=1, max_length=20)
    sum_insured: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    members: list[MemberIn] = Field(min_length=1, max_length=4)
    addons: list[str] = Field(default_factory=list, max_length=10)
    pin_code: str | None = None

    @field_validator("pin_code")
    @classmethod
    def _pin(cls, value: str | None) -> str | None:
        return check_pin(value)

    @field_validator("members")
    @classmethod
    def _shape(cls, members: list[MemberIn]) -> list[MemberIn]:
        rels = [m.relationship for m in members]
        if rels.count("self") > 1 or rels.count("spouse") > 1:
            raise ValueError("Add yourself and your spouse at most once each.")
        if not any(r in ("self", "spouse") for r in rels):
            raise ValueError("At least one adult (you or your spouse) must be covered.")
        if sum(r in ("son", "daughter") for r in rels) > 2:
            raise ValueError("Cover up to two children.")
        return members

    def to_input(self) -> QuoteInput:
        return QuoteInput(
            plan_code=self.plan_code.strip().upper(),
            sum_insured=self.sum_insured.quantize(Decimal("0.01")),
            members=tuple(Member(m.relationship, m.age) for m in self.members),
            addon_codes=tuple(a.strip().upper() for a in self.addons),
        )


class TraceStepOut(BaseModel):
    step: str
    label: str
    value: str
    source: str


class AddonLineOut(BaseModel):
    code: str
    name: str
    price: Decimal


class PremiumOut(BaseModel):
    """The engine's result. When rated is False only the reason fields are set."""
    rated: bool
    plan_code: str
    sum_insured: Decimal
    rating_version: str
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
    addons: list[AddonLineOut] = []
    addons_total: Decimal | None = None
    tax_rate: Decimal | None = None
    taxes: Decimal | None = None
    total: Decimal | None = None
    monthly_equivalent: Decimal | None = None
    trace: list[TraceStepOut] = []

    @classmethod
    def of(cls, r: QuoteResult) -> "PremiumOut":
        return cls(
            **{k: getattr(r, k) for k in cls.model_fields if k not in ("addons", "trace")},
            addons=[AddonLineOut(code=a.code, name=a.name, price=a.price) for a in r.addons],
            trace=[TraceStepOut(step=t.step, label=t.label, value=t.value, source=t.source) for t in r.trace],
        )


class QuotePreviewOut(BaseModel):
    plan_name: str
    insurer: str
    city: str | None = None
    premium: PremiumOut


class SavedQuoteOut(BaseModel):
    quote_ref: str
    plan_code: str
    plan_name: str
    insurer: str
    sum_insured: Decimal
    members: list[MemberIn]
    pin_code: str | None
    city: str | None = None
    rating_version: str
    family_type: str
    eldest_age: int
    base_premium: Decimal
    family_factor: Decimal
    age_factor: Decimal
    plan_premium: Decimal
    discount: Decimal
    addons: list[AddonLineOut]
    addons_total: Decimal
    tax_rate: Decimal
    taxes: Decimal
    total: Decimal
    monthly_equivalent: Decimal
    valid_till: date
    expired: bool
    emailed: bool = False
