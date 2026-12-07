"""Public catalogue endpoints (no sign-in needed to browse and price plans)."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Connection

from app.catalog import service
from app.catalog.service import CompareOut, PlanFilters, PlanListOut, PlanOut, SortKey
from app.core.db import get_db
from app.core.errors import AppError
from app.pricing.schemas import check_pin

public = APIRouter(prefix="/api/plans", tags=["catalogue"])

MembersQ = Query(None, description="Who to cover, e.g. self:35,spouse:33,son:6", max_length=80)
CoverQ = Query(None, gt=0, le=100_000_000, description="Sum insured in rupees, e.g. 1000000")


def _pin(pin: str | None) -> str | None:
    try:
        return check_pin(pin)
    except ValueError as exc:
        raise AppError(422, str(exc), code="bad_pin", field="pin") from exc


@public.get("", response_model=PlanListOut)
def list_plans(
    members: str | None = MembersQ,
    cover: Decimal | None = CoverQ,
    pin: str | None = Query(None, max_length=6),
    no_copay: bool = False,
    maternity: bool = False,
    max_waiting_months: int | None = Query(None, ge=0, le=120),
    max_premium: Decimal | None = Query(None, gt=0),
    sort: SortKey = "recommended",
    conn: Connection = Depends(get_db),
):
    return service.list_plans(
        conn, members=service.parse_members(members), sum_insured=cover, pin=_pin(pin),
        filters=PlanFilters(no_copay, maternity, max_waiting_months, max_premium), sort=sort,
    )


@public.get("/compare", response_model=CompareOut)
def compare(
    ids: str = Query(..., max_length=80, description="Plan codes, comma separated, up to 3"),
    members: str | None = MembersQ,
    cover: Decimal | None = CoverQ,
    conn: Connection = Depends(get_db),
):
    return service.compare(conn, ids.split(","), members=service.parse_members(members), sum_insured=cover)


@public.get("/{code}", response_model=PlanOut)
def get_plan(code: str, members: str | None = MembersQ, cover: Decimal | None = CoverQ,
             conn: Connection = Depends(get_db)):
    return service.get_plan(conn, code, members=service.parse_members(members), sum_insured=cover)
