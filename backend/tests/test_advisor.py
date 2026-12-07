"""AI-A, the plan advisor: scenario 13 and the rules around it (SS-D, step 10).

The advisor routers are not yet listed in core/routing.py (another step owns that file),
so this module mounts them the same way routing.py will and drives them through the app.

Nothing here touches the network: AI is off, so service.read_need uses the offline
regex extractor, and the one test that exercises the model seam monkeypatches
`service._model_extract` with a stub that returns a deliberately wrong premium.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi import APIRouter, Depends
from sqlalchemy import text

from app.advisor import routes as advisor_routes
from app.advisor import service as advisor_service
from app.advisor.schemas import DISCLAIMER
from app.auth.deps import require_roles

D = Decimal

KULKARNI = [{"relationship": "self", "age": 35}, {"relationship": "spouse", "age": 33},
            {"relationship": "son", "age": 6}]
CONTEXT = {"members": KULKARNI, "coverAmount": 1000000, "city": "Pune", "pin": "411013"}

SCENARIO_13 = ("I'm 35 and live in Pune. My wife is 33 and our son is 6. We want INR 10 lakh "
               "health cover for all three of us. Maternity isn't needed. A short waiting "
               "period matters most, and we'd like to stay under INR 25,000 a year.")


@pytest.fixture(scope="module")
def advisor_client(db_env):
    """The app plus the advisor routers, mounted as core/routing.py will mount them."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()
    app.include_router(advisor_routes.public)
    guarded = APIRouter(prefix="/api/customer", dependencies=[Depends(require_roles("customer"))])
    guarded.include_router(advisor_routes.customer)
    app.include_router(guarded)
    return TestClient(app)


