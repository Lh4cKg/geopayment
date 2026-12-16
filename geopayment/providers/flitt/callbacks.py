"""Flitt callback verification and parsing.

The signature travels **inside** the payload, so verification needs only the
merchant's ``secret_key`` and ``merchant_id``: no client and no HTTP.
"""

from __future__ import annotations

import json
import typing as t
from decimal import Decimal
from urllib.parse import parse_qsl

from geopayment.core.exceptions import SignatureVerificationError, ValidationError
from geopayment.core.models import CallbackEvent, Payment
from geopayment.core.security import check_expected
from geopayment.core.status import PaymentStatus
from geopayment.providers.flitt import signature as sig
from geopayment.providers.flitt.builders import payment_from_response

__all__ = [
    "PROVIDER",
    "decode_callback_body",
    "parse_callback",
    "payment_from_callback",
    "check_paid_amount",
]

PROVIDER = "flitt"
_EVENT_ID_FIELDS = (
    "order_id",
    "order_status",
    "tran_type",
    "reversal_amount",
    "payment_id",
)


def decode_callback_body(body: bytes | str) -> dict[str, t.Any]:
    """JSON (default) or form-encoded body -> dict (unwrapping ``response``)."""
    text = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        data = (
            dict(parse_qsl(text, keep_blank_values=True))
            if isinstance(text, str) and "=" in text
            else None
        )
    if not isinstance(data, dict):
        raise ValidationError("callback body is not a JSON/form object")
    if isinstance(data.get("response"), dict):  # tolerate wrapped form
        data = data["response"]
    return data


def parse_callback(
    body: bytes | str, *, secret_key: str, merchant_id: int | str
) -> CallbackEvent:
    """Verify the Flitt signature carried **inside** the payload and
    return the event. Accepts JSON (default) or form-encoded bodies."""
    data = decode_callback_body(body)
    sig.verify(secret_key, data)
    if str(data.get("merchant_id")) != str(merchant_id):
        raise SignatureVerificationError("callback merchant_id mismatch")
    order_id = data.get("order_id")
    if not isinstance(order_id, str) or not order_id:
        raise ValidationError("callback has no order_id")
    event_id = ":".join(str(data.get(k) or "") for k in _EVENT_ID_FIELDS)
    return CallbackEvent(
        provider=PROVIDER,
        event_id=f"{PROVIDER}:{event_id}",
        resource_id=order_id,
        payload=data,
    )


def payment_from_callback(event: CallbackEvent) -> Payment:
    """Payment built from the (signature-verified) callback payload alone."""
    return payment_from_response(event.payload, event.resource_id)


def check_paid_amount(
    payment: Payment,
    expected_amount: Decimal | str | int | None,
    expected_currency: str | None,
) -> None:
    """For successful payments, compare amount/currency with expectations."""
    if payment.status is PaymentStatus.SUCCEEDED:
        check_expected(
            payment.amount, payment.currency, expected_amount, expected_currency
        )
