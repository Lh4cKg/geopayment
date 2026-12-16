"""TBC payment callback parsing (no client or HTTP needed)."""

from __future__ import annotations

import json
import typing as t

from geopayment.core import validation
from geopayment.core.exceptions import ValidationError
from geopayment.core.models import CallbackEvent

__all__ = ["PROVIDER", "parse_callback"]

PROVIDER = "tbc"


def parse_callback(body: bytes | str) -> CallbackEvent:
    """Parse a callback body (``{"PaymentId": "..."}``).

    TBC documents no callback signature: the body carries only the id and is
    **not** proof of payment. Never act on it directly: fetch the payment
    with the client's ``get_payment`` (or use its ``handle_callback``).
    """
    try:
        data: t.Any = json.loads(body)
    except (TypeError, ValueError):
        raise ValidationError("callback body is not valid JSON") from None
    pid = data.get("PaymentId") if isinstance(data, dict) else None
    if not isinstance(pid, str) or not pid:
        raise ValidationError("callback has no PaymentId")
    validation.identifier(pid)
    return CallbackEvent(
        provider=PROVIDER, event_id=f"{PROVIDER}:{pid}", resource_id=pid, payload=data
    )
