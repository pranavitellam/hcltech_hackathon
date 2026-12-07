"""AI-A, the plan advisor.

The division of labour, which is the whole point of this module:

    the model ONLY turns free text into a need, as JSON (NeedIn).
    code does everything else: filtering, ranking, and every single rupee.

Premiums come from catalog.service.list_plans, which calls pricing.engine.quote once per
plan, so the advisor, the plan list, the comparison and the saved quote can never
disagree. If a model reply contains a number, NeedIn drops it (extra="ignore") and the
engine's number is used.

Offline by default. There is no OpenAI key in the demo and AI_ENABLED may be false, so
`_model_extract` falls back to `extract_offline`, a deterministic regex/keyword reader.
It handles the demo sentences exactly, which keeps the whole flow working with no
network and makes the tests reproducible.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Connection, text

from app.advisor.schemas import (
    DISCLAIMER, AdvisorAnswer, AdvisorContext, AskRequest, ExcludedPlanOut, NeedIn,
    RecommendationOut,
)
from app.audit.service import record
from app.catalog.service import PlanFilters, PlanOut, apply_filters, list_plans, sort_plans
from app.core.config import get_settings
from app.core.errors import AppError
from app.pricing.engine import Member, inr, lakh_label
from app.pricing.schemas import MemberIn

MODULE = "AI-A"
PURPOSE = "extract_needs"
NO_PROMISE = (
    "No plan, and no one here, can promise that a claim will be paid. A claim is paid "
    "when the treatment, the waiting periods and the exclusions in the policy wording are "
    "met. Please read the policy wording for the plan before you buy."
)


# =====================================================================================
# 1. The need
# =====================================================================================

@dataclass
class Need:
    members: tuple[Member, ...] = ()
    member_count: int | None = None
    city: str | None = None
    pin: str | None = None
    cover: Decimal | None = None
    budget: Decimal | None = None
    priorities: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = field(default_factory=tuple)
    wants_guarantee: bool = False

    @property
    def primary(self) -> str:
        return self.priorities[0] if self.priorities else "budget"

    @property
    def maternity_required(self) -> bool:
        return "maternity" in self.priorities

    @property
    def no_copay_required(self) -> bool:
        return "no_copay" in self.priorities


# --- the offline (no-network) extractor ----------------------------------------------

_REL_WORDS = (
    (r"\b(?:i'?m|i am|im|myself|me,|for me\b|self)\b", "self"),
    (r"\b(?:my |our )?(?:wife|husband|spouse|partner)\b", "spouse"),
    (r"\b(?:my |our )?(?:son|boy)\b", "son"),
    (r"\b(?:my |our )?(?:daughter|girl)\b", "daughter"),
)
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "a couple": 2}
_UNITS = {"lakh": 100000, "lakhs": 100000, "lac": 100000, "lacs": 100000, "l": 100000,
          "crore": 10000000, "cr": 10000000, "k": 1000}
_NEG = r"(?:no|not|isn'?t|aren'?t|don'?t|without|skip|exclude|never)"


def _amount(number: str, unit: str | None) -> Decimal:
    value = Decimal(number.replace(",", ""))
    if unit:
        value *= Decimal(_UNITS[unit.lower()])
    return value.quantize(Decimal("0.01"))


def _ages(low: str) -> tuple[list[MemberIn], int | None]:
    """Relationship words, each paired with the first age that follows it."""
    found: list[tuple[int, str, int]] = []
    for pattern, rel in _REL_WORDS:
        for m in re.finditer(pattern, low):
            window = low[m.end():m.end() + 45]
            age = re.search(r"\b(?:is|aged?|age|,|-)?\s*(\d{1,3})\b", window)
            if age and int(age.group(1)) <= 120:
                found.append((m.start(), rel, int(age.group(1))))
    members: list[MemberIn] = []
    seen: set[str] = set()
    for _, rel, age in sorted(found):
        if rel in ("self", "spouse") and rel in seen:
            continue
        if len([m for m in members if m.relationship in ("son", "daughter")]) >= 2 \
                and rel in ("son", "daughter"):
            continue
        if len(members) >= 4:
            break
        seen.add(rel)
        members.append(MemberIn(relationship=rel, age=age))
    count = None
    m = re.search(r"family of (one|two|three|four|\d)", low)
    if m:
        raw = m.group(1)
        count = _WORD_NUM.get(raw) or (int(raw) if raw.isdigit() else None)
    return members, count


def extract_offline(message: str) -> NeedIn:
    """Deterministic reader used whenever AI is off or the model is unavailable.

    Documented behaviour: keywords and regular expressions only, no network, same answer
    every time. It is the demo path, not a stopgap.
    """
    low = " " + message.lower().strip() + " "

    # budget first, so its digits are not mistaken for the cover amount
    budget: Decimal | None = None
    budget_span: tuple[int, int] | None = None
    b = re.search(
        r"(?:under|below|within|less than|up to|upto|at most|max(?:imum)?(?: of)?|budget(?: of)?|"
        r"stay under|not more than|cheaper than)\s*(?:inr|rs\.?|₹)?\s*([\d][\d,]*(?:\.\d+)?)\s*"
        r"(lakh|lakhs|lac|lacs|crore|cr|k)?", low)
    if b:
        budget = _amount(b.group(1), b.group(2))
        budget_span = b.span()

    cover: Decimal | None = None
    for m in re.finditer(
            r"(?:inr|rs\.?|₹)?\s*([\d][\d,]*(?:\.\d+)?)\s*(lakh|lakhs|lac|lacs|crore|cr)\b", low):
        if budget_span and m.start() >= budget_span[0] and m.start() < budget_span[1]:
            continue
        cover = _amount(m.group(1), m.group(2))
        break
    if cover is None:
        m = re.search(r"(?:cover|sum insured|insured for)\s*(?:of)?\s*(?:inr|rs\.?|₹)?\s*"
                      r"([\d][\d,]{4,})", low)
        if m:
            cover = _amount(m.group(1), None)

    pin = None
    p = re.search(r"\b([1-9]\d{5})\b", low)
    if p:
        pin = p.group(1)

    city = None
    c = re.search(r"\b(?:in|at|from|live in|based in)\s+([a-z][a-z ]{2,20}?)\b(?=[.,]|\s+(?:and|we|my|our|with)\b|$)",
                  low)
    if c:
        city = c.group(1).strip().title()

    priorities: list[str] = []
    exclusions: list[str] = []
    if re.search(rf"{_NEG}[^.]{{0,30}}\bmaternity\b|\bmaternity\b[^.]{{0,25}}{_NEG}", low):
        exclusions.append("maternity")
    elif "maternity" in low or "pregnan" in low or "having a baby" in low:
        priorities.append("maternity")
    if re.search(r"short(?:er)? waiting|waiting period matters|quick(?:er)? waiting|"
                 r"low waiting|shortest waiting|waiting period.{0,20}most", low):
        priorities.append("waiting")
    if re.search(rf"{_NEG}\s*co-?pay(?:ment)?|zero co-?pay|without co-?pay", low):
        priorities.append("no_copay")
        exclusions.append("co-payment")
    if re.search(r"cashless|network of hospitals|most hospitals|widest network", low):
        priorities.append("hospitals")
    if budget is not None and "budget" not in priorities:
        priorities.append("budget")

    members, count = _ages(low)
    return NeedIn(
        members=members, member_count=count or (len(members) or None),
        city=city, pin_code=pin, cover_amount=cover, budget=budget,
        priorities=priorities, exclusions=exclusions,
        wants_guarantee=bool(re.search(
            r"guarantee|guaranteed|definitely pay|promise|surely pay|will you pay all|"
            r"definitely cover|100% ?(?:sure|certain)", low)),
    )


# =====================================================================================
# 2. THE AI SEAM  -- the only place that talks to a model
# =====================================================================================

def _model_extract(message: str) -> dict[str, Any] | None:
    """Ask the model for the need as JSON. Returns None when there is no model.

    THIS IS THE ONLY SEAM. The two lines inside the `try` block below are the whole
    adapter: change the imported name and the call to match whatever app.ai_gateway
    finally exports, and the advisor runs on the real model with nothing else touched.
    The import is lazy, so this module never depends on the gateway at import time and
    an absent (or still half-written) gateway simply means "no model": we fall back to
    extract_offline, the deterministic reader.
    """
    settings = get_settings()
    if not settings.ai_enabled or not settings.openai_api_key:
        return None
    try:
        from app.ai_gateway import extract_json  # noqa: PLC0415  (lazy: optional module)

        return extract_json(module=MODULE, purpose=PURPOSE, prompt=message, schema=NeedIn)
    except ImportError:
        return None


def read_need(message: str) -> tuple[Need, str, int]:
    """(need, how it was read, retries). The model gets one retry, then we go offline."""
    retries = 0
    for attempt in (0, 1):
        raw = _model_extract(message)
        if raw is None:
            break
        retries = attempt
        try:
            return _to_need(NeedIn.model_validate(raw)), ("model" if attempt == 0 else "model_retry"), retries
        except ValidationError:
            continue
    return _to_need(extract_offline(message)), "stub", retries


def _to_need(parsed: NeedIn) -> Need:
    return Need(
        members=tuple(Member(m.relationship, m.age) for m in parsed.members),
        member_count=parsed.member_count,
        city=parsed.city, pin=parsed.pin_code,
        cover=parsed.cover_amount, budget=parsed.budget,
        priorities=tuple(dict.fromkeys(parsed.priorities)),
        exclusions=tuple(parsed.exclusions),
        wants_guarantee=parsed.wants_guarantee,
    )


def _merge(need: Need, ctx: AdvisorContext | None) -> Need:
    """The journey's context fills only what the customer did not say in this message."""
    if ctx is None:
        return need
    if not need.members and ctx.members:
        need.members = tuple(Member(m.relationship, m.age) for m in ctx.members)
    if need.cover is None and ctx.coverAmount is not None:
        need.cover = ctx.coverAmount.quantize(Decimal("0.01"))
    if need.city is None and ctx.city:
        need.city = ctx.city
    if need.pin is None and ctx.pin:
        need.pin = ctx.pin
    return need


