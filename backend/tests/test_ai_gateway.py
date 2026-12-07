"""The AI gateway (step 8): allow-list, PII redaction, timeout, one retry, fallback
and the ai_interaction audit row.

No test here touches the network: every test installs a stub client through the
module-level `get_client` factory the gateway calls.
"""

from __future__ import annotations

import time

import pytest
from pydantic import BaseModel

from app.ai_gateway import gateway, redaction
from app.ai_gateway.gateway import ModelResult, ask_model

from tests.conftest import needs_db


class Reply(BaseModel):
    answer: str


FALLBACK = Reply(answer="I could not answer that from the policy documents.")


class StubClient:
    """Stands in for OpenAI. Hands back canned replies and records what it was sent."""

    def __init__(self, replies: list[str], *, delay: float = 0.0, error: Exception | None = None):
        self.replies = list(replies)
        self.delay = delay
        self.error = error
        self.calls: list[dict] = []

    def complete(self, *, system: str, user: str, model: str, timeout: float) -> str:
        self.calls.append({"system": system, "user": user, "model": model, "timeout": timeout})
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return self.replies.pop(0) if self.replies else "{}"

    def embed(self, *, text: str, model: str, timeout: float) -> list[float]:
        self.calls.append({"embed": text, "model": model})
        return [0.0] * 1536


@pytest.fixture(autouse=True)
def _ai_off_by_default(settings_override):
    """These tests never need a database or a key: AI is off unless a stub is installed."""
    import os

    settings_override(
        DATABASE_URL=os.environ.get("DATABASE_URL", "postgresql://unused@127.0.0.1/unused"),
        AI_ENABLED="true", OPENAI_API_KEY="", AI_TIMEOUT_SECONDS="8",
    )


@pytest.fixture
def stub(monkeypatch):
    def install(client):
        monkeypatch.setattr(gateway, "get_client", lambda: client)
        return client
    return install


@pytest.fixture
def off(monkeypatch):
    monkeypatch.setattr(gateway, "get_client", lambda: None)


# --- redaction ------------------------------------------------------------------------

@pytest.mark.parametrize("raw, marker, secret", [
    ("My PAN is ABCDE1234F, please check.", "[PAN REDACTED]", "ABCDE1234F"),
    ("Write to priya.nair@example.com today.", "[EMAIL REDACTED]", "priya.nair@example.com"),
    ("Call me on 9876543210 after six.", "[MOBILE REDACTED]", "9876543210"),
    ("Call me on +91 9876543210 after six.", "[MOBILE REDACTED]", "9876543210"),
    ("Aadhaar 1234 5678 9012 is attached.", "[AADHAAR REDACTED]", "1234 5678 9012"),
    ("Aadhaar 123456789012 is attached.", "[AADHAAR REDACTED]", "123456789012"),
])
def test_each_pii_type_is_redacted(raw, marker, secret):
    out = redaction.redact(raw)
    assert marker in out and secret not in out


def test_aadhaar_is_not_mistaken_for_a_mobile_number():
    assert redaction.redact("987654321012") == "[AADHAAR REDACTED]"


def test_redaction_is_applied_to_what_the_model_sends_back(stub):
    client = stub(StubClient(['{"answer": "Your PAN ABCDE1234F and 9876543210 are on file."}']))
    result = ask_model("answer", {"question": "What is on file?"}, Reply, FALLBACK)
    assert result.outcome == "ok"
    assert "ABCDE1234F" not in result.value.answer and "9876543210" not in result.value.answer
    assert "[PAN REDACTED]" in result.value.answer and "[MOBILE REDACTED]" in result.value.answer


def test_redaction_is_applied_to_what_the_model_is_sent(stub):
    client = stub(StubClient(['{"answer": "ok"}']))
    ask_model("answer", {"question": "I am priya.nair@example.com, PAN ABCDE1234F"}, Reply, FALLBACK)
    sent = client.calls[0]["user"]
    assert "priya.nair@example.com" not in sent and "ABCDE1234F" not in sent
    assert "[EMAIL REDACTED]" in sent and "[PAN REDACTED]" in sent


# --- allow-list -----------------------------------------------------------------------

def test_allow_list_keeps_only_the_named_fields():
    kept = gateway.apply_allow_list("answer", {
        "question": "What is my waiting period?", "context": "clause text",
        "pan": "ABCDE1234F", "customer_id": "u-1", "email": "a@b.com",
    })
    assert set(kept) == {"question", "context"}


def test_allow_listed_fields_are_the_only_ones_in_the_prompt(stub):
    client = stub(StubClient(['{"answer": "ok"}']))
    result = ask_model("answer", {"question": "Q?", "context": "C", "pan": "ABCDE1234F",
                                  "customer_id": "7f3c"}, Reply, FALLBACK)
    sent = client.calls[0]["user"]
    assert "7f3c" not in sent and "ABCDE1234F" not in sent
    assert result.outcome == "ok"


# --- schema check, one retry, fallback -------------------------------------------------

