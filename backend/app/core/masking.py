"""Masking for logs, audit rows and anything shown to someone other than the owner."""

from __future__ import annotations

import re

_MOBILE = re.compile(r"^(?:\+?91)?([6-9]\d{9})$")


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return (local[:1] + "***@" + domain) if domain else "***"


def mask_mobile(mobile: str) -> str:
    digits = re.sub(r"\D", "", mobile)
    return "******" + digits[-4:] if len(digits) >= 4 else "***"


def mask_identifier(identifier: str) -> str:
    """Sign-in identifier (email or mobile) as it may appear in the audit log."""
    identifier = identifier.strip()
    if "@" in identifier:
        return mask_email(identifier)
    if _MOBILE.match(re.sub(r"[\s-]", "", identifier)):
        return mask_mobile(identifier)
    return "***"