# =====================================================================================
# 3. Ranking and wording -- all in code
# =====================================================================================

def _pct(value: Decimal) -> str:
    """10.00 -> '10', 0.00 -> '0'. Decimal.normalize() would give '1E+1'."""
    s = f"{value:f}"
    return (s.rstrip("0").rstrip(".") or "0") if "." in s else s


def _years(months: int) -> str:
    """Adjectival: '3-year (36-month)'."""
    if months % 12 == 0 and months:
        return f"{months // 12}-year ({months}-month)"
    return f"{months}-month"


def _duration(months: int) -> str:
    """Noun phrase: '3 years (36 months)'."""
    if months % 12 == 0 and months:
        y = months // 12
        return f"{y} year{'s' if y != 1 else ''} ({months} months)"
    return f"{months} months"


def _flags(p: PlanOut) -> list[str]:
    out = [f"{_years(p.ped_waiting_months)} waiting period for pre-existing conditions"]
    out.append("No co-payment" if p.copay_pct == 0 else f"{_pct(p.copay_pct)}% co-payment")
    out.append(f"Room: {p.room_rent_rule.lower()}")
    out.append(f"{p.cashless_hospitals:,} cashless hospitals")
    out.append("Maternity covered" if p.maternity_covered else "No maternity cover")
    if p.restoration and p.restoration.lower() != "none":
        out.append(f"Restoration: {p.restoration.lower()}")
    return out


