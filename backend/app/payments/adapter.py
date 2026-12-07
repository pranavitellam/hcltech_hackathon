"""Mock payment gateway. No network call is ever made: this is a sandbox that always
answers immediately, so the demo can be run offline and in tests.

PAYMENT_ADAPTER_MODE=fail makes every charge come back declined, which is how the
"payment failed, try again" journey (scenario 10) is demonstrated.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from decimal import Decimal

from app.core.config import get_settings

# The sandbox UPI handle shown on the payment page. Any other VPA is accepted too;
# nothing leaves the machine either way.
SANDBOX_VPA = "neha.kulkarni@okbank"

DECLINE_REASON = "The bank declined this payment (sandbox)."


@dataclass(frozen=True)
class ChargeResult:
    ok: bool
    gateway_ref: str | None = None
    failure_reason: str | None = None


def _ref() -> str:
    return "PAY-" + secrets.token_hex(6).upper()


def mask_payer(method: str, payer_ref: str | None) -> str | None:
    """Never store a full VPA or card number: ne***@okbank, card ****4242."""
    if not payer_ref:
        return None
    if method == "upi":
        local, _, domain = payer_ref.partition("@")
        return (local[:2] + "***@" + domain) if domain else "***"
    digits = "".join(ch for ch in payer_ref if ch.isdigit())
    return "****" + digits[-4:] if len(digits) >= 4 else "***"


def _declined() -> bool:
    return get_settings().payment_adapter_mode == "fail"


def upi(amount: Decimal, vpa: str) -> ChargeResult:
    if _declined():
        return ChargeResult(False, failure_reason=DECLINE_REASON)
    return ChargeResult(True, gateway_ref=_ref())


def card(amount: Decimal, card_ref: str | None = None) -> ChargeResult:
    if _declined():
        return ChargeResult(False, failure_reason=DECLINE_REASON)
    return ChargeResult(True, gateway_ref=_ref())


def netbanking(amount: Decimal, bank: str | None = None) -> ChargeResult:
    if _declined():
        return ChargeResult(False, failure_reason=DECLINE_REASON)
    return ChargeResult(True, gateway_ref=_ref())


def charge(method: str, amount: Decimal, payer_ref: str | None) -> ChargeResult:
    """Dispatch to the method the customer chose."""
    if method == "upi":
        return upi(amount, payer_ref or SANDBOX_VPA)
    if method == "card":
        return card(amount, payer_ref)
    return netbanking(amount, payer_ref)
