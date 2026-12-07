"""Knowledge base: ingest (chunk + embed + store) and hybrid retrieval.

Retrieval order, and why
-----------------------
1. FILTER FIRST, on metadata the database can index: audience, plan, and the wording
   version in force on `as_of`. Searching the whole corpus and filtering afterwards
   would let a staff-only procedure or last year's wording win on relevance and then
   vanish, which looks like the assistant "forgot" something.
2. Then HYBRID search over the surviving chunks: Postgres full-text (the stored tsvector
   and its GIN index) AND exact cosine search over the pgvector column.
3. Merge the two rankings with Reciprocal Rank Fusion, so a chunk that both channels
   like beats one that only one channel loves.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import Connection, text

from app.ai_gateway.gateway import embed_text
from app.audit.service import record
from app.core.clock import today
from app.core.errors import AppError
from app.knowledge.chunking import chunk_markdown, sanitize_context
from app.knowledge.embedding import score as blended_score, stub_vector, to_pgvector
from app.knowledge.schemas import DocumentIn, DocumentOut

RRF_K = 60
CHANNEL_DEPTH = 10          # how deep each channel is read before fusion

HIGH = 0.80
MEDIUM = 0.65


def rrf_score(fts_rank: int | None, vec_rank: int | None, k: int = RRF_K) -> float:
    """Reciprocal Rank Fusion: 1/(k+rank) from each channel that returned the chunk."""
    total = 0.0
    if fts_rank:
        total += 1.0 / (k + fts_rank)
    if vec_rank:
        total += 1.0 / (k + vec_rank)
    return total


def confidence_for(value: float) -> str:
    if value > HIGH:
        return "HIGH"
    if value >= MEDIUM:
        return "MEDIUM"
    return "NOT_FOUND"


@dataclass(frozen=True)
class Hit:
    document_id: uuid.UUID
    title: str
    version: str
    effective_date: date
    section: str
    chunk_text: str
    cosine: float
    fts_rank: int | None
    vec_rank: int | None
    rrf: float
    score: float


# --- ingest ---------------------------------------------------------------------------

def _plan_id(conn: Connection, plan_code: str | None) -> uuid.UUID | None:
    if not plan_code:
        return None
    pid = conn.execute(text("SELECT id FROM plan WHERE code = :c"), {"c": plan_code}).scalar()
    if pid is None:
        raise AppError(404, "This plan is not available.", code="unknown_plan", field="plan_code")
    return pid


def _store_chunks(conn: Connection, document_id: uuid.UUID, markdown: str,
                  *, user_id: uuid.UUID | None) -> tuple[int, bool]:
    conn.execute(text("DELETE FROM document_chunk WHERE document_id = :d"), {"d": document_id})
    chunks = chunk_markdown(markdown)
    used_model = False
    for chunk in chunks:
        vector, model_used = embed_text(f"{chunk.section}\n{chunk.text}", conn=conn, user_id=user_id)
        used_model = used_model or model_used
        conn.execute(text(
            """INSERT INTO document_chunk (document_id, chunk_index, section, chunk_text,
                                           token_count, embedding)
               VALUES (:d, :i, :s, :t, :n, CAST(:v AS vector))"""
        ), {"d": document_id, "i": chunk.index, "s": chunk.section, "t": chunk.text,
            "n": chunk.token_count, "v": to_pgvector(vector)})
    return len(chunks), used_model


def ingest(conn: Connection, doc: DocumentIn, *, user_id: uuid.UUID | None = None) -> DocumentOut:
    """Create (or replace) a knowledge document and index its chunks."""
    plan_id = _plan_id(conn, doc.plan_code)
    sha = hashlib.sha256(doc.markdown.encode()).hexdigest()
    existing = conn.execute(text(
        "SELECT id FROM knowledge_document WHERE title = :t AND version = :v"
    ), {"t": doc.title, "v": doc.version}).scalar()

    if existing:
        document_id = existing
        conn.execute(text(
            """UPDATE knowledge_document
                  SET doc_type = :dt, product_line = :pl, plan_id = :pid, effective_date = :eff,
                      superseded_on = :sup, audience = :aud, source_file = :src,
                      content_sha256 = :sha, status = 'indexing', last_error = NULL
                WHERE id = :id"""
        ), {"dt": doc.doc_type, "pl": doc.product_line, "pid": plan_id, "eff": doc.effective_date,
            "sup": doc.superseded_on, "aud": doc.audience, "src": doc.source_file,
            "sha": sha, "id": document_id})
    else:
        document_id = conn.execute(text(
            """INSERT INTO knowledge_document
                 (title, doc_type, product_line, plan_id, version, effective_date, superseded_on,
                  audience, status, source_file, content_sha256, uploaded_by)
               VALUES (:t, :dt, :pl, :pid, :v, :eff, :sup, :aud, 'indexing', :src, :sha, :by)
               RETURNING id"""
        ), {"t": doc.title, "dt": doc.doc_type, "pl": doc.product_line, "pid": plan_id,
            "v": doc.version, "eff": doc.effective_date, "sup": doc.superseded_on,
            "aud": doc.audience, "src": doc.source_file, "sha": sha, "by": user_id}).scalar()

    count, used_model = _store_chunks(conn, document_id, doc.markdown, user_id=user_id)
    from app.core.config import get_settings

    model = get_settings().openai_embedding_model if used_model else "offline-stub-1536"
    conn.execute(text(
        """UPDATE knowledge_document
              SET status = 'indexed', chunk_count = :n, embedding_model = :m, indexed_at = now()
            WHERE id = :id"""
    ), {"n": count, "m": model, "id": document_id})
    record(conn, action="knowledge.indexed", entity="knowledge_document", entity_id=document_id,
           actor_id=user_id, actor_role="admin",
           details={"title": doc.title, "version": doc.version, "chunks": count, "model": model})
    return get_document(conn, document_id)


def reindex(conn: Connection, document_id: uuid.UUID, *, user_id: uuid.UUID | None = None) -> DocumentOut:
    """Re-embed the stored chunks of a document (e.g. after switching the model on)."""
    rows = conn.execute(text(
        "SELECT section, chunk_text FROM document_chunk WHERE document_id = :d ORDER BY chunk_index"
    ), {"d": document_id}).mappings().all()
    if not rows:
        raise AppError(404, "This document has no indexed content.", code="not_found")
    used_model = False
    for row in rows:
        vector, model_used = embed_text(f"{row['section']}\n{row['chunk_text']}", conn=conn, user_id=user_id)
        used_model = used_model or model_used
        conn.execute(text(
            "UPDATE document_chunk SET embedding = CAST(:v AS vector) "
            "WHERE document_id = :d AND section = :s AND chunk_text = :t"
        ), {"v": to_pgvector(vector), "d": document_id, "s": row["section"], "t": row["chunk_text"]})
    from app.core.config import get_settings

    model = get_settings().openai_embedding_model if used_model else "offline-stub-1536"
    conn.execute(text(
        "UPDATE knowledge_document SET status='indexed', embedding_model=:m, indexed_at=now(), "
        "chunk_count=:n WHERE id=:id"
    ), {"m": model, "n": len(rows), "id": document_id})
    record(conn, action="knowledge.reindexed", entity="knowledge_document", entity_id=document_id,
           actor_id=user_id, actor_role="admin", details={"chunks": len(rows), "model": model})
    return get_document(conn, document_id)


_DOC_SELECT = """SELECT d.id, d.title, d.doc_type, d.product_line, p.code AS plan_code, d.version,
                        d.effective_date, d.superseded_on, d.audience, d.status, d.chunk_count,
                        d.embedding_model
                 FROM knowledge_document d LEFT JOIN plan p ON p.id = d.plan_id"""


def get_document(conn: Connection, document_id: uuid.UUID) -> DocumentOut:
    row = conn.execute(text(_DOC_SELECT + " WHERE d.id = :id"), {"id": document_id}).mappings().first()
    if row is None:
        raise AppError(404, "Document not found.", code="not_found")
    return DocumentOut(**row)


def list_documents(conn: Connection, limit: int = 100) -> list[DocumentOut]:
    rows = conn.execute(text(
        _DOC_SELECT + " ORDER BY d.title, d.effective_date DESC LIMIT :n"
    ), {"n": limit}).mappings().all()
    return [DocumentOut(**r) for r in rows]


# --- retrieval ------------------------------------------------------------------------

_SEARCH = text("""
WITH candidate AS (
  SELECT c.id, c.section, c.chunk_text, c.tsv, c.embedding,
         d.id AS document_id, d.title, d.version, d.effective_date
  FROM document_chunk c
  JOIN knowledge_document d ON d.id = c.document_id
  WHERE d.status = 'indexed'
    AND d.audience = CAST(:audience AS text)
    AND (d.plan_id IS NULL OR d.plan_id = CAST(:plan_id AS uuid))
    AND (CAST(:plan_id AS uuid) IS NOT NULL OR d.plan_id IS NULL)
    AND d.effective_date <= CAST(:as_of AS date)
    AND (d.superseded_on IS NULL OR d.superseded_on > CAST(:as_of AS date))
    AND (CAST(:version AS text) IS NULL OR d.plan_id IS NULL OR d.version = CAST(:version AS text))
),
fts AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(tsv, q.query) DESC, id) AS rank
  FROM candidate, plainto_tsquery('english', CAST(:question AS text)) AS q(query)
  WHERE tsv @@ q.query
  LIMIT CAST(:depth AS integer)
),
vec AS (
  SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> CAST(:vector AS vector), id) AS rank,
         1 - (embedding <=> CAST(:vector AS vector)) AS cosine
  FROM candidate
  WHERE embedding IS NOT NULL
  LIMIT CAST(:depth AS integer)
)
SELECT c.document_id, c.title, c.version, c.effective_date, c.section, c.chunk_text,
       COALESCE(v.cosine, 0) AS cosine, f.rank AS fts_rank, v.rank AS vec_rank
