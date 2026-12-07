"""Request and response shapes for the knowledge admin endpoints and for retrieval."""

from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field

DOC_TYPES = ("policy_wording", "guide", "procedure", "policy")
PRODUCT_LINES = ("health", "motor", "all")
AUDIENCES = ("customer", "staff")


class DocumentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=200)
    doc_type: str
    product_line: str = "health"
    plan_code: str | None = None
    version: str = Field(min_length=1, max_length=40)
    effective_date: date
    superseded_on: date | None = None
    audience: str = "customer"
    source_file: str = Field(min_length=1, max_length=200)
    markdown: str = Field(min_length=10)


class DocumentOut(BaseModel):
    id: uuid.UUID
    title: str
    doc_type: str
    product_line: str
    plan_code: str | None = None
    version: str
    effective_date: date
    superseded_on: date | None = None
    audience: str
    status: str
    chunk_count: int
    embedding_model: str | None = None


class SourceOut(BaseModel):
    """One citation: always document title, section and version."""

    document: str
    section: str
    version: str
    effective_date: date
    score: float


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=500)
    plan_code: str | None = None
    audience: str | None = None


class AnswerOut(BaseModel):
    answer: str
    confidence: str                      # HIGH | MEDIUM | NOT_FOUND
    sources: list[SourceOut] = []
    wording_version: str | None = None
    current_version: str | None = None
    version_note: str | None = None
    follow_up: bool = False
    disclaimer: str
