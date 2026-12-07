"""API shapes for paying for a proposal. The request carries no amount: the amount
charged is always the total stored on the quote behind the proposal."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Method = Literal["upi", "card", "netbanking"]


class PaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_no: str = Field(min_length=1, max_length=40)
    method: Method
    vpa: str | None = Field(default=None, max_length=100)
    bank: str | None = Field(default=None, max_length=60)

    @model_validator(mode="after")
    def _payer(self):
        if self.method == "upi" and not (self.vpa or "").strip():
            raise ValueError("Enter your UPI ID.")
        return self

    @property
    def payer_ref(self) -> str | None:
        if self.method == "upi":
            return (self.vpa or "").strip()
        if self.method == "netbanking":
            return (self.bank or "").strip() or None
        return None


class PaymentOut(BaseModel):
    payment_ref: str
    status: Literal["succeeded"]
    method: Method
    amount: Decimal
    payer_ref_masked: str | None = None
    proposal_no: str
    policy_no: str
    start_date: date
    end_date: date
    free_look_end: date
    message: str
