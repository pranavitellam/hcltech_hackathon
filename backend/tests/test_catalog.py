"""Catalogue and quote API tests against the seeded database (scenarios 4-7, SS-B, SS-C)."""

from __future__ import annotations

from decimal import Decimal

import psycopg
import pytest

KULKARNI = "self:35,spouse:33,son:6"
KULKARNI_JSON = [{"relationship": "self", "age": 35}, {"relationship": "spouse", "age": 33},
                 {"relationship": "son", "age": 6}]
D = Decimal


def token_for(client, email="neha.kulkarni@example.com"):
    r = client.post("/api/auth/login", json={"identifier": email, "password": "Demo@1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def premiums(body):
    return {p["code"]: p["premium"]["plan_premium"] for p in body["plans"]}


# --- SS-B1/B2, scenario 4 ------------------------------------------------------------

def test_scenario4_plan_list_for_kulkarni_family(client, seeded_once):
    r = client.get("/api/plans", params={"members": KULKARNI, "cover": 1000000, "pin": "411013"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["city"] == "Pune"
    assert body["family_label"] == "2 adults and 1 child"
    assert {k: D(v) for k, v in premiums(body).items()} == {
        "OR-CB": D("14883"), "OR-CP": D("19239"), "BG-FS": D("21417"), "HL-PH": D("27951"),
    }
    insurers = {p["insurer"] for p in body["plans"]}
    assert insurers == {"Orion Insurance", "Bluecrest General", "Harbor Life"}
    assert [p["code"] for p in body["plans"] if p["is_popular"]] == ["BG-FS"]
    assert [D(c) for c in body["cover_options"]] == [D("500000"), D("1000000"), D("2000000")]


def test_plan_list_without_members_has_features_but_no_prices(client, seeded_once):
    body = client.get("/api/plans").json()
    assert len(body["plans"]) == 4
    assert all(p["premium"] is None for p in body["plans"])


# --- Scenario 5 ----------------------------------------------------------------------

def test_scenario5_twenty_lakh_is_the_same_on_every_screen(client, seeded_once):
    lst = client.get("/api/plans", params={"members": KULKARNI, "cover": 2000000}).json()
    cmp = client.get("/api/plans/compare", params={"ids": "BG-FS,OR-CP", "members": KULKARNI,
                                                   "cover": 2000000}).json()
    detail = client.get("/api/plans/BG-FS", params={"members": KULKARNI, "cover": 2000000}).json()
    prev = client.post("/api/quotes/preview", json={"plan_code": "BG-FS", "sum_insured": 2000000,
                                                    "members": KULKARNI_JSON}).json()
    values = {
        D(premiums(lst)["BG-FS"]),
        D(next(p for p in cmp["plans"] if p["code"] == "BG-FS")["premium"]["plan_premium"]),
        D(detail["premium"]["plan_premium"]),
        D(prev["premium"]["plan_premium"]),
    }
    assert values == {D("29948")}
    assert D(prev["premium"]["plan_premium_unrounded"]) == D("29947.5")


# --- SS-B3, scenario 6 ---------------------------------------------------------------

def test_scenario6_compare_three_plans(client, seeded_once):
    r = client.get("/api/plans/compare", params={"ids": "OR-CB,BG-FS,HL-PH", "members": KULKARNI,
                                                 "cover": 1000000})
    assert r.status_code == 200, r.text
    body = r.json()
    by = {p["code"]: p for p in body["plans"]}
    assert [p["code"] for p in body["plans"]] == ["OR-CB", "BG-FS", "HL-PH"]  # keeps the chosen order
    cb, fs, ph = by["OR-CB"], by["BG-FS"], by["HL-PH"]
    assert (cb["room_rent_rule"], D(cb["copay_pct"]), cb["ped_waiting_months"]) == ("Up to INR 5,000 a day", D(10), 36)
    assert (fs["room_rent_rule"], D(fs["copay_pct"]), fs["ped_waiting_months"]) == ("Any room", D(0), 24)
    assert (ph["ped_waiting_months"], ph["maternity_covered"], ph["cashless_hospitals"]) == (12, True, 11500)
    assert (cb["restoration"], fs["restoration"], ph["restoration"]) == ("None", "Once a year", "Unlimited")
    assert [D(p["claim_settlement_ratio"]) for p in body["plans"]] == [D(94), D(96), D(97)]
    assert body["best"]["waiting"] == ["HL-PH"]
    assert body["best"]["premium"] == ["OR-CB"]
    assert body["best"]["maternity"] == ["HL-PH"]


@pytest.mark.parametrize("ids,status", [("BG-FS", 422), ("OR-CB,OR-CP,BG-FS,HL-PH", 422), ("BG-FS,XX-NO", 404)])
def test_compare_limits(client, seeded_once, ids, status):
    assert client.get("/api/plans/compare", params={"ids": ids}).status_code == status


# --- SS-B4 ---------------------------------------------------------------------------

def test_filter_and_sort(client, seeded_once):
    base = {"members": KULKARNI, "cover": 1000000}
    no_copay = client.get("/api/plans", params={**base, "no_copay": True}).json()
    assert "OR-CB" not in premiums(no_copay)
    maternity = client.get("/api/plans", params={**base, "maternity": True}).json()
    assert list(premiums(maternity)) == ["HL-PH"]
    cheap = client.get("/api/plans", params={**base, "sort": "premium"}).json()
    assert [p["code"] for p in cheap["plans"]] == ["OR-CB", "OR-CP", "BG-FS", "HL-PH"]
    wait = client.get("/api/plans", params={**base, "sort": "waiting"}).json()
    assert [p["code"] for p in wait["plans"]][:2] == ["HL-PH", "BG-FS"]
    budget = client.get("/api/plans", params={**base, "max_premium": 25000}).json()
    assert set(premiums(budget)) == {"OR-CB", "OR-CP", "BG-FS"}
    assert budget["total_plans"] == 4


def test_unrated_plan_is_listed_with_a_reason(client, seeded_once):
    body = client.get("/api/plans", params={"members": KULKARNI, "cover": 500000, "sort": "premium"}).json()
    ph = body["plans"][-1]
    assert ph["code"] == "HL-PH" and ph["premium"]["rated"] is False
    assert "not offered" in ph["premium"]["not_rated_reason"]


@pytest.mark.parametrize("params,field", [
    ({"members": "self35"}, "members"),
    ({"members": "boss:35"}, "members"),
    ({"members": KULKARNI, "pin": "01234"}, "pin"),
    ({"members": "son:6", "cover": 1000000}, "members"),
])
def test_bad_query_is_a_clear_422(client, seeded_once, params, field):
    r = client.get("/api/plans", params=params)
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == field


# --- SS-C2/C3/C4, scenario 7 ---------------------------------------------------------

def test_scenario7_preview_breakdown(client, seeded_once):
    r = client.post("/api/quotes/preview", json={
        "plan_code": "BG-FS", "sum_insured": 1000000, "members": KULKARNI_JSON,
        "addons": ["CRITICAL_ILLNESS", "PERSONAL_ACCIDENT"], "pin_code": "411013"})
    assert r.status_code == 200, r.text
    p = r.json()["premium"]
    got = {k: D(p[k]) for k in ("base_premium", "family_factor", "age_factor", "plan_premium", "discount",
                                "addons_total", "taxes", "total", "monthly_equivalent")}
    assert got == {"base_premium": D(11800), "family_factor": D("1.65"), "age_factor": D("1.1"),
                   "plan_premium": D(21417), "discount": D(1071), "addons_total": D(2950),
                   "taxes": D(0), "total": D(23296), "monthly_equivalent": D(1941)}
    assert r.json()["plan_name"] == "Family Shield" and r.json()["city"] == "Pune"
    assert any(t["step"] == "base" and t["source"] == "rating table 2026.1" for t in p["trace"])


def test_preview_rejects_client_supplied_prices(client, seeded_once):
    r = client.post("/api/quotes/preview", json={
        "plan_code": "BG-FS", "sum_insured": 1000000, "members": KULKARNI_JSON, "total": 1})
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == "total"


def test_preview_70_year_old_is_not_rated(client, seeded_once):
    r = client.post("/api/quotes/preview", json={
        "plan_code": "BG-FS", "sum_insured": 1000000,
        "members": [{"relationship": "self", "age": 70}]})
    assert r.status_code == 200
    assert r.json()["premium"]["rated"] is False
    assert r.json()["premium"]["total"] is None


# --- SS-C5: saved quote --------------------------------------------------------------

def test_save_quote_reference_validity_and_email(client, seeded):
    h = token_for(client)
    req = {"plan_code": "BG-FS", "sum_insured": 1000000, "members": KULKARNI_JSON,
           "addons": ["CRITICAL_ILLNESS", "PERSONAL_ACCIDENT"], "pin_code": "411013"}
    r = client.post("/api/customer/quotes", json=req, headers=h)
    assert r.status_code == 201, r.text
    saved = r.json()
    assert saved["quote_ref"] == "FS-10L-2026-1125"
    assert saved["valid_till"] == "2026-12-02" and saved["expired"] is False
    assert D(saved["total"]) == D(23296) and saved["emailed"] is True
    assert [a["code"] for a in saved["addons"]] == ["CRITICAL_ILLNESS", "PERSONAL_ACCIDENT"]

    again = client.post("/api/customer/quotes", json=req, headers=h).json()
    assert again["quote_ref"] == "FS-10L-2026-1125-2"

    got = client.get("/api/customer/quotes/FS-10L-2026-1125", headers=h).json()
    assert D(got["total"]) == D(23296) and D(got["plan_premium"]) == D(21417)
    assert [q["quote_ref"] for q in client.get("/api/customer/quotes", headers=h).json()][:2] == \
        ["FS-10L-2026-1125-2", "FS-10L-2026-1125"]

    with psycopg.connect(seeded["owner"]) as c:
        audit = c.execute("SELECT count(*) FROM audit_log WHERE action = 'quote.saved'").fetchone()[0]
        mail = c.execute("SELECT subject FROM notification WHERE template = 'quote_saved' "
                         "ORDER BY created_at LIMIT 1").fetchone()[0]
        ok = c.execute("SELECT bool_and(ok) FROM audit_log_verify()").fetchone()[0]
    assert audit == 2 and mail == "Your SecureShield quote FS-10L-2026-1125" and ok


def test_saved_quote_is_private_to_its_customer(client, seeded):
    neha = token_for(client)
    ref = client.post("/api/customer/quotes", headers=neha, json={
        "plan_code": "OR-CP", "sum_insured": 1000000, "members": KULKARNI_JSON}).json()["quote_ref"]
    priya = token_for(client, "priya.nair@example.com")
    r = client.get(f"/api/customer/quotes/{ref}", headers=priya)
    assert r.status_code == 404
    assert client.get("/api/customer/quotes", headers=priya).json() == []


def test_saving_needs_a_customer_and_a_rated_quote(client, seeded):
    req = {"plan_code": "BG-FS", "sum_insured": 1000000, "members": KULKARNI_JSON}
    assert client.post("/api/customer/quotes", json=req).status_code == 401
    staff = token_for(client, "sunil.pawar@secureshield.example")
    assert client.post("/api/customer/quotes", json=req, headers=staff).status_code == 403
    neha = token_for(client)
    r = client.post("/api/customer/quotes", headers=neha, json={
        "plan_code": "HL-PH", "sum_insured": 500000, "members": KULKARNI_JSON})
    assert r.status_code == 422 and r.json()["code"] == "cover_not_offered"
