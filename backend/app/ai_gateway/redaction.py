"""PII redaction, applied to everything that leaves the app and everything that comes
back from a model.

The order below matters: e-mail addresses first (they contain digits that would
otherwise look like a mobile number), then PAN, then Aadhaar (12 digits) before the
Indian mobile (10 digits), so a 12-digit run is never split into a "mobile".
"""

from __future__ import annotations

import re
from typing import Any

PAN = re.compile(r"\b[A-Za-z]{5}[0-9]{4}[A-Za-z]\b")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9.-]+\b")
AADHAAR = re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b")
MOBILE = re.compile(r"(?:\+?91[ -]?)?\b[6-9]\d{9}\b")

_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("email", EMAIL, "[EMAIL REDACTED]"),
    ("pan", PAN, "[PAN REDACTED]"),
    ("aadhaar", AADHAAR, "[AADHAAR REDACTED]"),
    ("mobile", MOBILE, "[MOBILE REDACTED]"),
)


def redact(text: str) -> str:
    """Replace every PAN, e-mail, Aadhaar and Indian mobile number with a marker."""
    if not text:
        return text
    for _, pattern, marker in _RULES:
        text = pattern.sub(marker, text)
    return text


def found_types(text: str) -> set[str]:
    """Which kinds of PII the text holds (used by tests and by the audit detail)."""
    kinds: set[str] = set()
    remaining = text or ""
    for name, pattern, marker in _RULES:
        if pattern.search(remaining):
            kinds.add(name)
        remaining = pattern.sub(marker, remaining)
    return kinds


def redact_value(value: Any) -> Any:
    """Recursively redact strings inside dicts, lists and tuples."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(v) for v in value]
    return value
