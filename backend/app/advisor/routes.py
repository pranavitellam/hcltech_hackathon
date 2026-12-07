"""AI-A endpoints.

`customer` is mounted by core.routing under /api/customer (so POST /api/customer/advisor/ask),
`public` is the same handler open to a visitor who has not signed in yet, because the
advisor is the first thing on the landing page and it reads nothing private.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import Connection

from app.advisor import service
from app.advisor.schemas import AdvisorAnswer, AskRequest
from app.auth.deps import Principal, get_principal
from app.core.db import get_db

customer = APIRouter(prefix="/advisor", tags=["advisor"])
public = APIRouter(prefix="/api/advisor", tags=["advisor"])


@customer.post("/ask", response_model=AdvisorAnswer)
def ask(req: AskRequest, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.ask(conn, req, user_id=me.user_id, role=me.role)


@public.post("/ask", response_model=AdvisorAnswer)
def ask_public(req: AskRequest, conn: Connection = Depends(get_db)):
    return service.ask(conn, req)