FROM candidate c
LEFT JOIN fts f ON f.id = c.id
LEFT JOIN vec v ON v.id = c.id
WHERE f.id IS NOT NULL OR v.id IS NOT NULL
""")


def retrieve(conn: Connection, question: str, *, plan_id: uuid.UUID | None = None,
             audience: str = "customer", as_of: date | None = None,
             version: str | None = None, limit: int = 4) -> list[Hit]:
    """Filter first (plan / audience / version in force), then hybrid search + RRF."""
    vector, _ = embed_text(question)          # not logged: this is the query side of search
    rows = conn.execute(_SEARCH, {
        "audience": audience,
        "plan_id": str(plan_id) if plan_id else None,
        "as_of": as_of or today(),
        "version": version,
        "question": question,
        "vector": to_pgvector(vector),
        "depth": CHANNEL_DEPTH,
    }).mappings().all()

    hits = []
    for r in rows:
        fused = rrf_score(r["fts_rank"], r["vec_rank"])
        clean = sanitize_context(r["chunk_text"])
        hits.append(Hit(
            document_id=r["document_id"], title=r["title"], version=r["version"],
            effective_date=r["effective_date"], section=r["section"], chunk_text=clean,
            cosine=float(r["cosine"]), fts_rank=r["fts_rank"], vec_rank=r["vec_rank"],
            rrf=fused,
            # The section heading counts towards the score too: it is the part of the
            # chunk weighted 'A' in the stored tsvector.
            score=round(blended_score(question, r["section"] + " " + clean,
                                      float(r["cosine"])), 4),
        ))
    hits.sort(key=lambda h: (h.rrf, h.score), reverse=True)
    return hits[:limit]


def current_version(conn: Connection, plan_id: uuid.UUID, *, audience: str = "customer",
                    as_of: date | None = None) -> str | None:
    """The wording version a new customer of this plan would be sold today."""
    return conn.execute(text(
        """SELECT version FROM knowledge_document
            WHERE plan_id = :p AND audience = :a AND status = 'indexed'
              AND doc_type = 'policy_wording'
              AND effective_date <= :d AND (superseded_on IS NULL OR superseded_on > :d)
            ORDER BY effective_date DESC LIMIT 1"""
    ), {"p": plan_id, "a": audience, "d": as_of or today()}).scalar()
