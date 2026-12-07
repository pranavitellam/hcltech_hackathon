"""Mock SMS gateway for OTPs. OTP_ADAPTER_MODE=fail simulates the provider being down.

The mock always issues MOCK_OTP_CODE so the demo is repeatable; a real adapter would
generate a random code and send it. The code is never logged.
"""

from __future__ import annotations

import logging

from app.core.config import get_settings
from app.core.masking import mask_mobile

log = logging.getLogger(__name__)


class OtpUnavailable(Exception):
    """The SMS provider could not send the code."""


class MockSmsAdapter:
    def issue_code(self) -> str:
        return get_settings().mock_otp_code

    def send_otp(self, mobile: str, code: str) -> None:  # noqa: ARG002 - code is "sent", never logged
        if get_settings().otp_adapter_mode == "fail":
            raise OtpUnavailable
        log.info("mock SMS: OTP sent to %s", mask_mobile(mobile))


def get_sms_adapter() -> MockSmsAdapter:
    return MockSmsAdapter()
