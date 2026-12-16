"""Flitt endpoint and the vocabulary accepted by its API."""

from __future__ import annotations

import typing as t
from decimal import Decimal

__all__ = [
    "BASE_URL",
    "VERSION",
    "ORDER_ID_MAX",
    "InstallmentBank",
    "INSTALLMENT_BANKS",
    "INSTALLMENT_MIN_AMOUNT",
    "RESERVED_PARAMS",
]

BASE_URL = "https://pay.flitt.com"
VERSION = "1.0.1"
ORDER_ID_MAX = 1024  # documented length of order_id

# Flitt documents only TBC; 'x' is a demo bank for testing.
InstallmentBank = t.Literal["tbc", "x"]
INSTALLMENT_BANKS = t.get_args(InstallmentBank)
INSTALLMENT_MIN_AMOUNT = Decimal("50")  # GEL, documented by Flitt

# Parameters ``extra`` may never set (set by the SDK or security-relevant).
RESERVED_PARAMS = frozenset({"merchant_id", "signature", "version", "rectoken"})