def _reason(p: PlanOut, need: Need) -> str:
    """One line, built from this plan's own catalogue row. No model text, ever."""
    lead = {
        "waiting": f"the shortest wait you can afford: {_years(p.ped_waiting_months)} "
                   "for pre-existing conditions",
        "no_copay": ("no co-payment, so you pay nothing out of pocket on a covered claim"
                     if p.copay_pct == 0 else f"a {_pct(p.copay_pct)}% co-payment"),
        "maternity": (f"maternity: {p.maternity_cover.lower()}" if p.maternity_covered
                      else "no maternity cover"),
        "hospitals": f"{p.cashless_hospitals:,} cashless hospitals",
        "budget": f"the lowest premium that fits, {inr(p.premium.plan_premium)} a year",
    }[need.primary]
    # The rule already reads as a room ("Any room", "Single private room"), so "any room
    # room rent" would stutter.
    extras = [f"room rent: {p.room_rent_rule.lower()}",
              f"{_pct(p.claim_settlement_ratio)}% claim settlement ratio"]
    return f"{p.name} from {p.insurer} gives you {lead}; {' and '.join(extras)}."


def _sort_key(primary: str) -> str:
    return {"waiting": "waiting", "hospitals": "hospitals"}.get(primary, "premium")


def _premium(p: PlanOut) -> Decimal | None:
    return p.premium.plan_premium if p.premium and p.premium.rated else None


