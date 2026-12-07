"""Payment endpoint. Mounted by core.routing under /api/customer (customer-only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from sqlalchemy import Connection

from app.auth.deps import Principal, get_principal
from app.core.db import get_db
from app.payments import service
from app.payments.adapter import SANDBOX_VPA
from app.payments.schemas import PaymentOut, PaymentRequest

customer = APIRouter(prefix="/payments", tags=["payments"])
public = APIRouter(prefix="/api/payments", tags=["payments"])


@public.get("/sandbox")
def sandbox():
    """What the payment page tells the customer: this is a mock gateway."""
    return {"sandbox": True, "test_upi_id": SANDBOX_VPA,
            "note": "This is a sandbox gateway. No real money moves and no card details are stored."}


@customer.post("", response_model=PaymentOut)
def pay(body: PaymentRequest, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.pay(conn, me.user_id, service.check_key(idempotency_key), body)
