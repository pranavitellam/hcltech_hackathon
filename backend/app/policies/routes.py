"""Policy endpoints. Mounted by core.routing under /api/customer (customer-only);
every query is filtered by the signed-in customer, so one customer never sees another's."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Connection

from app.auth.deps import Principal, get_principal
from app.core.db import get_db
from app.policies import service
from app.policies.schemas import CancelOut, CancelRequest, PolicyOut

customer = APIRouter(prefix="/policies", tags=["policies"])


@customer.get("", response_model=list[PolicyOut])
def mine(limit: int = Query(50, ge=1, le=100), conn: Connection = Depends(get_db),
         me: Principal = Depends(get_principal)):
    return service.list_policies(conn, me.user_id, limit)


@customer.get("/{policy_no}", response_model=PolicyOut)
def one(policy_no: str, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.get_policy(conn, me.user_id, policy_no)


@customer.post("/{policy_no}/cancel", response_model=CancelOut)
def cancel(policy_no: str, body: CancelRequest | None = None, conn: Connection = Depends(get_db),
           me: Principal = Depends(get_principal)):
    policy, refund = service.cancel(conn, me.user_id, policy_no, (body.reason if body else None))
    return CancelOut(policy=policy, refund_amount=refund,
                     message=(f"Policy {policy_no} has been cancelled within the free-look period. "
                              f"The full premium will be refunded."))
