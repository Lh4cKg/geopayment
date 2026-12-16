"""Flitt signature scheme.

https://docs.flitt.com/api/building-signature/

``signature = sha1("|".join([secret] + values))`` (lower-case hex) where
``values`` are the parameter values sorted by *parameter name*, with
``signature`` (and, for responses, ``response_signature_string``) removed
and absent/empty (``None`` / ``''``) parameters omitted. ``0`` is kept.

SHA-1 is Flitt's mandated algorithm - it is not our choice and cannot be
upgraded unilaterally.

The docs do not describe nested objects (values that Flitt wants as
structures are documented as JSON/base64 *strings*, e.g. ``additional_info``,
``reservation_data``). Rather than guess, nested values and booleans are
rejected: serialise them to a string first.
"""

from __future__ import annotations

import hashlib
import typing as t

from geopayment.core.callbacks import constant_time_equals
from geopayment.core.exceptions import SignatureVerificationError, ValidationError

__all__ = ["signature_string", "sign", "verify"]

EXCLUDED_FIELDS = ("signature", "response_signature_string")


def stringify(key: str, value: t.Any) -> str:
    if isinstance(value, bool) or isinstance(value, (dict, list, tuple, set)):
        raise ValidationError(
            f"parameter {key!r} cannot be signed: pass a scalar "
            "(serialise structures to a string first)"
        )
    return str(value)


def signature_string(secret_key: str, params: t.Mapping[str, t.Any]) -> str:
    """The exact string that is hashed (contains the secret - never log it)."""
    parts = [secret_key]
    for key in sorted(params):
        if key in EXCLUDED_FIELDS:
            continue
        value = params[key]
        if value is None or value == "":
            continue
        parts.append(stringify(key, value))
    return "|".join(parts)


def sign(secret_key: str, params: t.Mapping[str, t.Any]) -> str:
    return hashlib.sha1(
        signature_string(secret_key, params).encode("utf-8")
    ).hexdigest()


def verify(secret_key: str, params: t.Mapping[str, t.Any]) -> None:
    """Raise :class:`SignatureVerificationError` unless ``params['signature']``
    matches. Constant-time comparison; no key material in the message."""
    received = params.get("signature")
    if not isinstance(received, str) or not received:
        raise SignatureVerificationError("missing signature")
    try:
        expected = sign(secret_key, params)
    except ValidationError:
        raise SignatureVerificationError(
            "payload cannot be verified (non-scalar value)"
        ) from None
    if not constant_time_equals(received.lower(), expected):
        raise SignatureVerificationError("invalid signature")
