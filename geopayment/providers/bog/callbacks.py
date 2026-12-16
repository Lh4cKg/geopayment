"""BOG callback verification and parsing.

These functions need no client, credentials or HTTP: a webhook handler can
call them directly (``verify_with_api=False`` flow).
"""

from __future__ import annotations

import json
import typing as t
from decimal import Decimal

from geopayment.core.exceptions import ValidationError
from geopayment.core.models import CallbackEvent, Payment
from geopayment.core.money import parse_decimal
from geopayment.core.security import check_expected
from geopayment.core.status import PaymentStatus
from geopayment.providers.bog.signature import (
    get_header,
    verify_callback_signature,
)
from geopayment.providers.bog.status import map_payment_status

__all__ = [
    "PROVIDER",
    "parse_callback",
    "payment_from_callback",
    "check_paid_amount",
]

PROVIDER = "bog"


def parse_callback(
    body: bytes | str,
    headers: t.Mapping[str, str] | None = None,
    *,
    public_key: str | None = None,
) -> CallbackEvent:
    """Verify ``Callback-Signature`` over the **raw** body, then parse.

    Pass the body bytes exactly as received (before any JSON parsing).
    Raises ``SignatureVerificationError`` on a missing/invalid signature.
    ``public_key`` overrides BOG's published key (only if BOG rotates it).
    """
    verify_callback_signature(
        body, get_header(headers, "Callback-Signature"), public_key
    )
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        raise ValidationError("callback body is not valid JSON") from None
    inner = data.get("body") if isinstance(data, dict) else None
    if not isinstance(inner, dict):
        raise ValidationError("callback has no body.order_id")
    order_id = inner.get("order_id")
    if not isinstance(order_id, str) or not order_id:
        raise ValidationError("callback has no body.order_id")
    key = (inner.get("order_status") or {}).get("key")
    actions = inner.get("actions") or []
    last = (
        actions[-1].get("action_id")
        if actions and isinstance(actions[-1], dict)
        else None
    )
    return CallbackEvent(
        provider=PROVIDER,
        event_id=f"{PROVIDER}:{order_id}:{key}:{last}",
        resource_id=order_id,
        payload=data,
    )


def payment_from_callback(event: CallbackEvent) -> Payment:
    """Build a :class:`Payment` from the callback payload alone (not
    authoritative: prefer re-fetching the order from the API)."""
    inner = event.payload["body"]
    key = (inner.get("order_status") or {}).get("key")
    return Payment(
        id=event.resource_id,
        status=map_payment_status(key),
        provider_status=key,
        raw=inner,
    )


def check_paid_amount(
    payment: Payment,
    expected_amount: Decimal | str | int | None,
    expected_currency: str | None,
) -> None:
    """For successful payments, compare what was actually transferred with
    what the caller expects. No-op unless an expectation is given."""
    if payment.status is not PaymentStatus.SUCCEEDED or (
        expected_amount is None and expected_currency is None
    ):
        return
    units = (payment.raw or {}).get("purchase_units") or {}
    # money actually transferred, not just requested
    paid = parse_decimal(units.get("transfer_amount"))
    check_expected(
        paid,
        units.get("currency_code") or payment.currency,
        expected_amount,
        expected_currency,
    )
