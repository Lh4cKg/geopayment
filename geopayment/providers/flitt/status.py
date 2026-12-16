"""Mapping of Flitt order/reversal statuses onto core statuses."""

from __future__ import annotations

import typing as t

from geopayment.core.money import parse_decimal
from geopayment.core.status import InstallmentStatus, PaymentStatus

__all__ = [
    "PAYMENT_STATUS",
    "INSTALLMENT_STATUS",
    "REVERSE_STATUS",
    "map_payment_status",
    "map_installment_status",
    "map_reverse_status",
]

PAYMENT_STATUS = {
    "created": PaymentStatus.PENDING,
    "processing": PaymentStatus.PENDING,
    "approved": PaymentStatus.SUCCEEDED,
    "declined": PaymentStatus.FAILED,
    "expired": PaymentStatus.EXPIRED,
    "reversed": PaymentStatus.REFUNDED,
}
INSTALLMENT_STATUS = {
    "created": InstallmentStatus.PENDING,
    "processing": InstallmentStatus.PENDING,
    "approved": InstallmentStatus.CONFIRMED,
    "declined": InstallmentStatus.REJECTED,
    "expired": InstallmentStatus.EXPIRED,
    "reversed": InstallmentStatus.CANCELLED,
}
REVERSE_STATUS = {
    "approved": PaymentStatus.REFUNDED,
    "declined": PaymentStatus.FAILED,
    "processing": PaymentStatus.PENDING,
    "created": PaymentStatus.PENDING,
}


def map_payment_status(
    order_status: t.Any, data: t.Mapping[str, t.Any] | None = None
) -> PaymentStatus:
    status = PAYMENT_STATUS.get(str(order_status).lower(), PaymentStatus.UNKNOWN)
    # `reversal_amount` is the total of all reversals; a still-"approved"
    # order with a positive reversal total is partially refunded.
    if status is PaymentStatus.SUCCEEDED and data:
        if (parse_decimal(data.get("reversal_amount")) or 0) > 0:
            return PaymentStatus.PARTIALLY_REFUNDED
    return status


def map_installment_status(order_status: t.Any) -> InstallmentStatus:
    return INSTALLMENT_STATUS.get(str(order_status).lower(), InstallmentStatus.UNKNOWN)


def map_reverse_status(reverse_status: t.Any) -> PaymentStatus:
    return REVERSE_STATUS.get(str(reverse_status).lower(), PaymentStatus.UNKNOWN)
