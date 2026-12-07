"""Proposal endpoints: the customer's draft and submit, and the underwriter's queue.

Mounted by core.routing under /api/customer (customer-only) and /api/staff (staff only;
the review routes narrow that to underwriters).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import Connection

from app.auth.deps import Principal, get_principal, require_roles
from app.core.db import get_db
from app.underwriting import service
from app.underwriting.engine import CONDITIONS
from app.underwriting.schemas import (
    ProposalCreate, ProposalOut, ProposalUpdate, ReferredProposalOut, ReviewDecision,
)

customer = APIRouter(prefix="/proposals", tags=["proposals"])
staff = APIRouter(prefix="/underwriting", tags=["underwriting"])
public = APIRouter(prefix="/api/underwriting", tags=["underwriting"])

UNDERWRITER = Depends(require_roles("underwriter"))


@public.get("/conditions")
def conditions():
    """The conditions a customer can declare, for the health-declaration form."""
    return [{"code": code, "label": label} for code, label in CONDITIONS.items()]


@customer.post("", response_model=ProposalOut, status_code=status.HTTP_201_CREATED)
def start(req: ProposalCreate, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.create_draft(conn, me.user_id, req.quote_ref.strip())


@customer.get("", response_model=list[ProposalOut])
def mine(limit: int = Query(20, ge=1, le=100), conn: Connection = Depends(get_db),
         me: Principal = Depends(get_principal)):
    return service.list_proposals(conn, me.user_id, limit)


@customer.get("/{proposal_no}", response_model=ProposalOut)
def one(proposal_no: str, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.get_proposal(conn, me.user_id, proposal_no)


@customer.patch("/{proposal_no}", response_model=ProposalOut)
def save(proposal_no: str, patch: ProposalUpdate, conn: Connection = Depends(get_db),
         me: Principal = Depends(get_principal)):
    return service.update_draft(conn, me.user_id, proposal_no, patch)


@customer.post("/{proposal_no}/submit", response_model=ProposalOut)
def submit(proposal_no: str, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.submit(conn, me.user_id, proposal_no)


@customer.post("/{proposal_no}/withdraw", status_code=status.HTTP_204_NO_CONTENT)
def withdraw(proposal_no: str, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    service.withdraw(conn, me.user_id, proposal_no)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@staff.get("/referred", response_model=list[ReferredProposalOut], dependencies=[UNDERWRITER])
def referred(limit: int = Query(50, ge=1, le=100), conn: Connection = Depends(get_db)):
    return service.list_referred(conn, limit)


@staff.post("/referred/{proposal_no}/decision", response_model=ProposalOut, dependencies=[UNDERWRITER])
def decide(proposal_no: str, decision: ReviewDecision, conn: Connection = Depends(get_db),
           me: Principal = Depends(get_principal)):
    return service.review(conn, me.user_id, me.role, proposal_no, decision)
