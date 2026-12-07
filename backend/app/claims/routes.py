"""Claim endpoints: the customer's own claims and the staff queue.

Mounted by core.routing under /api/customer (customer-only) and /api/staff; the staff
routes narrow that to the two claims roles.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import Connection

from app.auth.deps import Principal, get_principal, require_roles
from app.claims import service
from app.claims.eligibility import DISCLAIMER, DOC_LABELS
from app.claims.schemas import ClaimCreate, ClaimOut, DecisionIn, DocType, QueueOut, ReadinessOut
from app.core.db import get_db

customer = APIRouter(prefix="/claims", tags=["claims"])
staff = APIRouter(prefix="/claims", tags=["claims"])
public = APIRouter(prefix="/api/claims", tags=["claims"])

CLAIMS_STAFF = Depends(require_roles("claims_officer", "senior_claims_manager"))


@public.get("/document-types")
def document_types():
    """The document types a customer can upload, for the file-upload control."""
    return {"types": [{"code": code, "label": label} for code, label in DOC_LABELS.items()],
            "disclaimer": DISCLAIMER}


@customer.post("", response_model=ClaimOut, status_code=status.HTTP_201_CREATED)
def raise_claim(req: ClaimCreate, conn: Connection = Depends(get_db),
                me: Principal = Depends(get_principal)):
    return service.raise_claim(conn, me.user_id, req)


@customer.get("", response_model=list[ClaimOut])
def mine(limit: int = Query(20, ge=1, le=100), conn: Connection = Depends(get_db),
         me: Principal = Depends(get_principal)):
    return service.list_claims(conn, me.user_id, limit)


@customer.get("/{claim_no}", response_model=ClaimOut)
def one(claim_no: str, conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    return service.get_claim(conn, me.user_id, claim_no)


@customer.get("/{claim_no}/readiness", response_model=ReadinessOut)
def readiness(claim_no: str, conn: Connection = Depends(get_db),
              me: Principal = Depends(get_principal)):
    return service.readiness(conn, me.user_id, claim_no)


@customer.post("/{claim_no}/documents", response_model=ClaimOut,
               status_code=status.HTTP_201_CREATED)
async def upload(claim_no: str, doc_type: DocType = Form(...), file: UploadFile = File(...),
                 conn: Connection = Depends(get_db), me: Principal = Depends(get_principal)):
    body = await file.read()
    return service.upload_document(conn, me.user_id, claim_no, doc_type,
                                   file.filename or f"{doc_type}.pdf", file.content_type, body)


@staff.get("", response_model=QueueOut, dependencies=[CLAIMS_STAFF])
def claims_queue(status_filter: str | None = Query(None, alias="status"),
                 limit: int = Query(50, ge=1, le=100), conn: Connection = Depends(get_db),
                 me: Principal = Depends(get_principal)):
    return service.queue(conn, me.role, status_filter, limit)


@staff.get("/{claim_no}", response_model=ClaimOut, dependencies=[CLAIMS_STAFF])
def staff_one(claim_no: str, conn: Connection = Depends(get_db)):
    return service.staff_claim(conn, claim_no)


@staff.post("/{claim_no}/decision", response_model=ClaimOut, dependencies=[CLAIMS_STAFF])
def decide(claim_no: str, decision: DecisionIn, conn: Connection = Depends(get_db),
           me: Principal = Depends(get_principal)):
    return service.decide(conn, me.user_id, me.role, claim_no, decision)
