"""Pricing engine unit tests. No database: the rating tables are read straight from the
seed file (db/seed/data/catalog.json), so these also prove the seed data reproduces the
brief's numbers (Use Case 2, sections 3.11 and 3.12)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.pricing.engine import (
    Addon, AgeBand, FamilyFactor, Member, PlanRef, QuoteInput, QuoteInputError, RatingTables,
    inr, quote, round_rupee,
)

D = Decimal


def _catalog_path() -> Path:
    here = Path(__file__).resolve()
    for root in (here.parents[2], here.parents[1]):  # repo layout, then Docker /app layout
        p = root / "db" / "seed" / "data" / "catalog.json"
        if p.exists():
            return p
    raise FileNotFoundError("catalog.json not found")


@pytest.fixture(scope="module")
def tables() -> RatingTables:
    c = json.loads(_catalog_path().read_text(encoding="utf-8"))
    rv = c["rating_version"]
    return RatingTables(
        version=rv["version"],
        online_discount_pct=D(rv["online_discount_pct"]),
        tax_rate=D(rv["tax_rate"]),
        quote_validity_days=rv["quote_validity_days"],
        max_rated_sum_insured=D(rv["max_rated_sum_insured"]),
        plans={p["code"]: PlanRef(p["code"], p["short_code"], p["name"]) for p in c["plans"]},
        base={(b["plan"], D(b["sum_insured"])): D(b["base_premium"]) for b in c["rating_base"]},
        family=tuple(FamilyFactor(f["key"], f["label"], f["adults"], f["children"], D(f["value"]))
                     for f in c["family_factors"]),
        age_bands=tuple(AgeBand(a["key"], a["label"], a["min_age"], a["max_age"], D(a["value"]))
                        for a in c["age_band_factors"]),
        addons={a["code"]: Addon(a["code"], a["name"], D(a["price"])) for a in c["addons"]},
    )


KULKARNI = (Member("self", 35), Member("spouse", 33), Member("son", 6))
LAKH_10 = D("1000000.00")


def q(tables, plan, members=KULKARNI, si=LAKH_10, addons=()):
    return quote(tables, QuoteInput(plan, D(si), tuple(members), tuple(addons)))


# --- Scenario 4: the four plan premiums -------------------------------------------

@pytest.mark.parametrize("plan,expected", [
    ("OR-CB", "14883.00"), ("OR-CP", "19239.00"), ("BG-FS", "21417.00"), ("HL-PH", "27951.00"),
])
def test_scenario4_kulkarni_premiums_at_10_lakh(tables, plan, expected):
    r = q(tables, plan)
    assert r.rated
    assert r.family_type == "2A1C" and r.family_factor == D("1.65")
    assert r.eldest_age == 35 and r.age_factor == D("1.10")
    assert r.plan_premium == D(expected)


# --- Scenario 5: 20 lakh, half-up rounding ----------------------------------------

def test_scenario5_family_shield_20_lakh_rounds_half_up(tables):
    r = q(tables, "BG-FS", si="2000000")
    assert r.plan_premium_unrounded == D("29947.5")
    assert r.plan_premium == D("29948.00")
    assert next(t for t in r.trace if t.step == "plan_premium").value == "INR 29,948 (from 29947.5)"


def test_round_rupee_is_half_up_not_bankers():
    assert round_rupee(D("29947.5")) == D("29948.00")
    assert round_rupee(D("1070.85")) == D("1071.00")
    assert round_rupee(D("2.5")) == D("3.00")      # banker's rounding would give 2
    assert round_rupee(D("2.49")) == D("2.00")


# --- Scenario 7: the full breakdown --------------------------------------------------

def test_scenario7_breakdown_with_two_addons(tables):
    r = q(tables, "BG-FS", addons=("CRITICAL_ILLNESS", "PERSONAL_ACCIDENT"))
    assert r.base_premium == D("11800.00")
    assert (r.family_factor, r.age_factor) == (D("1.65"), D("1.10"))
    assert r.plan_premium == D("21417.00")
    assert r.discount == D("1071.00")
    assert r.addons_total == D("2950.00")
    assert r.taxes == D("0.00")
    assert r.total == D("23296.00")
    assert r.monthly_equivalent == D("1941.00")
    assert r.total == r.plan_premium - r.discount + r.addons_total + r.taxes
    assert [a.code for a in r.addons] == ["CRITICAL_ILLNESS", "PERSONAL_ACCIDENT"]


def test_trace_explains_every_number(tables):
    r = q(tables, "BG-FS", addons=("CRITICAL_ILLNESS", "PERSONAL_ACCIDENT"))
    steps = {t.step: t for t in r.trace}
    assert steps["base"].value == "INR 11,800" and steps["base"].source == "rating table 2026.1"
    assert steps["family_factor"].value == "x 1.65"
    assert steps["age_factor"].value == "x 1.10"
    assert steps["plan_premium"].value == "INR 21,417"
    assert steps["discount"].value == "- INR 1,071"
    assert steps["addon:CRITICAL_ILLNESS"].value == "+ INR 2,300"
    assert steps["total"].value == "INR 23,296"


def test_no_float_anywhere_in_result(tables):
    r = q(tables, "BG-FS", addons=("OPD",))
    for name in ("base_premium", "plan_premium", "discount", "addons_total", "taxes", "total",
                 "monthly_equivalent", "family_factor", "age_factor"):
        assert isinstance(getattr(r, name), Decimal), name


def test_tax_rate_comes_from_tables(tables):
    from dataclasses import replace
    taxed = replace(tables, tax_rate=D("0.18"))
    r = q(taxed, "BG-FS", addons=("CRITICAL_ILLNESS", "PERSONAL_ACCIDENT"))
    # 18% of 23,296 = 4,193.28 -> 4,193
    assert r.taxes == D("4193.00") and r.total == D("27489.00")


# --- Factors and bands ---------------------------------------------------------------

@pytest.mark.parametrize("members,family,factor", [
    ([Member("self", 30)], "1A", "1.00"),
    ([Member("spouse", 30)], "1A", "1.00"),
    ([Member("self", 30), Member("spouse", 28)], "2A", "1.55"),
    ([Member("self", 30), Member("spouse", 28), Member("daughter", 2)], "2A1C", "1.65"),
    ([Member("self", 30), Member("spouse", 28), Member("son", 2), Member("daughter", 1)], "2A2C", "1.75"),
])
def test_family_type(tables, members, family, factor):
    r = q(tables, "OR-CP", members)
    assert (r.family_type, r.family_factor) == (family, D(factor))


@pytest.mark.parametrize("age,band", [(0, "0-30"), (30, "0-30"), (31, "31-35"), (35, "31-35"),
                                      (36, "36-40"), (45, "41-45"), (50, "46-50")])
def test_age_band_boundaries_use_eldest(tables, age, band):
    r = q(tables, "OR-CP", [Member("self", age)])
    assert r.age_band == band


def test_eldest_member_decides_band_even_if_spouse(tables):
    r = q(tables, "OR-CP", [Member("self", 29), Member("spouse", 41)])
    assert r.eldest_age == 41 and r.age_band == "41-45"


# --- Not rated: honest answers instead of invented prices ----------------------------

def test_over_50_is_not_rated(tables):
    r = q(tables, "BG-FS", [Member("self", 70)])
    assert not r.rated and r.not_rated_code == "age_not_rated"
    assert r.plan_premium is None and r.total is None
    assert "70" in r.not_rated_reason


def test_premier_health_not_offered_at_5_lakh(tables):
    r = q(tables, "HL-PH", si="500000")
    assert not r.rated and r.not_rated_code == "cover_not_offered"
    assert "10 lakh" in r.not_rated_reason


def test_cover_above_20_lakh_needs_underwriting(tables):
    r = q(tables, "BG-FS", si="2500000")
    assert not r.rated and r.not_rated_code == "cover_needs_underwriting"


def test_single_parent_family_not_in_table(tables):
    r = q(tables, "BG-FS", [Member("self", 35), Member("son", 6)])
    assert not r.rated and r.not_rated_code == "family_not_rated"


# --- Bad input -------------------------------------------------------------------------

@pytest.mark.parametrize("members,code", [
    ([], "members_required"),
    ([Member("son", 6)], "adult_required"),
    ([Member("self", 35), Member("self", 33)], "duplicate_member"),
    ([Member("self", 35), Member("son", 1), Member("son", 2), Member("daughter", 3)], "too_many_children"),
])
def test_bad_members(tables, members, code):
    with pytest.raises(QuoteInputError) as e:
        q(tables, "BG-FS", members)
    assert e.value.code == code


def test_unknown_plan_and_addon(tables):
    with pytest.raises(QuoteInputError):
        q(tables, "XX-YY")
    with pytest.raises(QuoteInputError):
        q(tables, "BG-FS", addons=("FREE_MONEY",))
    with pytest.raises(QuoteInputError):
        q(tables, "BG-FS", addons=("OPD", "OPD"))


def test_inr_formatting():
    assert inr(D("1250000")) == "INR 12,50,000"
    assert inr(D("23296.00")) == "INR 23,296"
    assert inr(D("999")) == "INR 999"
    assert inr(D("1070.85")) == "INR 1,070.85"
