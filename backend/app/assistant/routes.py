"""The AI-B assistant endpoint. Mounted by core.routing under /api/customer."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import Connection

from app.assistant import service
from app.auth.deps import Principal, get_principal
from app.core.db import get_db
from app.knowledge.schemas import AnswerOut, AskRequest

customer = APIRouter(prefix="/assistant", tags=["assistant"])


@customer.post("/ask", response_model=AnswerOut)
def ask(req: AskRequest, conn: Connection = Depends(get_db),
        me: Principal = Depends(get_principal)) -> AnswerOut:
    return service.ask(conn, req, customer_id=me.user_id)
