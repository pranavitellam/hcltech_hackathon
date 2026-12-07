"""Claim API shapes. Amounts, statuses and document requirements are all decided on
the server; the client only sends what the customer typed."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Mode = Literal["cashless", "reimbursement"]
DocType = Literal["id_card", "doctors_advice", "cost_estimate", "discharge_summary", "final_bill"]
ClaimDecision = Literal["approve", "reject", "query"]


def _clean(value: str, what: str, *, low: int = 2, high: int = 120) -> str:
    value = " ".join(value.split())
    if len(value) < low or len(value) > high:
        raise ValueError(f"Enter the {what}.")
    return value


class ClaimCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_no: str = Field(min_length=3, max_length=40)
    member: str = Field(min_length=2, max_length=80)
    hospital_name: str = Field(min_length=2, max_length=120)
    hospital_city: str | None = Field(None, max_length=60)
    admission_date: date
    discharge_date: date | None = None
    mode: Mode
    estimate_amount: Decimal = Field(gt=0, le=Decimal("100000000"))
    diagnosis: str | None = Field(None, max_length=200)
    procedure_name: str | None = Field(None, max_length=120)

    @field_validator("hospital_name")
    @classmethod
    def _hospital(cls, v: str) -> str:
        return _clean(v, "hospital name")

    @field_validator("member")
    @classmethod
    def _member(cls, v: str) -> str:
        v = " ".join(v.split())
        if not re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,79}", v):
            raise ValueError("Choose the person being treated from the policy.")
        return v

    @model_validator(mode="after")
    def _dates(self):
        if self.discharge_date and self.discharge_date < self.admission_date:
            raise ValueError("Discharge cannot be before admission.")
        return self


class DecisionIn(BaseModel):
    """A claims officer's or manager's decision."""
    model_config = ConfigDict(extra="forbid")
    decision: ClaimDecision
    amount: Decimal | None = Field(None, ge=0, le=Decimal("100000000"))
    reason: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def _amount_matches(self):
        if self.decision == "approve" and self.amount is None:
            raise ValueError("Enter the amount you are approving.")
        if self.decision == "reject" and self.amount not in (None, Decimal("0")):
            raise ValueError("A rejected claim cannot carry an approved amount.")
        return self


# --- Responses -----------------------------------------------------------------------

class EventOut(BaseModel):
    step: str
    label: str
    status: str
    occurred_at: str
    note: str | None = None


class DocumentOut(BaseModel):
    doc_type: str
    label: str
    status: str
    due: bool
    original_filename: str | None = None
    size_bytes: int | None = None
    uploaded_at: str | None = None


class CheckOut(BaseModel):
    code: str
    label: str
    result: str
    detail: str


class ReadinessOut(BaseModel):
    claim_no: str
    checks: list[CheckOut] = []
    missing_documents: list[str] = []
    non_payable_items: list[str] = []
    wording_version: str
    disclaimer: str


class ClaimOut(BaseModel):
    claim_no: str
    policy_no: str
    plan_name: str
    member_name: str
    hospital_name: str
    hospital_city: str | None = None
    admission_date: date
    discharge_date: date | None = None
    mode: str
    diagnosis: str | None = None
    procedure_name: str | None = None
    estimate_amount: Decimal
    billed_amount: Decimal | None = None
    status: str
    status_label: str
    decision: str | None = None
    approved_amount: Decimal | None = None
    decision_reason: str | None = None
    decided_at: str | None = None
    intimated_at: str
    events: list[EventOut] = []
    documents: list[DocumentOut] = []
    documents_due: list[str] = []
    readiness: ReadinessOut | None = None


class QueueRowOut(BaseModel):
    """The staff queue row: no PAN, no contact details."""
    claim_no: str
    customer_name: str
    policy_no: str
    plan_name: str
    member_name: str
    hospital_name: str
    hospital_city: str | None = None
    admission_date: date
    mode: str
    estimate_amount: Decimal
    billed_amount: Decimal | None = None
    amount_at_stake: Decimal
    status: str
    status_label: str
    intimated_at: str
    documents_due: list[str] = []
    beyond_my_authority: bool = False


class QueueOut(BaseModel):
    my_role: str
    max_claim_amount: Decimal | None = None
    authority_note: str
    claims: list[QueueRowOut] = []
