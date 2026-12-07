"""AI-B, the knowledge assistant: answer a customer's question from the wording that
applies to THEM.

Differentiator D3, version-aware answers: a customer who bought Family Shield on
22 Oct 2025 is answered from wording 2025.2 even though 2026.1 is what a new customer
gets today - and the answer says so, instead of quietly quoting the newer rule.

The assistant never decides a claim. Every answer carries the disclaimer below and
cites document title, section and version.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, Field
from sqlalchemy import Connection, text

from app.ai_gateway.gateway import ask_model
from app.core.clock import today
from app.core.errors import AppError
from app.knowledge import service as knowledge
from app.knowledge.chunking import sanitize_context
from app.knowledge.schemas import AnswerOut, AskRequest, SourceOut

DISCLAIMER = (
    "This is general information from the policy wording that applies to you. It is not "
    "a claim decision and never promises that a claim will be paid - every claim is "
    "assessed on its own facts when it is made."
)

NOT_FOUND_ANSWER = (
    "I could not find this in the policy documents that apply to you, so I would rather "
    "not guess. I have flagged it for a person to follow up."
)


class ModelAnswer(BaseModel):
    """What the model is allowed to return. Anything else fails the schema check."""

    answer: str = Field(min_length=1, max_length=1200)


@dataclass(frozen=True)
class Context:
    plan_id: uuid.UUID | None
    plan_name: str | None
    version: str | None          # the version frozen on the customer's policy, if any
    as_of: date


def _resolve_context(conn: Connection, customer_id: uuid.UUID | None,
                     plan_code: str | None) -> Context:
    """Which plan, and which wording version is in force for this person."""
    plan_id = plan_name = None
    if plan_code:
        row = conn.execute(text(
            "SELECT id, name FROM plan WHERE code = :c AND status = 'active'"
        ), {"c": plan_code}).mappings().first()
        if row is None:
            raise AppError(404, "This plan is not available.", code="unknown_plan", field="plan_code")
        plan_id, plan_name = row["id"], row["name"]

    if customer_id is not None:
        policy = conn.execute(text(
            """SELECT p.plan_id, p.wording_version, p.inception_date, pl.name
                 FROM policy p JOIN plan pl ON pl.id = p.plan_id
                WHERE p.customer_id = :cid AND p.status = 'active'
                  AND (CAST(:pid AS uuid) IS NULL OR p.plan_id = CAST(:pid AS uuid))
                ORDER BY p.inception_date DESC LIMIT 1"""
        ), {"cid": customer_id, "pid": str(plan_id) if plan_id else None}).mappings().first()
        if policy is not None:
            # The version frozen on the policy, read as of the day cover started.
            return Context(policy["plan_id"], policy["name"], policy["wording_version"],
                           policy["inception_date"])

    return Context(plan_id, plan_name, None, today())


def _extractive(hit: knowledge.Hit) -> str:
    """The offline answer: quote the clause rather than invent one.

    Used whenever the gateway falls back (AI off, timeout, error, bad schema). The text
    has already been through sanitize_context, so instruction-shaped lines are gone.
    """
    body = " ".join(sanitize_context(hit.chunk_text).split())
    sentences = body.split(". ")
    quote = ". ".join(sentences[:3]).strip()
    if quote and not quote.endswith("."):
        quote += "."
    return f"From {hit.title} (version {hit.version}), {hit.section}: {quote}"


def ask(conn: Connection, req: AskRequest, *, customer_id: uuid.UUID | None = None) -> AnswerOut:
    ctx = _resolve_context(conn, customer_id, req.plan_code)
    audience = req.audience or "customer"
    hits = knowledge.retrieve(conn, req.question, plan_id=ctx.plan_id, audience=audience,
                              as_of=ctx.as_of, version=ctx.version)

    # RRF decides WHICH chunks come back; the best-scoring of them decides how
    # confident the answer is and which clause is quoted.
    best = max(hits, key=lambda h: h.score) if hits else None
    confidence = knowledge.confidence_for(best.score) if best else "NOT_FOUND"
    hits = sorted(hits, key=lambda h: h.score, reverse=True)
    sources = [SourceOut(document=h.title, section=h.section, version=h.version,
                         effective_date=h.effective_date, score=h.score) for h in hits]

    version_note = None
    current = knowledge.current_version(conn, ctx.plan_id) if ctx.plan_id else None
    if ctx.version and current and current != ctx.version:
        version_note = (
            f"Answered from the wording frozen on your policy (version {ctx.version}). "
            f"The current version for new customers is {current} and its terms differ."
        )

    if best is None or confidence == "NOT_FOUND":
        # Nothing reliable: say so, flag a follow-up, and still log the interaction.
        ask_model("answer", {"question": req.question}, ModelAnswer,
                  ModelAnswer(answer=NOT_FOUND_ANSWER), conn=conn, user_id=customer_id,
                  sources=[], confidence="NOT_FOUND")
        return AnswerOut(answer=NOT_FOUND_ANSWER, confidence="NOT_FOUND", sources=[],
                         wording_version=ctx.version, current_version=current,
                         version_note=version_note, follow_up=True, disclaimer=DISCLAIMER)

    # Retrieved text is passed as DATA. sanitize_context has already dropped
    # instruction-shaped lines; the gateway's system prompt repeats the rule.
    context_block = "\n\n".join(
        f"[{h.title} | {h.section} | version {h.version}]\n{sanitize_context(h.chunk_text)}"
        for h in hits
    )
    result = ask_model(
        "answer",
        {"question": req.question, "context": context_block, "plan_name": ctx.plan_name,
         "wording_version": best.version,
         # Dropped by the allow-list - proof it never reaches the prompt.
         "customer_id": str(customer_id) if customer_id else None},
        ModelAnswer,
        ModelAnswer(answer=_extractive(best)),
        conn=conn, user_id=customer_id,
        sources=[s.model_dump(mode="json") for s in sources], confidence=confidence,
    )
    answer = sanitize_context(result.value.answer)
    return AnswerOut(answer=answer, confidence=confidence, sources=sources,
                     wording_version=best.version, current_version=current,
                     version_note=version_note, follow_up=confidence == "MEDIUM",
                     disclaimer=DISCLAIMER)
