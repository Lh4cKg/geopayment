import pytest

from geopayment.core.status import InstallmentStatus, PaymentStatus
from geopayment.providers.bog.status import (
    map_installment_status,
    map_payment_status,
)


@pytest.mark.parametrize(
    "key,expected",
    [
        ("completed", PaymentStatus.SUCCEEDED),
        ("COMPLETED", PaymentStatus.SUCCEEDED),
        ("blocked", PaymentStatus.AUTHORIZED),
        ("partial_completed", PaymentStatus.SUCCEEDED),
        ("refunded_partially", PaymentStatus.PARTIALLY_REFUNDED),
        ("nonsense", PaymentStatus.UNKNOWN),
        (None, PaymentStatus.UNKNOWN),
    ],
)
def test_payment_status(key, expected):
    assert map_payment_status(key) is expected


@pytest.mark.parametrize(
    "key,reason,expected",
    [
        ("completed", None, InstallmentStatus.CONFIRMED),
        ("refunded", None, InstallmentStatus.CANCELLED),
        ("rejected", "expiration", InstallmentStatus.EXPIRED),
        ("rejected", "declined", InstallmentStatus.REJECTED),
        ("rejected", None, InstallmentStatus.REJECTED),
        (None, None, InstallmentStatus.UNKNOWN),
    ],
)
def test_installment_status(key, reason, expected):
    assert map_installment_status(key, reason) is expected
