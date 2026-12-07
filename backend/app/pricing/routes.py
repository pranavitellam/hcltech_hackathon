"""Quote endpoints. Preview is public (quick quote before sign-up); saving a quote needs
a customer session and is mounted under /api/customer by core.routing."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import Connection

from app.auth.deps import Principal, get_principal
from app.core.db import get_db
from app.pricing import service
from app.pricing.schemas import QuotePreviewOut, QuoteRequest, SavedQuoteOut

public = APIRouter(prefix="/api/quotes", tags=["quotes"])
customer = APIRouter(prefix="/quotes", tags=["quotes"])


@public.post("/preview", response_model=QuotePreviewOut)
def preview(req: QuoteRequest, conn: Connection = Depends(get_db)):
    return service.preview(conn, req)


@customer.post("", response_model=SavedQuoteOut, status_code=status.HTTP_201_CREATED)
def save(req: QuoteRequest, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.save_quote(conn, me.user_id, req)


@customer.get("", response_model=list[SavedQuoteOut])
def my_quotes(limit: int = Query(20, ge=1, le=100), conn: Connection = Depends(get_db),
              me: Principal = Depends(get_principal)):
    return service.list_quotes(conn, me.user_id, limit)


@customer.get("/{quote_ref}", response_model=SavedQuoteOut)
def my_quote(quote_ref: str, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.get_quote(conn, me.user_id, quote_ref)
