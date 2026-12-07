"""API shapes for issued policies."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PolicyMemberOut(BaseModel):
    name: str
    relationship: str
    dob: date
    age_at_start: int


class PolicyOut(BaseModel):
    policy_no: str
    status: Literal["active", "cancelled", "expired"]
    display_status: str          # "Starts on 26 Nov 2026" / "Active" / "Expired" / "Cancelled"
    plan_code: str
    plan_name: str
    insurer: str
    sum_insured: Decimal
    premium_paid: Decimal
    inception_date: date
    start_date: date
    end_date: date
    free_look_end: date
    in_free_look: bool
    wording_version: str
    nominee_name: str | None = None
    nominee_relationship: str | None = None
    nominee_share: Decimal | None = None
    members: list[PolicyMemberOut] = []
    proposal_no: str | None = None
    payment_ref: str | None = None
    payment_method: str | None = None
    issued_on: date | None = None
    cancelled_on: date | None = None
    cancel_reason: str | None = None
    refund_amount: Decimal | None = None


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=300)


class CancelOut(BaseModel):
    policy: PolicyOut
    refund_amount: Decimal
    message: str