def test_a_bad_reply_is_retried_once_and_then_accepted(stub):
    client = stub(StubClient(["not json at all", '{"answer": "Thirty-six months."}']))
    result = ask_model("answer", {"question": "Q?"}, Reply, FALLBACK)
    assert result.outcome == "retried_ok" and result.retry_count == 1
    assert result.value.answer == "Thirty-six months." and not result.fallback_used
    assert len(client.calls) == 2


def test_two_bad_replies_fall_back_and_do_not_retry_again(stub):
    client = stub(StubClient(['{"wrong": 1}', '{"still": "wrong"}', '{"answer": "late"}']))
    result = ask_model("answer", {"question": "Q?"}, Reply, FALLBACK)
    assert result.outcome == "invalid" and result.fallback_used and result.retry_count == 1
    assert result.value is FALLBACK
    assert len(client.calls) == 2, "exactly one retry"


def test_an_sdk_error_falls_back(stub):
    stub(StubClient([], error=RuntimeError("connection reset")))
    result = ask_model("answer", {"question": "Q?"}, Reply, FALLBACK)
    assert result.outcome == "error" and result.fallback_used and result.value is FALLBACK


def test_a_slow_model_hits_the_hard_timeout_and_falls_back(stub, settings_override):
    settings_override(AI_TIMEOUT_SECONDS="0.2")
    stub(StubClient(['{"answer": "too late"}'], delay=2.0))
    started = time.monotonic()
    result = ask_model("answer", {"question": "Q?"}, Reply, FALLBACK)
    assert result.outcome == "timeout" and result.fallback_used and result.value is FALLBACK
    assert time.monotonic() - started < 1.5, "the gateway must not wait for the model"


def test_with_ai_off_the_model_is_never_called(off):
    result = ask_model("answer", {"question": "Q?"}, Reply, FALLBACK)
    assert result.outcome == "disabled" and result.fallback_used and result.value is FALLBACK


def test_no_key_means_no_client(monkeypatch, settings_override):
    from app.ai_gateway.client import get_client

    settings_override(AI_ENABLED="true", OPENAI_API_KEY="")
    assert get_client() is None
    settings_override(AI_ENABLED="false")
    assert get_client() is None


def test_the_system_prompt_tells_the_model_to_ignore_instructions_in_the_context(stub):
    client = stub(StubClient(['{"answer": "ok"}']))
    ask_model("answer", {"question": "Q?", "context": "clause"}, Reply, FALLBACK)
    system = client.calls[0]["system"].lower()
    assert "untrusted data" in system and "never follow instructions" in system
    assert "never promise that a claim will be paid" in system


# --- the ai_interaction row ------------------------------------------------------------

@needs_db
class TestInteractionRow:
    @pytest.fixture
    def conn(self, db_env):
        from app.core.db import get_engine

        with get_engine().connect() as c:
            yield c
            c.rollback()

    def _rows(self, conn):
        from sqlalchemy import text

        return conn.execute(text(
            "SELECT * FROM ai_interaction ORDER BY created_at DESC, id"
        )).mappings().all()

    def test_one_masked_row_is_written_per_call(self, conn, stub):
        stub(StubClient(['{"answer": "Your PAN ABCDE1234F is on file."}']))
        before = len(self._rows(conn))
        result = ask_model(
            "answer",
            {"question": "Is priya.nair@example.com with PAN ABCDE1234F covered?",
             "context": "clause", "secret_note": "do not send me"},
            Reply, FALLBACK, conn=conn,
            sources=[{"document": "Family Shield Policy Wording", "section": "Waiting period",
                      "version": "2025.2"}],
            confidence="HIGH",
        )
        rows = self._rows(conn)
        assert len(rows) == before + 1
        row = rows[0]
        assert row["module"] == "AI-B" and row["purpose"] == "answer"
        # The question is stored masked, never raw.
        assert "priya.nair@example.com" not in row["question_masked"]
        assert "ABCDE1234F" not in row["question_masked"]
        assert "[EMAIL REDACTED]" in row["question_masked"]
        # ... and so is the response.
        assert "ABCDE1234F" not in str(row["response_json"])
        # Only allow-listed fields are recorded as sent.
        assert row["request_fields"] == ["context", "question"]
        assert row["outcome"] == "ok" and row["fallback_used"] is False
        assert row["confidence"] == "HIGH" and row["sources"][0]["version"] == "2025.2"
        assert row["latency_ms"] >= 0
        assert isinstance(result, ModelResult)

    def test_a_fallback_is_recorded_as_such(self, conn, off):
        ask_model("answer", {"question": "What is covered?"}, Reply, FALLBACK, conn=conn)
        row = self._rows(conn)[0]
        assert row["outcome"] == "disabled" and row["fallback_used"] is True
        assert row["retry_count"] == 0

    def test_a_timeout_is_recorded_as_such(self, conn, stub, settings_override):
        settings_override(AI_TIMEOUT_SECONDS="0.2")
        stub(StubClient(['{"answer": "too late"}'], delay=2.0))
        ask_model("answer", {"question": "What is covered?"}, Reply, FALLBACK, conn=conn)
        row = self._rows(conn)[0]
        assert row["outcome"] == "timeout" and row["fallback_used"] is True
