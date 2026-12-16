"""Mapping of BOG order statuses onto the provider-neutral core statuses."""

from __future__ import annotations

from geopayment.core.status import InstallmentStatus, PaymentStatus

__all__ = [
    "PAYMENT_STATUS",
    "INSTALLMENT_STATUS",
    "map_payment_status",
    "map_installment_status",
]

PAYMENT_STATUS = {
    "created": PaymentStatus.CREATED,
    "processing": PaymentStatus.PENDING,
    "completed": PaymentStatus.SUCCEEDED,
    "rejected": PaymentStatus.FAILED,
    "refund_requested": PaymentStatus.PENDING,
    "refunded": PaymentStatus.REFUNDED,
    "refunded_partially": PaymentStatus.PARTIALLY_REFUNDED,
    "auth_requested": PaymentStatus.PENDING,
    "blocked": PaymentStatus.AUTHORIZED,
    # pre-auth partially confirmed: part of the funds were captured; compare
    # ``raw['purchase_units']['transfer_amount']`` with what you expect.
    "partial_completed": PaymentStatus.SUCCEEDED,
}

# ``rejected`` is resolved separately: it depends on ``reject_reason``.
INSTALLMENT_STATUS = {
    "created": InstallmentStatus.CREATED,
    "processing": InstallmentStatus.PENDING,
    "completed": InstallmentStatus.CONFIRMED,
    "refund_requested": InstallmentStatus.PENDING,
    "refunded": InstallmentStatus.CANCELLED,
    "refunded_partially": InstallmentStatus.CONFIRMED,
}


def map_payment_status(key: str | None) -> PaymentStatus:
    return PAYMENT_STATUS.get((key or "").lower(), PaymentStatus.UNKNOWN)


def map_installment_status(
    key: str | None, reject_reason: str | None = None
) -> InstallmentStatus:
    key = (key or "").lower()
    if key == "rejected":
        return (
            InstallmentStatus.EXPIRED
            if reject_reason == "expiration"
            else InstallmentStatus.REJECTED
        )
    return INSTALLMENT_STATUS.get(key, InstallmentStatus.UNKNOWN)
