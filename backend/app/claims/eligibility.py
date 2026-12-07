"""The Claim Readiness Check: plain-language checks a customer can read before a
claims officer looks at the file.

This is deliberately *not* a decision engine. Every check is computed from the policy
and from the plan_wording version frozen on that policy, and the result always carries
DISCLAIMER: nothing here promises that a claim will be paid.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

DISCLAIMER = (
    "This readiness check is a guide only. It is not a decision and it does not promise "
    "that your claim will be paid: a claims officer reviews every claim against the policy "
    "wording and the documents received."
)

DOC_LABELS = {
    "id_card": "Photo ID card",
    "doctors_advice": "Doctor's advice / admission note",
    "cost_estimate": "Hospital cost estimate",
    "discharge_summary": "Discharge summary",
    "final_bill": "Final hospital bill",
}


@dataclass(frozen=True)
class Check:
    code: str
    label: str
    result: str          # "ok" | "attention" | "info"
    detail: str


def _add_months(start: date, months: int) -> date:
    month = start.month - 1 + months
    year = start.year + month // 12
    month = month % 12 + 1
    day = min(start.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
                          31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return date(year, month, day)


def readiness_checks(
    *,
    admission_date: date,
    policy_status: str,
    policy_start: date,
    policy_end: date,
    inception_date: date,
    wording_version: str,
    initial_waiting_days: int,
    ped_waiting_months: int,
    non_payable_items: list[str],
    member_has_declared_condition: bool,
    missing_documents: list[tuple[str, str]],   # (doc_type, status)
) -> list[Check]:
    checks: list[Check] = []

    active = policy_status == "active" and policy_start <= admission_date <= policy_end
    checks.append(Check(
        "policy_active", "Policy in force on the admission date",
        "ok" if active else "attention",
        f"Cover runs {policy_start:%d %b %Y} to {policy_end:%d %b %Y} and the policy is {policy_status}. "
        f"Admission {admission_date:%d %b %Y} "
        + ("falls inside the policy period." if active else "does not fall inside the policy period."),
    ))

    waiting_ends = inception_date + timedelta(days=initial_waiting_days)
    past_initial = admission_date >= waiting_ends
    checks.append(Check(
        "initial_waiting", f"{initial_waiting_days}-day initial waiting period",
        "ok" if past_initial else "attention",
        f"Continuous cover started {inception_date:%d %b %Y}, so the initial waiting period ended "
        f"{waiting_ends:%d %b %Y}. "
        + ("Admission is after that date." if past_initial
           else "Admission is inside the waiting period; only accidents are covered."),
    ))

    ped_ends = _add_months(inception_date, ped_waiting_months)
    past_ped = admission_date >= ped_ends
    if member_has_declared_condition:
        result = "ok" if past_ped else "attention"
        detail = (f"A condition was declared for this person. The {ped_waiting_months}-month waiting "
                  f"period for existing conditions under wording {wording_version} ends {ped_ends:%d %b %Y}. "
                  + ("Admission is after that date."
                     if past_ped else "Admission is inside it, so treatment for that condition may not be covered."))
    else:
        result = "ok" if past_ped else "info"
        detail = (f"Nothing was declared for this person at purchase. The {ped_waiting_months}-month "
                  f"waiting period for existing conditions under wording {wording_version} ends "
                  f"{ped_ends:%d %b %Y}.")
    checks.append(Check("existing_condition_waiting",
                        f"{ped_waiting_months}-month waiting period for existing conditions", result, detail))

    if missing_documents:
        detail = "Still to send: " + ", ".join(
            DOC_LABELS.get(d, d) + (" (after discharge)" if s == "due_after_discharge" else "")
            for d, s in missing_documents) + "."
        result = "info" if all(s == "due_after_discharge" for _, s in missing_documents) else "attention"
    else:
        detail = "Every document we need has been received."
        result = "ok"
    checks.append(Check("documents", "Documents", result, detail))

    items = ", ".join(non_payable_items) if non_payable_items else "none listed"
    checks.append(Check(
        "non_payable", "Items the wording does not pay for", "info",
        f"Under wording {wording_version} these are non-payable and are deducted from any amount "
        f"settled: {items}.",
    ))
    return checks
