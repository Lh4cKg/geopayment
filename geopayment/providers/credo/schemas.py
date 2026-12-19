"""Value types of the Credo Widget API."""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from geopayment.core.exceptions import ValidationError

__all__ = ["CredoWidgetProduct", "CredoWidgetOrder", "CredoSignedOrder"]


@dataclass(frozen=True)
class CredoWidgetProduct:
    id: str
    title: str
    amount: int  # quantity
    price: int  # unit price in tetri
    type: int = 0

    @classmethod
    def from_line(
        cls,
        product_id: t.Any,
        title: str,
        quantity: int,
        line_total: Decimal | str | int,
    ) -> "CredoWidgetProduct":
        """Build from a cart line whose *total* (after discounts) is
        authoritative. If the total does not split into whole-tetri unit
        prices, the line is sent as one item so the sum stays exact."""
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValidationError("quantity must be an integer >= 1")
        total = int(
            (Decimal(str(line_total)) * 100).quantize(
                Decimal(1), rounding=ROUND_HALF_UP
            )
        )
        if total <= 0:
            raise ValidationError("line total must be positive")
        if total % quantity == 0:
            return cls(str(product_id), title, quantity, total // quantity)
        return cls(str(product_id), f"{title} x{quantity}", 1, total)


@dataclass
class CredoWidgetOrder:
    url: str  # redirect the customer here
    order_code: str
    status: int | None = None
    message: str | None = None


@dataclass(frozen=True)
class CredoSignedOrder:
    """A signed order for the customer's browser to post to Credo
    (``<form action=url method=post><input type=hidden name=field value=value>``).
    ``value`` is JSON with personal data: HTML-escape it, never log it."""

    url: str
    field: str
    value: str
    order_code: str

    def __repr__(self) -> str:
        return f"CredoSignedOrder(url={self.url!r}, order_code={self.order_code!r})"
