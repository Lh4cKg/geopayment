"""Decimal-only money helpers."""

from __future__ import annotations

import typing as t
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from geopayment.core.exceptions import ValidationError

__all__ = [
    "to_decimal",
    "to_api_amount",
    "parse_decimal",
    "to_minor_units",
    "from_minor_units",
    "split_amount",
]

CENT = Decimal("0.01")


def parse_decimal(value: t.Any) -> Decimal | None:
    """Tolerant parse for values read from *provider responses*: ``None``,
    ``""`` and anything unparseable give ``None``. Unlike :func:`to_decimal`
    it does not validate (provider data may legitimately be 0 or negative)."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() else None


def to_decimal(amount: t.Union[int, str, Decimal, float]) -> Decimal:
    """Convert to ``Decimal`` and validate (finite, > 0, at most 2 places).

    ``float`` is accepted for backward compatibility but converted through
    ``str`` to avoid binary artefacts; prefer ``Decimal``/``str``.
    """
    if isinstance(amount, bool):
        raise ValidationError("amount must be a number, not bool")
    try:
        value = Decimal(str(amount)) if isinstance(amount, float) else Decimal(amount)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("amount is not a valid number") from None
    if not value.is_finite():
        raise ValidationError("amount must be finite")
    if value <= 0:
        raise ValidationError("amount must be greater than zero")
    if value != value.quantize(CENT, rounding=ROUND_HALF_UP):
        raise ValidationError("amount supports at most 2 decimal places")
    return value.quantize(CENT)


def to_api_amount(value: Decimal) -> float:
    """A validated ``Decimal`` as a JSON number, for APIs that take amounts as
    numbers (not strings or minor units). Validate with :func:`to_decimal`
    first; this only does the final conversion, in one documented place."""
    return float(value)


def to_minor_units(amount: t.Union[int, str, Decimal, float]) -> int:
    """``Decimal('12.34')`` -> ``1234`` (tetri / cents)."""
    return int(to_decimal(amount) * 100)


def from_minor_units(minor: t.Union[int, str, Decimal]) -> Decimal:
    """``1234`` / ``"1234"`` -> ``Decimal('12.34')``."""
    return (Decimal(str(minor)) / 100).quantize(CENT)


def split_amount(total: t.Union[int, str, Decimal, float], parts: int) -> list:
    """Split ``total`` into ``parts`` equal ``Decimal`` payments. The
    remainder (tetri) goes to the first payments, so the parts always add up
    to exactly ``total``. Useful for displaying pay-later plans."""
    if isinstance(parts, bool) or not isinstance(parts, int) or parts < 1:
        raise ValidationError("parts must be an integer >= 1")
    cents = int(to_decimal(total) * 100)
    base, extra = divmod(cents, parts)
    return [Decimal(base + (1 if i < extra else 0)) / 100 for i in range(parts)]
