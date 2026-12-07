"""Business date. Every "today" in the app (ages, free-look, renewal, waiting periods)
comes from here, so the demo can run as if it were 25 Nov 2026 (DEMO_TODAY)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.config import get_settings

IST = ZoneInfo("Asia/Kolkata")


def today() -> date:
    override = get_settings().demo_today
    if override:
        return date.fromisoformat(override)
    return datetime.now(IST).date()


def inception_date() -> date:
    """Cover starts the day after the purchase (the brief: bought 25 Nov, runs from 26 Nov).
    Underwriting entry ages and the policy period both use this day."""
    return today() + timedelta(days=1)


def age_on(dob: date, on: date) -> int:
    """Completed years on a given day (birthday counts on the day itself)."""
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))