def _interpreted(need: Need) -> str:
    bits = []
    if need.members:
        adults = sum(1 for m in need.members if m.is_adult)
        kids = len(need.members) - adults
        who = f"{adults} adult{'s' if adults != 1 else ''}"
        if kids:
            who += f" and {kids} child{'ren' if kids != 1 else ''}"
        bits.append(f"Cover for {who} (ages {', '.join(str(m.age) for m in need.members)})")
    if need.city:
        bits.append(f"in {need.city}")
    if need.cover:
        bits.append(f"for {lakh_label(need.cover)}")
    names = {"waiting": "a short waiting period", "no_copay": "no co-payment",
             "maternity": "maternity cover", "hospitals": "a wide cashless network",
             "budget": "the lowest premium"}
    wanted = [names[p] for p in need.priorities if p != "budget"]
    if wanted:
        bits.append("wanting " + " and ".join(wanted))
    if need.budget:
        bits.append(f"under {inr(need.budget)} a year")
    if "maternity" in need.exclusions:
        bits.append("maternity not needed")
    return ("; ".join(bits) + ".") if bits else "Health cover, details not given yet."


# =====================================================================================
# 4. The advice
# =====================================================================================

def _missing(need: Need) -> str | None:
    gaps = []
    if not need.members:
        gaps.append("who is to be covered and their ages")
    elif any(m.age is None for m in need.members):  # pragma: no cover - ages are required
        gaps.append("the ages")
    if need.cover is None:
        gaps.append("how much cover you want (for example INR 10 lakh)")
    if not need.city and not need.pin:
        gaps.append("your city or PIN code")
    if not gaps:
        return None
    if len(gaps) == 1:
        return f"To recommend a plan I need one more thing: {gaps[0]}?"
    return "To recommend a plan I need a few details: " + ", ".join(gaps[:-1]) + f", and {gaps[-1]}?"


def _log_ai(conn: Connection, user_id: uuid.UUID | None, message: str, source: str,
            retries: int, need: Need) -> None:
    """One ai_interaction row per ask, written on the request's own connection.

    The gateway writes these rows for real model calls; this keeps the trail unbroken
    while AI is off, and it is the row the tests assert on.
    """
    masked = re.sub(r"\d", "#", message)[:400]
    outcome = {"model": "ok", "model_retry": "retried_ok", "stub": "disabled"}[source]
    conn.execute(text(
        """INSERT INTO ai_interaction (user_id, module, purpose, question_masked, request_fields,
                                       response_json, outcome, fallback_used, retry_count, model)
           VALUES (:u, :m, :p, :q, CAST(:rf AS jsonb), CAST(:rj AS jsonb), :o, :fb, :rc, :mod)"""
    ), {
        "u": user_id, "m": MODULE, "p": PURPOSE, "q": masked,
        "rf": json.dumps(["message"]),
        "rj": json.dumps({
            "members": [{"relationship": m.relationship, "age": m.age} for m in need.members],
            "cover_amount": str(need.cover) if need.cover else None,
            "budget": str(need.budget) if need.budget else None,
            "priorities": list(need.priorities), "city": need.city,
        }, sort_keys=True),
        "o": outcome, "fb": source == "stub", "rc": retries,
        "mod": None if source == "stub" else get_settings().openai_chat_model,
    })


