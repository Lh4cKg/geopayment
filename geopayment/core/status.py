from __future__ import annotations

import enum

__all__ = ["PaymentStatus", "InstallmentStatus"]


class PaymentStatus(str, enum.Enum):
    """Provider-independent payment status.

    Providers map their own states onto these; the raw provider status is
    always kept on the result model (``provider_status``).
    """

    CREATED = "created"
    PENDING = "pending"
    AUTHORIZED = "authorized"  # pre-authorised, funds held, not captured
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"
    PARTIALLY_REFUNDED = "partially_refunded"
    EXPIRED = "expired"
    UNKNOWN = "unknown"  # unmapped provider status - never "success"

    @property
    def is_final(self) -> bool:
        return self in FINAL_PAYMENT


class InstallmentStatus(str, enum.Enum):
    CREATED = "created"
    PENDING = "pending"  # customer is applying / bank is reviewing
    APPROVED = "approved"  # approved by the bank, awaiting merchant
    CONFIRMED = "confirmed"  # merchant confirmed - final success
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    FAILED = "failed"
    UNKNOWN = "unknown"

    @property
    def is_final(self) -> bool:
        return self in FINAL_INSTALLMENT


FINAL_PAYMENT = frozenset(
    {
        PaymentStatus.SUCCEEDED,
        PaymentStatus.FAILED,
        PaymentStatus.CANCELLED,
        PaymentStatus.REFUNDED,
        PaymentStatus.EXPIRED,
    }
)
FINAL_INSTALLMENT = frozenset(
    {
        InstallmentStatus.CONFIRMED,
        InstallmentStatus.REJECTED,
        InstallmentStatus.CANCELLED,
        InstallmentStatus.EXPIRED,
        InstallmentStatus.FAILED,
    }
)
