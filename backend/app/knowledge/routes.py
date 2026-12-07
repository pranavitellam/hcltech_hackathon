"""Admin knowledge-base endpoints. Mounted by core.routing under /api/admin."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import Connection

from app.auth.deps import Principal, get_principal
from app.core.db import get_db
from app.knowledge import service
from app.knowledge.schemas import DocumentIn, DocumentOut

admin = APIRouter(prefix="/knowledge", tags=["knowledge"])


@admin.post("/documents", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
def upload(doc: DocumentIn, conn: Connection = Depends(get_db),
           me: Principal = Depends(get_principal)) -> DocumentOut:
    return service.ingest(conn, doc, user_id=me.user_id)


@admin.get("/documents", response_model=list[DocumentOut])
def documents(limit: int = Query(100, ge=1, le=500),
              conn: Connection = Depends(get_db)) -> list[DocumentOut]:
    return service.list_documents(conn, limit)


@admin.post("/documents/{document_id}/reindex", response_model=DocumentOut)
def reindex(document_id: uuid.UUID, conn: Connection = Depends(get_db),
            me: Principal = Depends(get_principal)) -> DocumentOut:
    return service.reindex(conn, document_id, user_id=me.user_id)
