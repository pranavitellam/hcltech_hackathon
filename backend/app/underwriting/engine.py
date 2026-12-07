"""Underwriting rules, in code (SS-D2). Pure functions: given the declared members, the
cover and the inception date, decide Accepted, Referred or Declined and say why.

Rules (Use Case 2, section 3.12):
  UW-1  Adult entry age 18 to 65                      -> outside: Declined
  UW-2  Child entry age 91 days to 25 years           -> outside: Declined
  UW-3  Cancer, heart disease, kidney disease or HIV
        declared within the last 5 years              -> Referred to an underwriter
  UW-4  Cover above INR 20 lakh                       -> Referred (medical tests needed)
  UW-5  Any other declared condition (hypertension,
        diabetes, ...)                                -> Accepted, standard waiting period,
                                                         no extra premium
  UW-6  A date of birth that does not match the age
        the quote was priced on                       -> Referred (the premium must be re-rated)

Declined outranks Referred, which outranks Accepted. Every rule that ran is reported, so
the customer sees what was checked, not only what failed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from app.core.clock import age_on
from app.pricing.engine import inr

Result = Literal["accepted", "referred", "declined"]
ORDER: dict[Result, int] = {"accepted": 0, "referred": 1, "declined": 2}

ADULT_RELATIONSHIPS = ("self", "spouse")
ADULT_MIN_AGE = 18
ADULT_MAX_AGE = 65
CHILD_MIN_DAYS = 91
CHILD_MAX_AGE = 25
SERIOUS_LOOKBACK_YEARS = 5

# Conditions a customer can declare. The four serious ones refer the proposal (UW-3);
# the rest are accepted with the plan's standard waiting period (UW-5).
CONDITIONS: dict[str, str] = {
    "hypertension": "High blood pressure",
    "diabetes": "Diabetes",
    "asthma": "Asthma",
    "thyroid": "Thyroid disorder",
    "cancer": "Cancer",
    "heart_disease": "Heart disease",
    "kidney_disease": "Kidney disease",
    "hiv": "HIV",
    "other": "Other condition",
}
SERIOUS_CONDITIONS = ("cancer", "heart_disease", "kidney_disease", "hiv")


@dataclass(frozen=True)
class DeclaredCondition:
    condition: str
    since_year: int
    detail: str | None = None

    @property
    def label(self) -> str:
        return CONDITIONS.get(self.condition, self.condition)


@dataclass(frozen=True)
class MemberFacts:
    name: str
    relationship: str
    dob: date
    conditions: tuple[DeclaredCondition, ...] = ()
    quoted_age: int | None = None   # the age this member was priced on, when known

    @property
    def is_adult(self) -> bool:
        return self.relationship in ADULT_RELATIONSHIPS


@dataclass(frozen=True)
class RuleFinding:
    rule: str
    member: str | None      # None for proposal-wide rules
    result: Result
    reason: str


@dataclass(frozen=True)
class MemberOutcome:
    name: str
    relationship: str
    age: int
    result: Result
    reason: str


@dataclass(frozen=True)
class UnderwritingDecision:
    result: Result
    headline: str
    members: tuple[MemberOutcome, ...]
    findings: tuple[RuleFinding, ...] = field(default_factory=tuple)

    @property
    def can_pay(self) -> bool:
        return self.result == "accepted"


def _worst(results) -> Result:
    return max(results, key=lambda r: ORDER[r], default="accepted")


def _age_check(m: MemberFacts, on: date) -> RuleFinding:
    age = age_on(m.dob, on)
    if m.is_adult:
        if age < ADULT_MIN_AGE or age > ADULT_MAX_AGE:
            return RuleFinding("UW-1", m.name, "declined",
                               f"{m.name} is {age} on the start date. Adult entry age is "
                               f"{ADULT_MIN_AGE} to {ADULT_MAX_AGE}.")
        return RuleFinding("UW-1", m.name, "accepted",
                           f"{m.name} is {age}, within the adult entry age of "
                           f"{ADULT_MIN_AGE} to {ADULT_MAX_AGE}.")
    days = (on - m.dob).days
    if days < CHILD_MIN_DAYS:
        return RuleFinding("UW-2", m.name, "declined",
                           f"{m.name} is {days} days old on the start date. A child can join "
                           f"from {CHILD_MIN_DAYS} days.")
    if age > CHILD_MAX_AGE:
        return RuleFinding("UW-2", m.name, "declined",
                           f"{m.name} is {age} on the start date. A child can be covered up to "
                           f"{CHILD_MAX_AGE}.")
    return RuleFinding("UW-2", m.name, "accepted",
                       f"{m.name} is {age}, within the child entry age of {CHILD_MIN_DAYS} days "
                       f"to {CHILD_MAX_AGE} years.")


def _condition_findings(m: MemberFacts, on: date) -> list[RuleFinding]:
    if not m.conditions:
        return [RuleFinding("UW-5", m.name, "accepted", f"{m.name} declared no existing condition.")]
    out: list[RuleFinding] = []
    cutoff = on.year - SERIOUS_LOOKBACK_YEARS
    for c in m.conditions:
        if c.condition in SERIOUS_CONDITIONS and c.since_year >= cutoff:
            out.append(RuleFinding("UW-3", m.name, "referred",
                                   f"{m.name} declared {c.label.lower()} since {c.since_year}, within the last "
                                   f"{SERIOUS_LOOKBACK_YEARS} years. An underwriter must review this."))
        elif c.condition in SERIOUS_CONDITIONS:
            out.append(RuleFinding("UW-3", m.name, "accepted",
                                   f"{m.name} declared {c.label.lower()} since {c.since_year}, more than "
                                   f"{SERIOUS_LOOKBACK_YEARS} years ago."))
        else:
            out.append(RuleFinding("UW-5", m.name, "accepted",
                                   f"{m.name} declared {c.label.lower()} since {c.since_year}: accepted with the "
                                   "plan's standard waiting period and no extra premium."))
    return out


def assess(members: tuple[MemberFacts, ...], *, sum_insured: Decimal, max_rated_sum_insured: Decimal,
           inception: date) -> UnderwritingDecision:
    findings: list[RuleFinding] = []
    outcomes: list[MemberOutcome] = []

    for m in members:
        mine = [_age_check(m, inception), *_condition_findings(m, inception)]
        age = age_on(m.dob, inception)
        if m.quoted_age is not None and m.quoted_age != age:
            mine.append(RuleFinding("UW-6", m.name, "referred",
                                    f"{m.name} is {age} on the start date, but the quote was priced on age "
                                    f"{m.quoted_age}. The premium must be worked out again."))
        findings.extend(mine)
        worst = _worst([f.result for f in mine])
        reason = next((f.reason for f in mine if f.result == worst), "")
        outcomes.append(MemberOutcome(m.name, m.relationship, age, worst, reason))

    if sum_insured > max_rated_sum_insured:
        findings.append(RuleFinding("UW-4", None, "referred",
                                    f"Cover above {inr(max_rated_sum_insured)} needs medical tests and an "
                                    "underwriter's review."))
    else:
        findings.append(RuleFinding("UW-4", None, "accepted",
                                    f"Cover of {inr(sum_insured)} is below the {inr(max_rated_sum_insured)} "
                                    "limit for medical tests."))

    result = _worst([f.result for f in findings])
    headline = {
        "accepted": "Accepted. You can go ahead and pay.",
        "referred": "Referred to an underwriter. We will come back to you; you cannot pay yet.",
        "declined": "Declined. We cannot cover this proposal as it stands.",
    }[result]
    return UnderwritingDecision(result=result, headline=headline,
                                members=tuple(outcomes), findings=tuple(findings))


def youngest_allowed_child_dob(on: date) -> date:
    return on - timedelta(days=CHILD_MIN_DAYS)