def token_for(client, email="neha.kulkarni@example.com"):
    r = client.post("/api/auth/login", json={"identifier": email, "password": "Demo@1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def ask(client, message, context=None, headers=None, path="/api/advisor/ask"):
    body = {"message": message}
    if context is not None:
        body["context"] = context
    r = client.post(path, json=body, headers=headers or {})
    assert r.status_code == 200, r.text
    return r.json()


def by_id(answer):
    return {r["planId"]: r for r in answer["recommendations"]}


# --- the offline extractor -----------------------------------------------------------

def test_offline_extractor_reads_scenario_13():
    need = advisor_service.extract_offline(SCENARIO_13)
    assert [(m.relationship, m.age) for m in need.members] == [("self", 35), ("spouse", 33), ("son", 6)]
    assert need.city == "Pune"
    assert need.cover_amount == D("1000000.00")
    assert need.budget == D("25000.00")
    assert need.priorities[0] == "waiting"
    assert "maternity" in need.exclusions and "maternity" not in need.priorities
    assert need.wants_guarantee is False


# --- ACCEPTANCE SCENARIO 13 ----------------------------------------------------------

def test_scenario13_family_shield_first_care_plus_second(advisor_client, seeded_once):
    answer = ask(advisor_client, SCENARIO_13)

    ranked = [(r["planId"], D(r["annualPremium"]), r["withinBudget"]) for r in answer["recommendations"]]
    assert ranked[0] == ("BG-FS", D("21417"), True)
    assert ranked[1] == ("OR-CP", D("19239"), True)

    premier = by_id(answer)["HL-PH"]
    assert D(premier["annualPremium"]) == D("27951")
    assert premier["withinBudget"] is False
    assert premier["label"] == "Above budget"
    assert D(premier["aboveBudgetBy"]) == D("2951")

    excluded = {e["planId"]: e for e in answer["excludedPlans"]}
    assert "OR-CB" in excluded
    reason = excluded["OR-CB"]["reason"]
    assert "10%" in reason and "co-payment" in reason
    assert "3 years" in reason and "36 months" in reason
    assert "OR-CB" not in by_id(answer)

    assert answer["disclaimer"] == DISCLAIMER
    assert answer["clarifyingQuestion"] is None
    assert [(m["relationship"], m["age"]) for m in answer["members"]] == [
        ("self", 35), ("spouse", 33), ("son", 6)]
    assert D(answer["coverAmount"]) == D("1000000") and D(answer["budget"]) == D("25000")
    assert "Pune" in answer["interpretedRequirement"]
    # the reason for each plan is built from that plan's own catalogue row
    assert "24-year" not in by_id(answer)["BG-FS"]["reason"]
    assert "2-year (24-month)" in " ".join(by_id(answer)["BG-FS"]["flags"])


def test_scenario13_works_signed_in_too(advisor_client, seeded_once):
    answer = ask(advisor_client, SCENARIO_13, headers=token_for(advisor_client),
                 path="/api/customer/advisor/ask")
    assert [r["planId"] for r in answer["recommendations"]][:2] == ["BG-FS", "OR-CP"]


def test_advisor_endpoint_is_customer_only_under_api_customer(advisor_client, seeded_once):
    r = advisor_client.post("/api/customer/advisor/ask", json={"message": SCENARIO_13})
    assert r.status_code == 401


# --- rule 6: no promise --------------------------------------------------------------

def test_guarantee_question_gets_a_no_promise_answer(advisor_client, seeded_once):
    answer = ask(advisor_client, "Will Family Shield definitely pay all our claims?", CONTEXT)
    assert answer["recommendations"] == []
    assert answer["disclaimer"] == DISCLAIMER
    text_ = answer["answer"].lower()
    assert "cannot promise" in text_ or "no plan" in text_
    assert "policy wording" in text_
    assert "guarantee" not in answer["answer"].lower().replace("guarantee that", "")


# --- maternity under 20,000: nothing fits --------------------------------------------

def test_maternity_under_20k_says_nothing_fits(advisor_client, seeded_once):
    answer = ask(advisor_client,
                 "Find a plan with maternity cover under INR 20,000 a year for a family of three",
                 CONTEXT)
    assert D(answer["budget"]) == D("20000")
    assert [r for r in answer["recommendations"] if r["withinBudget"]] == []
    premier = by_id(answer)["HL-PH"]
    assert D(premier["annualPremium"]) == D("27951")
    assert premier["label"] == "Above budget"
    assert D(premier["aboveBudgetBy"]) == D("7951")
    assert "nothing fits" in answer["answer"].lower()

    excluded = {e["planId"]: e["reason"] for e in answer["excludedPlans"]}
    assert set(excluded) == {"OR-CB", "OR-CP", "BG-FS"}
    assert all("no maternity cover" in r for r in excluded.values())
    assert answer["disclaimer"] == DISCLAIMER


# --- rule 2: clarifying question ------------------------------------------------------

def test_bare_request_asks_a_clarifying_question(advisor_client, seeded_once):
    answer = ask(advisor_client, "I need health insurance")
    assert answer["clarifyingQuestion"]
    q = answer["clarifyingQuestion"].lower()
    assert "ages" in q and "cover" in q and ("city" in q or "pin" in q)
    assert answer["recommendations"] == []
    assert answer["excludedPlans"] == []
    assert answer["disclaimer"] == DISCLAIMER


def test_missing_cover_alone_still_asks(advisor_client, seeded_once):
    answer = ask(advisor_client, "I'm 35 and my wife is 33, we live in Pune")
    assert answer["clarifyingQuestion"] and "cover" in answer["clarifyingQuestion"].lower()
    assert answer["recommendations"] == []


# --- the model may only state the need; numbers come from the engine ------------------

def test_a_premium_invented_by_the_model_is_discarded(advisor_client, seeded_once, monkeypatch):
    """The stub model returns the right need and a wrong premium. The engine wins."""
    calls = []

    def fake_model(message: str):
        calls.append(message)
        return {
            "members": KULKARNI,
            "city": "Pune",
            "pin_code": "411013",
            "cover_amount": "1000000",
            "budget": "25000",
            "priorities": ["waiting"],
            "exclusions": ["maternity"],
            # everything below is the model making things up:
            "annualPremium": 99999,
            "recommendations": [{"planId": "BG-FS", "annualPremium": 12345}],
            "total": "1.00",
        }

    monkeypatch.setattr(advisor_service, "_model_extract", fake_model)
    answer = ask(advisor_client, SCENARIO_13)

    assert calls, "the seam was not used"
    assert answer["source"] == "model"
    assert D(by_id(answer)["BG-FS"]["annualPremium"]) == D("21417")   # engine, not 12345
    body = str(answer)
    assert "99999" not in body and "12345" not in body


def test_an_invalid_model_reply_is_retried_then_falls_back(advisor_client, seeded_once, monkeypatch):
    calls = []

    def bad_model(message: str):
        calls.append(message)
        return {"members": [{"relationship": "dog", "age": 900}], "cover_amount": "-5"}

    monkeypatch.setattr(advisor_service, "_model_extract", bad_model)
    answer = ask(advisor_client, SCENARIO_13)
    assert len(calls) == 2                      # one try, one retry
    assert answer["source"] == "stub"           # then the offline extractor
    assert [r["planId"] for r in answer["recommendations"]][:2] == ["BG-FS", "OR-CP"]


def test_ai_is_off_by_default_so_no_model_is_called(settings_override):
    settings_override(AI_ENABLED="false", OPENAI_API_KEY="")
    assert advisor_service._model_extract("anything") is None


# --- the trail ------------------------------------------------------------------------

def test_an_ai_interaction_row_is_written(advisor_client, seeded_once):
    from app.core.db import get_engine

    with get_engine().begin() as conn:
        before = conn.execute(text("SELECT count(*) FROM ai_interaction WHERE module = 'AI-A'")).scalar()
    ask(advisor_client, SCENARIO_13)
    with get_engine().begin() as conn:
        row = conn.execute(text(
            """SELECT module, purpose, question_masked, outcome, fallback_used, retry_count,
                      response_json
               FROM ai_interaction WHERE module = 'AI-A' ORDER BY created_at DESC LIMIT 1"""
        )).mappings().first()
        after = conn.execute(text("SELECT count(*) FROM ai_interaction WHERE module = 'AI-A'")).scalar()
    assert after == before + 1
    assert (row["module"], row["purpose"], row["outcome"]) == ("AI-A", "extract_needs", "disabled")
    assert row["fallback_used"] is True and row["retry_count"] == 0
    assert "35" not in row["question_masked"] and "#" in row["question_masked"]
    assert row["response_json"]["priorities"][0] == "waiting"


def test_an_audit_row_is_written(advisor_client, seeded_once):
    from app.core.db import get_engine

    ask(advisor_client, SCENARIO_13)
    with get_engine().begin() as conn:
        row = conn.execute(text(
            "SELECT action, entity, details FROM audit_log WHERE action = 'advisor.ask' "
            "ORDER BY id DESC LIMIT 1"
        )).mappings().first()
    assert row is not None and row["entity"] == "advisor"
    assert row["details"]["priorities"][0] == "waiting"


# --- rule 5: the budget is never silently exceeded -------------------------------------

def test_without_a_budget_everything_is_within_budget(advisor_client, seeded_once):
    answer = ask(advisor_client,
                 "I'm 35 and live in Pune. My wife is 33 and our son is 6. "
                 "We want INR 10 lakh cover and a short waiting period.")
    assert all(r["withinBudget"] for r in answer["recommendations"])
    assert [r["planId"] for r in answer["recommendations"]] == ["HL-PH", "BG-FS", "OR-CP"]
    assert answer["budget"] is None
