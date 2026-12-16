"""Input shapes for TBC requests.

Typing aids only: plain ``dict`` values are still accepted at runtime and are
validated by :mod:`geopayment.providers.tbc.builders`.
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from decimal import Decimal

__all__ = ["TBCInstallmentProduct", "InstallmentProductDict"]


@dataclass
class TBCInstallmentProduct:
    price: Decimal | str | int
    quantity: int = 1
    name: str | None = None


class InstallmentProductDict(t.TypedDict, total=False):
    """Dict form of :class:`TBCInstallmentProduct` (``price`` is required)."""

    price: t.Union[Decimal, str, int]
    quantity: int
    name: str
