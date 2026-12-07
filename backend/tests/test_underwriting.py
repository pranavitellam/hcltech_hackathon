"""Underwriting rules and the proposal flow (scenarios 8 and 9, SS-D1 to SS-D5).

The rule tests are pure (no database); the flow tests go through the API.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import psycopg
import pytest

from app.underwriting.engine import DeclaredCondition, MemberFacts, assess

D = Decimal
INCEPTION = date(2026, 11, 26)          # DEMO_TODAY 2026-11-25 + 1
TEN_LAKH = D("1000000.00")
MAX_RATED = D("2000000.00")


def born(age: int, on: date = INCEPTION) -> date:
    return date(on.year - age, on.month, on.day)


def adult(name="Neha", age=35, relationship="self", conditions=(), quoted_age=None):
    return MemberFacts(name, relationship, born(age), tuple(conditions), quoted_age)


def child(name="Aarav", age=6, relationship="son", conditions=()):
    return MemberFacts(name, relationship, born(age), tuple(conditions))


def run(*members, sum_insured=TEN_LAKH):
    return assess(tuple(members), sum_insured=sum_insured, max_rated_sum_insured=MAX_RATED,
                  inception=INCEPTION)


# --- Scenario 8: hypertension is accepted ---------------------------------------------

def test_scenario8_hypertension_is_accepted_with_no_loading():
    d = run(adult("Neha", 35),
            adult("Aditya", 33, "spouse", [DeclaredCondition("hypertension", 2023)]),
            child("Aarav", 6))
    assert d.result == "accepted" and d.can_pay
    aditya = next(m for m in d.members if m.name == "Aditya")
    assert aditya.result == "accepted"
    reason = next(f.reason for f in d.findings if f.rule == "UW-5" and f.member == "Aditya")
    assert "standard waiting period and no extra premium" in reason


def test_accepted_proposal_shows_what_was_checked():
    d = run(adult("Neha", 35), adult("Aditya", 33, "spouse"), child("Aarav", 6))
    rules = {f.rule for f in d.findings}
    assert rules == {"UW-1", "UW-2", "UW-4", "UW-5"}
    assert all(f.result == "accepted" for f in d.findings)
    cover = next(f.reason for f in d.findings if f.rule == "UW-4")
    assert "below the INR 20,00,000 limit" in cover


# --- Scenario 9: referral, then decline -----------------------------------------------

def test_scenario9_heart_disease_is_referred():
    d = run(adult("Neha", 35),
            adult("Aditya", 33, "spouse", [DeclaredCondition("heart_disease", 2024)]),
            child("Aarav", 6))
    assert d.result == "referred" and not d.can_pay
    f = next(f for f in d.findings if f.rule == "UW-3" and f.result == "referred")
    assert "heart disease since 2024" in f.reason and "underwriter" in f.reason


def test_scenario9_seventy_year_old_is_declined_for_entry_age():
    d = run(adult("Neha", 35), adult("Ramesh", 70, "spouse"))
    assert d.result == "declined" and not d.can_pay
    ramesh = next(m for m in d.members if m.name == "Ramesh")
    assert ramesh.result == "declined"
    assert "Adult entry age is 18 to 65" in ramesh.reason


def test_declined_outranks_referred():
    d = run(adult("Neha", 35, conditions=[DeclaredCondition("cancer", 2025)]),
            adult("Ramesh", 70, "spouse"))
    assert d.result == "declined"
    assert {f.result for f in d.findings} >= {"declined", "referred"}


# --- Entry-age boundaries --------------------------------------------------------------

@pytest.mark.parametrize("age,expected", [(17, "declined"), (18, "accepted"), (65, "accepted"),
                                          (66, "declined"), (70, "declined")])
def test_adult_entry_age(age, expected):
    assert run(adult("A", age)).result == expected


@pytest.mark.parametrize("age,expected", [(25, "accepted"), (26, "declined")])
def test_child_upper_entry_age(age, expected):
    assert run(adult("A", 40), child("C", age)).result == expected


@pytest.mark.parametrize("days,expected", [(90, "declined"), (91, "accepted")])
def test_newborn_entry_age(days, expected):
    baby = MemberFacts("Baby", "son", INCEPTION - timedelta(days=days))
    d = run(adult("A", 30), baby)
    assert d.result == expected
    if expected == "declined":
        assert "from 91 days" in next(m for m in d.members if m.name == "Baby").reason


# --- Conditions and cover ---------------------------------------------------------------

@pytest.mark.parametrize("condition", ["cancer", "heart_disease", "kidney_disease", "hiv"])
def test_serious_conditions_within_five_years_refer(condition):
    assert run(adult("A", 40, conditions=[DeclaredCondition(condition, 2024)])).result == "referred"


def test_serious_condition_more_than_five_years_ago_is_accepted():
    assert run(adult("A", 40, conditions=[DeclaredCondition("cancer", 2018)])).result == "accepted"


def test_five_year_lookback_boundary():
    assert run(adult("A", 40, conditions=[DeclaredCondition("cancer", 2021)])).result == "referred"
    assert run(adult("A", 40, conditions=[DeclaredCondition("cancer", 2020)])).result == "accepted"


@pytest.mark.parametrize("condition", ["hypertension", "diabetes", "asthma", "thyroid", "other"])
def test_everyday_conditions_are_accepted(condition):
    assert run(adult("A", 40, conditions=[DeclaredCondition(condition, 2023)])).result == "accepted"


def test_cover_above_the_rated_limit_is_referred():
    d = run(adult("A", 40), sum_insured=D("2500000.00"))
    assert d.result == "referred"
    assert "medical tests" in next(f.reason for f in d.findings if f.rule == "UW-4")


def test_dob_that_contradicts_the_quote_is_referred_for_re_rating():
    d = run(adult("Neha", 48, quoted_age=35))
    assert d.result == "referred"
    assert "priced on age 35" in next(f.reason for f in d.findings if f.rule == "UW-6")


# --- The proposal flow through the API ---------------------------------------------------

KULKARNI_JSON = [{"relationship": "self", "age": 35}, {"relationship": "spouse", "age": 33},
                 {"relationship": "son", "age": 6}]


def token_for(client, email="neha.kulkarni@example.com"):
    r = client.post("/api/auth/login", json={"identifier": email, "password": "Demo@1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def saved_quote(client, headers, addons=("CRITICAL_ILLNESS", "PERSONAL_ACCIDENT")):
    r = client.post("/api/customer/quotes", headers=headers, json={
        "plan_code": "BG-FS", "sum_insured": 1000000, "members": KULKARNI_JSON,
        "addons": list(addons), "pin_code": "411013"})
    assert r.status_code == 201, r.text
    return r.json()["quote_ref"]


def member(name, relationship, age, conditions=()):
    return {"name": name, "relationship": relationship,
            "dob": f"{2026 - age}-11-26", "has_condition": bool(conditions),
            "conditions": [{"condition": c, "since_year": y} for c, y in conditions]}


FULL_FORM = {
    "nominee_name": "Aditya Kulkarni", "nominee_relationship": "spouse", "nominee_share": 100,
    "address_line1": "12 Kalyani Nagar", "city": "Pune", "state": "Maharashtra", "pin_code": "411013",
    "declaration_accepted": True, "wording_read": True,
}


def fill(client, headers, no, members, **overrides):
    body = {**FULL_FORM, "members": members, **overrides}
    r = client.patch(f"/api/customer/proposals/{no}", headers=headers, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def start(client, headers):
    ref = saved_quote(client, headers)
    r = client.post("/api/customer/proposals", headers=headers, json={"quote_ref": ref})
    assert r.status_code == 201, r.text
    return r.json()["proposal_no"]


def test_proposal_journey_accepted(client, seeded):
    h = token_for(client)
    no = start(client, h)
    draft = client.get(f"/api/customer/proposals/{no}", headers=h).json()
    assert draft["status"] == "draft" and draft["inception_date"] == "2026-11-26"
    assert set(draft["missing"]) == {"members", "nominee", "address", "declaration", "wording"}
    assert draft["can_pay"] is False

    fill(client, h, no, [member("Neha Kulkarni", "self", 35),
                         member("Aditya Kulkarni", "spouse", 33, [("hypertension", 2023)]),
                         member("Aarav Kulkarni", "son", 6)])
    r = client.post(f"/api/customer/proposals/{no}/submit", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "accepted" and body["can_pay"] is True
    assert body["uw_headline"].startswith("Accepted")
    assert {m["name"]: m["uw_result"] for m in body["members"]}["Aditya Kulkarni"] == "accepted"
    assert body["members"][0]["age_at_start"] == 35
    assert any(f["rule"] == "UW-5" for f in body["uw_findings"])

    with psycopg.connect(seeded["owner"]) as c:
        status, checked = c.execute("SELECT status, uw_checked_at IS NOT NULL FROM proposal "
                                    "WHERE proposal_no = %s", (no,)).fetchone()
        actions = [r[0] for r in c.execute("SELECT action FROM audit_log WHERE entity = 'proposal' "
                                           "ORDER BY id").fetchall()]
        ok = c.execute("SELECT bool_and(ok) FROM audit_log_verify()").fetchone()[0]
    assert (status, checked) == ("accepted", True)
    assert actions == ["proposal.started", "proposal.underwritten"] and ok


def test_submitting_twice_is_refused(client, seeded):
    h = token_for(client)
    no = start(client, h)
    fill(client, h, no, [member("Neha Kulkarni", "self", 35), member("Aditya Kulkarni", "spouse", 33),
                         member("Aarav Kulkarni", "son", 6)])
    assert client.post(f"/api/customer/proposals/{no}/submit", headers=h).status_code == 200
    again = client.post(f"/api/customer/proposals/{no}/submit", headers=h)
    assert again.status_code == 409 and again.json()["code"] == "not_a_draft"
    patch = client.patch(f"/api/customer/proposals/{no}", headers=h, json={"city": "Mumbai"})
    assert patch.status_code == 409


def test_incomplete_proposal_cannot_be_submitted(client, seeded):
    h = token_for(client)
    no = start(client, h)
    r = client.post(f"/api/customer/proposals/{no}/submit", headers=h)
    assert r.status_code == 422 and r.json()["code"] == "incomplete"
    assert "health declaration" in r.json()["detail"]

    fill(client, h, no, [member("Neha Kulkarni", "self", 35), member("Aditya Kulkarni", "spouse", 33),
                         member("Aarav Kulkarni", "son", 6)], wording_read=False)
    r = client.post(f"/api/customer/proposals/{no}/submit", headers=h)
    assert r.status_code == 422 and "read the policy wording" in r.json()["detail"]


def test_members_must_match_the_quote(client, seeded):
    h = token_for(client)
    no = start(client, h)
    r = client.patch(f"/api/customer/proposals/{no}", headers=h, json={
        "members": [member("Neha Kulkarni", "self", 35), member("Aditya Kulkarni", "spouse", 33)]})
    assert r.status_code == 422 and r.json()["code"] == "members_mismatch"


def test_scenario9_through_the_api(client, seeded):
    h = token_for(client)
    no = start(client, h)
    fill(client, h, no, [member("Neha Kulkarni", "self", 35),
                         member("Aditya Kulkarni", "spouse", 33, [("heart_disease", 2024)]),
                         member("Aarav Kulkarni", "son", 6)])
    referred = client.post(f"/api/customer/proposals/{no}/submit", headers=h).json()
    assert referred["status"] == "referred" and referred["can_pay"] is False
    assert "cannot pay yet" in referred["uw_headline"]

    # The same family, but the spouse's date of birth makes them 70.
    client.post(f"/api/customer/proposals/{no}/withdraw", headers=h)
    no2 = start(client, h)
    fill(client, h, no2, [member("Neha Kulkarni", "self", 35),
                          member("Ramesh Kulkarni", "spouse", 70),
                          member("Aarav Kulkarni", "son", 6)])
    declined = client.post(f"/api/customer/proposals/{no2}/submit", headers=h).json()
    assert declined["status"] == "declined" and declined["can_pay"] is False
    ramesh = next(m for m in declined["members"] if m["name"] == "Ramesh Kulkarni")
    assert ramesh["uw_result"] == "declined" and "entry age is 18 to 65" in ramesh["uw_reason"]


def test_underwriter_reviews_a_referred_proposal(client, seeded):
    h = token_for(client)
    no = start(client, h)
    fill(client, h, no, [member("Neha Kulkarni", "self", 35),
                         member("Aditya Kulkarni", "spouse", 33, [("kidney_disease", 2025)]),
                         member("Aarav Kulkarni", "son", 6)])
    assert client.post(f"/api/customer/proposals/{no}/submit", headers=h).json()["status"] == "referred"

    uw = token_for(client, "meena.iyer@secureshield.example")
    queue = client.get("/api/staff/underwriting/referred", headers=uw).json()
    assert [p["proposal_no"] for p in queue] == [no]
    assert queue[0]["customer_name"] == "Neha Kulkarni"
    assert all(r["result"] != "accepted" for r in queue[0]["reasons"])

    r = client.post(f"/api/staff/underwriting/referred/{no}/decision", headers=uw,
                    json={"decision": "accept", "note": "Reviewed; routine kidney stone, accepted."})
    assert r.status_code == 200 and r.json()["status"] == "accepted"
    mine = client.get(f"/api/customer/proposals/{no}", headers=h).json()
    assert mine["can_pay"] is True and mine["review_note"].startswith("Reviewed;")
    assert client.get("/api/staff/underwriting/referred", headers=uw).json() == []


def test_only_underwriters_see_the_queue(client, seeded):
    assert client.get("/api/staff/underwriting/referred").status_code == 401
    for email in ("neha.kulkarni@example.com", "sunil.pawar@secureshield.example",
                  "admin@secureshield.example"):
        h = token_for(client, email)
        assert client.get("/api/staff/underwriting/referred", headers=h).status_code == 403


def test_proposals_are_private_to_their_customer(client, seeded):
    h = token_for(client)
    no = start(client, h)
    priya = token_for(client, "priya.nair@example.com")
    assert client.get(f"/api/customer/proposals/{no}", headers=priya).status_code == 404
    assert client.patch(f"/api/customer/proposals/{no}", headers=priya,
                        json={"city": "Mumbai"}).status_code == 404
    assert client.post(f"/api/customer/proposals/{no}/submit", headers=priya).status_code == 404
    assert client.get("/api/customer/proposals", headers=priya).json() == []


def test_one_live_proposal_per_quote_and_resume_later(client, seeded):
    h = token_for(client)
    ref = saved_quote(client, h)
    first = client.post("/api/customer/proposals", headers=h, json={"quote_ref": ref}).json()
    again = client.post("/api/customer/proposals", headers=h, json={"quote_ref": ref})
    assert again.json()["proposal_no"] == first["proposal_no"]      # resumes the same draft

    client.patch(f"/api/customer/proposals/{first['proposal_no']}", headers=h,
                 json={"nominee_name": "Aditya Kulkarni", "nominee_relationship": "spouse",
                       "nominee_share": 100})
    resumed = client.get(f"/api/customer/proposals/{first['proposal_no']}", headers=h).json()
    assert resumed["nominee_name"] == "Aditya Kulkarni"
    assert "nominee" not in resumed["missing"] and "address" in resumed["missing"]


@pytest.mark.parametrize("patch,field,message", [
    ({"members": [member("N", "self", 35), member("A", "spouse", 33), member("K", "son", 6)]},
     "members.0.name", "full name"),
    ({"members": [member("Neha 9", "self", 35), member("A B", "spouse", 33), member("C D", "son", 6)]},
     "members.0.name", "letters, spaces"),
    ({"nominee_relationship": "pet"}, "nominee_relationship", "from the list"),
    ({"pin_code": "01234"}, "pin_code", "6-digit PIN"),
    ({"nominee_share": 0}, "nominee_share", ""),
])
def test_form_validation(client, seeded, patch, field, message):
    h = token_for(client)
    no = start(client, h)
    r = client.patch(f"/api/customer/proposals/{no}", headers=h, json=patch)
    assert r.status_code == 422, r.text
    error = r.json()["errors"][0]
    assert error["field"] == field and message in error["message"]


def test_condition_must_match_the_declaration_flag(client, seeded):
    h = token_for(client)
    no = start(client, h)
    bad = member("Neha Kulkarni", "self", 35)
    bad["has_condition"] = True
    r = client.patch(f"/api/customer/proposals/{no}", headers=h, json={"members": [bad]})
    assert r.status_code == 422
    assert "at least one condition" in r.text