def ask(conn: Connection, req: AskRequest, *, user_id: uuid.UUID | None = None,
        role: str | None = None) -> AdvisorAnswer:
    need, source, retries = read_need(req.message)
    need = _merge(need, req.context)
    _log_ai(conn, user_id, req.message, source, retries, need)
    record(conn, action="advisor.ask", entity="advisor", actor_id=user_id, actor_role=role,
           details={"source": source, "priorities": list(need.priorities),
                    "has_budget": need.budget is not None})

    base = AdvisorAnswer(
        interpretedRequirement=_interpreted(need),
        members=[MemberIn(relationship=m.relationship, age=m.age) for m in need.members],
        coverAmount=need.cover, budget=need.budget, disclaimer=DISCLAIMER, source=source,
    )

    # Rule 6: never promise a claim will be paid.
    if need.wants_guarantee:
        base.answer = NO_PROMISE
        base.interpretedRequirement = "A guarantee that every claim will be paid."
        return base

    gap = _missing(need)
    if gap is not None:
        base.clarifyingQuestion = gap
        base.answer = "I need a little more before I can suggest anything."
        return base

    listed = list_plans(conn, members=need.members, sum_insured=need.cover, pin=need.pin)
    if need.city is None:
        need.city = listed.city
        base.interpretedRequirement = _interpreted(need)
    plans = listed.plans
    if not plans:
        raise AppError(503, "No plans are available right now.", code="no_plans")

    excluded: list[ExcludedPlanOut] = []
    candidates: list[PlanOut] = []

    # 4a. hard requirements, reusing the catalogue's own filter
    hard = PlanFilters(maternity=need.maternity_required, no_copay=need.no_copay_required)
    passes = {p.code for p in apply_filters(plans, hard)}
    for p in plans:
        premium = _premium(p)
        if premium is None:
            excluded.append(ExcludedPlanOut(
                planId=p.code, insurer=p.insurer, planName=p.name, annualPremium=None,
                reason=(p.premium.not_rated_reason if p.premium else
                        "This plan cannot be priced online for this family.")))
        elif p.code not in passes:
            why = []
            if need.maternity_required and not p.maternity_covered:
                why.append("it has no maternity cover")
            if need.no_copay_required and p.copay_pct > 0:
                why.append(f"it carries a {_pct(p.copay_pct)}% co-payment")
            excluded.append(ExcludedPlanOut(
                planId=p.code, insurer=p.insurer, planName=p.name, annualPremium=premium,
                reason=f"{p.name} was left out because " + " and ".join(why) + "."))
        else:
            candidates.append(p)

    # 4b. a co-payment is only acceptable when nothing without one fits the budget
    def fits(p: PlanOut) -> bool:
        prem = _premium(p)
        return prem is not None and (need.budget is None or prem <= need.budget)

    clean_affordable = [p for p in candidates if p.copay_pct == 0 and fits(p)]
    if clean_affordable:
        kept = []
        for p in candidates:
            if p.copay_pct > 0:
                excluded.append(ExcludedPlanOut(
                    planId=p.code, insurer=p.insurer, planName=p.name, annualPremium=_premium(p),
                    reason=(f"{p.name} was left out because it asks you to pay "
                            f"{_pct(p.copay_pct)}% of every claim (co-payment) and makes you "
                            f"wait {_duration(p.ped_waiting_months)} for pre-existing conditions, while "
                            "plans with no co-payment fit your budget.")))
            else:
                kept.append(p)
        candidates = kept

    # 4c. rank in code: the stated priority first, within the budget
    within = sort_plans([p for p in candidates if fits(p)], _sort_key(need.primary))
    above = sort_plans([p for p in candidates if not fits(p)], "premium")

    recs: list[RecommendationOut] = []
    for p in within:
        recs.append(RecommendationOut(
            planId=p.code, insurer=p.insurer, planName=p.name, annualPremium=_premium(p),
            reason=_reason(p, need), withinBudget=True, flags=_flags(p)))
    # Rule 5: never silently exceed the budget -- show the closest, clearly labelled.
    for p in above[:2]:
        prem = _premium(p)
        diff = (prem - need.budget).quantize(Decimal("0.01")) if need.budget else None
        recs.append(RecommendationOut(
            planId=p.code, insurer=p.insurer, planName=p.name, annualPremium=prem,
            reason=_reason(p, need) + (f" It is {inr(diff)} a year above your budget."
                                       if diff is not None else ""),
            withinBudget=False, aboveBudgetBy=diff, label="Above budget", flags=_flags(p)))

    base.recommendations = recs
    base.excludedPlans = excluded
    if within:
        base.answer = (f"{len(within)} plan{'s' if len(within) != 1 else ''} fit what you asked for. "
                       f"{within[0].name} is the closest match.")
    elif recs:
        base.answer = ("Nothing fits inside that budget. The closest plan is "
                       f"{recs[0].planName} at {inr(recs[0].annualPremium)} a year, "
                       f"{inr(recs[0].aboveBudgetBy)} above your budget."
                       if recs[0].aboveBudgetBy is not None else
                       f"Nothing fits; the closest is {recs[0].planName}.")
    else:
        base.answer = "Nothing in the catalogue matches that. Try relaxing one requirement."
    return base
