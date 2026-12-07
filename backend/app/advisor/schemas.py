"""Request and response shapes for AI-A, the plan advisor.

Two rules are enforced here rather than in prose:

* `NeedIn` is what the model is allowed to say. It carries no money the model made up:
  `extra="ignore"` means a reply containing "annualPremium": 99999 loses that key at the
  door. Every rupee in the response comes from the rating engine through catalog.service.
* The response always carries `disclaimer`, and `recommendations` is empty whenever
  `clarifyingQuestion` is set.

Field names are camelCase on the wire because the brief fixes them.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.pricing.schemas import MemberIn, check_pin

DISCLAIMER = "Guidance only. No plan can promise that a claim will be paid."

Priority = Literal["waiting", "no_copay", "maternity", "budget", "hospitals"]


# --- what the model is allowed to return ---------------------------------------------

class NeedIn(BaseModel):
    """The ONLY thing the model produces: the need, as JSON. Never a number we use.

    Unknown keys are ignored on purpose, so a hallucinated premium cannot leak into the
    answer. Anything that does not validate twice falls back to the offline extractor.
    """

    model_config = ConfigDict(extra="ignore")

    members: list[MemberIn] = Field(default_factory=list, max_length=4)
    member_count: int | None = Field(default=None, ge=1, le=4)
    city: str | None = Field(default=None, max_length=60)
    pin_code: str | None = None
    cover_amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    budget: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    priorities: list[Priority] = Field(default_factory=list, max_length=5)
    exclusions: list[str] = Field(default_factory=list, max_length=5)
    wants_guarantee: bool = False

    @field_validator("pin_code")
    @classmethod
    def _pin(cls, value: str | None) -> str | None:
        return check_pin(value)

    @field_validator("city")
    @classmethod
    def _city(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None


# --- request -------------------------------------------------------------------------

class AdvisorContext(BaseModel):
    """What the journey already knows (set by the frontend). Anything the customer says
    in this message wins over it."""

    model_config = ConfigDict(extra="forbid")
    members: list[MemberIn] = Field(default_factory=list, max_length=4)
    coverAmount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    city: str | None = Field(default=None, max_length=60)
    pin: str | None = None

    @field_validator("pin")
    @classmethod
    def _pin(cls, value: str | None) -> str | None:
        return check_pin(value)


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=2000)
    context: AdvisorContext | None = None


# --- response ------------------------------------------------------------------------

class RecommendationOut(BaseModel):
    planId: str
    insurer: str
    planName: str
    annualPremium: Decimal          # from pricing.engine, never from the model
    reason: str
    withinBudget: bool
    aboveBudgetBy: Decimal | None = None
    label: str | None = None        # "Above budget" when withinBudget is false
    flags: list[str] = Field(default_factory=list)


class ExcludedPlanOut(BaseModel):
    planId: str
    insurer: str
    planName: str
    annualPremium: Decimal | None = None
    reason: str


class AdvisorAnswer(BaseModel):
    interpretedRequirement: str
    members: list[MemberIn] = Field(default_factory=list)
    coverAmount: Decimal | None = None
    budget: Decimal | None = None
    recommendations: list[RecommendationOut] = Field(default_factory=list)
    excludedPlans: list[ExcludedPlanOut] = Field(default_factory=list)
    clarifyingQuestion: str | None = None
    disclaimer: str = DISCLAIMER
    # Extras (not in the fixed list, additive): the plain-language note and how the need
    # was read, so the UI and the tests can tell the offline extractor from the model.
    answer: str | None = None
    source: str = "stub"
