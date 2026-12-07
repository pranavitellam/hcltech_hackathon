"""Load the markdown knowledge documents in this folder into the knowledge base.

    cd backend && python ../db/knowledge/ingest.py

It runs against DATABASE_URL (the app role) and is idempotent: a document with the same
title and version is replaced and re-chunked. With AI_ENABLED=false the chunks get the
deterministic offline stub vector (see app/knowledge/embedding.py), so retrieval works
with no OpenAI key.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "backend"))

# Metadata lives here rather than in front matter, so the markdown stays readable
# and the dates match db/seed/data/catalog.json plan_wordings exactly.
DOCUMENTS = [
    {
        "file": "family-shield-2025.2.md",
        "title": "Family Shield Policy Wording",
        "doc_type": "policy_wording",
        "product_line": "health",
        "plan_code": "BG-FS",
        "version": "2025.2",
        "effective_date": date(2025, 4, 1),
        "superseded_on": date(2026, 4, 1),
        "audience": "customer",
    },
    {
        "file": "family-shield-2026.1.md",
        "title": "Family Shield Policy Wording",
        "doc_type": "policy_wording",
        "product_line": "health",
        "plan_code": "BG-FS",
        "version": "2026.1",
        "effective_date": date(2026, 4, 1),
        "superseded_on": None,
        "audience": "customer",
    },
    {
        "file": "care-plus-2025.1.md",
        "title": "Care Plus Policy Wording",
        "doc_type": "policy_wording",
        "product_line": "health",
        "plan_code": "OR-CP",
        "version": "2025.1",
        "effective_date": date(2025, 1, 1),
        "superseded_on": None,
        "audience": "customer",
    },
    {
        "file": "claims-faq-2025.1.md",
        "title": "SecureShield Claims FAQ",
        "doc_type": "guide",
        "product_line": "all",
        "plan_code": None,
        "version": "2025.1",
        "effective_date": date(2025, 1, 1),
        "superseded_on": None,
        "audience": "customer",
    },
]


def ingest_all(conn=None) -> list:
    """Ingest every document. Pass a connection to join an existing transaction."""
    from app.knowledge.schemas import DocumentIn
    from app.knowledge.service import ingest

    def run(c):
        return [
            ingest(c, DocumentIn(markdown=(HERE / d["file"]).read_text(encoding="utf-8"),
                                 source_file=d["file"],
                                 **{k: v for k, v in d.items() if k != "file"}))
            for d in DOCUMENTS
        ]

    if conn is not None:
        return run(conn)

    from app.core.db import get_engine

    with get_engine().connect() as c:
        out = run(c)
        c.commit()
        return out


if __name__ == "__main__":
    for doc in ingest_all():
        print(f"{doc.title} {doc.version}: {doc.chunk_count} chunks ({doc.embedding_model})")
