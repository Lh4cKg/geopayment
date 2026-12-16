"""Mapping of TBC statuses onto the provider-neutral core statuses."""

from __future__ import annotations

import typing as t

from geopayment.core.status import InstallmentStatus, PaymentStatus

__all__ = [
    "PAYMENT_STATUS_MAP",
    "INSTALLMENT_STATUS_MAP",
    "map_payment_status",
    "map_installment_status",
]

PAYMENT_STATUS_MAP = {
    "created": PaymentStatus.CREATED,
    "processing": PaymentStatus.PENDING,
    "succeeded": PaymentStatus.SUCCEEDED,
    "failed": PaymentStatus.FAILED,
    "expired": PaymentStatus.EXPIRED,
    "waitingconfirm": PaymentStatus.AUTHORIZED,
    "cancelpaymentprocessing": PaymentStatus.PENDING,
    "paymentcompletionprocessing": PaymentStatus.PENDING,
    "returned": PaymentStatus.REFUNDED,
    "partialreturned": PaymentStatus.PARTIALLY_REFUNDED,
}

# Status ids documented at /docs/installment-get-application-status (0-13).
# 9 ("pending disbursement") is deliberately NOT mapped to CONFIRMED: the docs
# say details may need verifying with the bank before shipping; wait for 8.
INSTALLMENT_STATUS_MAP: dict[int, InstallmentStatus] = {
    0: InstallmentStatus.PENDING,  # client authentication at TBC
    1: InstallmentStatus.PENDING,  # in progress / under review
    2: InstallmentStatus.PENDING,  # approved, client has not accepted terms
    3: InstallmentStatus.EXPIRED,
    4: InstallmentStatus.CANCELLED,  # by client / installment team
    5: InstallmentStatus.APPROVED,  # waiting for MERCHANT decision
    6: InstallmentStatus.REJECTED,  # declined by TBC
    7: InstallmentStatus.CANCELLED,  # by merchant
    8: InstallmentStatus.CONFIRMED,  # disbursed
    9: InstallmentStatus.PENDING,  # pending disbursement
    10: InstallmentStatus.PENDING,  # client must re-confirm contract
    11: InstallmentStatus.PENDING,  # waiting for income documents
    12: InstallmentStatus.PENDING,  # income documents under review
    13: InstallmentStatus.REJECTED,  # income documents declined
}


def map_payment_status(value: str | None) -> PaymentStatus:
    if not value:
        return PaymentStatus.UNKNOWN
    return PAYMENT_STATUS_MAP.get(value.lower(), PaymentStatus.UNKNOWN)


def map_installment_status(status_id: t.Any) -> InstallmentStatus:
    try:
        return INSTALLMENT_STATUS_MAP.get(int(status_id), InstallmentStatus.UNKNOWN)
    except (TypeError, ValueError):
        return InstallmentStatus.UNKNOWN
