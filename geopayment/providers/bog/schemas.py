"""Input shapes for BOG requests.

These are typing aids only: plain ``dict`` values are still accepted at runtime
and are validated by :mod:`geopayment.providers.bog.builders`. Every key is
optional here (``total=False``) because Python 3.10 has no ``NotRequired``;
required keys are enforced at runtime. Extra keys are passed through to BOG.
"""

from __future__ import annotations

import typing as t
from decimal import Decimal

__all__ = ["BasketItem", "Buyer", "RedirectUrls"]

Amount = t.Union[Decimal, str, int, float]


class BasketItem(t.TypedDict, total=False):
    """One basket line. ``product_id``, ``quantity`` and ``unit_price`` are
    required at runtime."""

    product_id: str
    quantity: int
    unit_price: Amount
    unit_discount_price: Amount
    vat: Amount
    total_price: Amount


class Buyer(t.TypedDict, total=False):
    full_name: str
    masked_email: str
    masked_phone: str


class RedirectUrls(t.TypedDict, total=False):
    success: str
    fail: str
