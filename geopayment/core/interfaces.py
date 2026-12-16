"""Capability interfaces.

A provider implements only the protocols it really supports; callers can
check with ``isinstance(provider, SupportsRefunds)`` (all are
``runtime_checkable``). Unsupported operations simply do not exist - there is
no stub that raises at call time.
"""

from __future__ import annotations

import typing as t
from decimal import Decimal

from geopayment.core.models import CallbackEvent, Installment, Payment, Refund

__all__ = [
    "SupportsCardPayments",
    "SupportsRefunds",
    "SupportsCancellation",
    "SupportsPreAuthorization",
    "SupportsInstallments",
    "SupportsCallbacks",
]


@t.runtime_checkable
class SupportsCardPayments(t.Protocol):
    def create_payment(
        self, *, amount: Decimal, currency: str, **options: t.Any
    ) -> Payment: ...

    def get_payment(self, payment_id: str, **options: t.Any) -> Payment: ...


@t.runtime_checkable
class SupportsRefunds(t.Protocol):
    def refund_payment(
        self, payment_id: str, *, amount: Decimal | None = None, **options: t.Any
    ) -> Refund: ...


@t.runtime_checkable
class SupportsCancellation(t.Protocol):
    def cancel_payment(self, payment_id: str, **options: t.Any) -> Payment: ...


@t.runtime_checkable
class SupportsPreAuthorization(t.Protocol):
    def capture_payment(
        self, payment_id: str, *, amount: Decimal | None = None, **options: t.Any
    ) -> Payment: ...


@t.runtime_checkable
class SupportsInstallments(t.Protocol):
    def create_installment(self, **options: t.Any) -> Installment: ...

    def get_installment(self, installment_id: str, **options: t.Any) -> Installment: ...


@t.runtime_checkable
class SupportsCallbacks(t.Protocol):
    def parse_callback(
        self, body: bytes | str, headers: t.Mapping[str, str]
    ) -> CallbackEvent:
        """Verify the signature and return the event. Raises
        ``SignatureVerificationError`` on failure."""
