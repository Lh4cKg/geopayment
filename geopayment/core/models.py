"""Common, provider-independent result models.

Every model keeps the decoded provider payload in ``raw`` so provider
specific fields are never hidden.
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from decimal import Decimal

from geopayment.core.status import InstallmentStatus, PaymentStatus

__all__ = ["Payment", "Refund", "Installment", "CallbackEvent"]


@dataclass
class Payment:
    id: str | None = None
    status: PaymentStatus = PaymentStatus.UNKNOWN
    amount: Decimal | None = None
    currency: str | None = None
    checkout_url: str | None = None  # redirect the customer here
    provider_status: str | None = None
    raw: t.Any = field(default=None, repr=False)


@dataclass
class Refund:
    id: str | None = None
    payment_id: str | None = None
    amount: Decimal | None = None
    status: PaymentStatus = PaymentStatus.UNKNOWN
    provider_status: str | None = None
    raw: t.Any = field(default=None, repr=False)


@dataclass
class Installment:
    id: str | None = None
    status: InstallmentStatus = InstallmentStatus.UNKNOWN
    amount: Decimal | None = None
    checkout_url: str | None = None
    provider_status: str | None = None
    raw: t.Any = field(default=None, repr=False)


@dataclass
class CallbackEvent:
    """A *verified* callback. Treat it as a hint: confirm the final state
    with ``get_payment``/``get_installment`` before fulfilling an order."""

    provider: str
    event_id: str  # stable id used for duplicate detection
    resource_id: str | None
    payload: t.Any = field(default=None, repr=False)
