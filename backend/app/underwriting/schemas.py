"""Proposal API shapes. The customer sends who is covered (with dates of birth), what
they declare, the nominee and the address. The underwriting result is never sent by the
client: it is computed on the server and stored with the proposal."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.underwriting.engine import CONDITIONS

Relationship = Literal["self", "spouse", "son", "daughter"]
NOMINEE_RELATIONSHIPS = ("spouse", "son", "daughter", "father", "mother", "brother", "sister", "other")


def check_name(value: str) -> str:
    value = " ".join(value.split())
    if len(value) < 2 or len(value) > 80:
        raise ValueError("Enter the full name as it appears on the ID.")
    if not re.fullmatch(r"[A-Za-z][A-Za-z .'-]*", value):
        raise ValueError("Use letters, spaces, apostrophes, hyphens and full stops only.")
    return value


class ConditionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    condition: str
    since_year: int = Field(ge=1900, le=2100)
    detail: str | None = Field(None, max_length=200)

    @field_validator("condition")
    @classmethod
    def _known(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in CONDITIONS:
            raise ValueError("Choose a condition from the list.")
        return v


class MemberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    relationship: Relationship
    dob: date
    has_condition: bool = False
    conditions: list[ConditionIn] = Field(default_factory=list, max_length=6)

    _name = field_validator("name")(classmethod(lambda cls, v: check_name(v)))

    @model_validator(mode="after")
    def _consistent(self):
        if self.has_condition and not self.conditions:
            raise ValueError("Add at least one condition, or answer No.")
        if not self.has_condition and self.conditions:
            raise ValueError("Answer Yes to declare a condition.")
        return self

    @field_validator("dob")
    @classmethod
    def _not_future(cls, v: date) -> date:
        from app.core.clock import today

        if v > today():
            raise ValueError("Enter a date of birth in the past.")
        return v


class ProposalUpdate(BaseModel):
    """Everything on the proposal form. Any part can be saved on its own (SS-D5:
    save and resume), so every field is optional until the proposal is submitted."""
    model_config = ConfigDict(extra="forbid")
    members: list[MemberIn] | None = Field(None, min_length=1, max_length=4)
    nominee_name: str | None = None
    nominee_relationship: str | None = None
    nominee_share: Decimal | None = Field(None, gt=0, le=100)
    address_line1: str | None = Field(None, max_length=120)
    address_line2: str | None = Field(None, max_length=120)
    city: str | None = Field(None, max_length=60)
    state: str | None = Field(None, max_length=60)
    pin_code: str | None = None
    declaration_accepted: bool | None = None
    wording_read: bool | None = None

    @field_validator("nominee_name")
    @classmethod
    def _nominee(cls, v: str | None) -> str | None:
        return None if v is None or not v.strip() else check_name(v)

    @field_validator("nominee_relationship")
    @classmethod
    def _rel(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip().lower()
        if v not in NOMINEE_RELATIONSHIPS:
            raise ValueError("Choose the nominee's relationship from the list.")
        return v

    @field_validator("pin_code")
    @classmethod
    def _pin(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if not re.fullmatch(r"[1-9][0-9]{5}", v):
            raise ValueError("Enter a 6-digit PIN code.")
        return v


class ProposalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote_ref: str = Field(min_length=3, max_length=40)


class ReviewDecision(BaseModel):
    """An underwriter's decision on a referred proposal."""
    model_config = ConfigDict(extra="forbid")
    decision: Literal["accept", "decline"]
    note: str = Field(min_length=3, max_length=500)


# --- Responses -----------------------------------------------------------------------

class ConditionOut(BaseModel):
    condition: str
    label: str
    since_year: int
    detail: str | None = None


class MemberOut(BaseModel):
    name: str
    relationship: Relationship
    dob: date
    age_at_start: int
    has_condition: bool
    conditions: list[ConditionOut] = []
    uw_result: str | None = None
    uw_reason: str | None = None


class FindingOut(BaseModel):
    rule: str
    member: str | None = None
    result: str
    reason: str


class QuoteSummary(BaseModel):
    quote_ref: str
    plan_code: str
    plan_name: str
    insurer: str
    sum_insured: Decimal
    total: Decimal
    valid_till: date
    expired: bool


class ProposalOut(BaseModel):
    proposal_no: str
    status: str
    quote: QuoteSummary
    inception_date: date
    members: list[MemberOut] = []
    nominee_name: str | None = None
    nominee_relationship: str | None = None
    nominee_share: Decimal | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    pin_code: str | None = None
    declaration_accepted: bool = False
    wording_read: bool = False
    # Set once underwriting has run.
    uw_result: str | None = None
    uw_headline: str | None = None
    uw_findings: list[FindingOut] = []
    uw_checked_at: str | None = None
    can_pay: bool = False
    missing: list[str] = []          # what still has to be filled in before submitting
    review_note: str | None = None
    reviewed_at: str | None = None


class ReferredProposalOut(BaseModel):
    """The underwriter's queue row: no PAN, no contact details."""
    proposal_no: str
    customer_name: str
    plan_name: str
    sum_insured: Decimal
    total: Decimal
    submitted_at: str
    reasons: list[FindingOut] = []
    members: list[MemberOut] = []
