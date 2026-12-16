"""Pure parameter builders and response mappers for Flitt.

Amounts go to Flitt as integer minor units (``core.money.to_minor_units``).
Nothing here signs or sends anything; see :mod:`.transport`.
"""

from __future__ import annotations

import typing as t
import uuid
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.exceptions import APIError, ValidationError
from geopayment.core.models import Installment, Payment, Refund
from geopayment.core.money import (
    from_minor_units,
    parse_decimal,
    to_decimal,
    to_minor_units,
)
from geopayment.core.status import InstallmentStatus, PaymentStatus
from geopayment.providers.flitt.constants import (
    INSTALLMENT_BANKS,
    INSTALLMENT_MIN_AMOUNT,
    ORDER_ID_MAX,
    RESERVED_PARAMS,
)
from geopayment.providers.flitt.status import (
    map_installment_status,
    map_payment_status,
    map_reverse_status,
)

__all__ = [
    "minor_to_decimal",
    "order_id_param",
    "resolve_reverse_id",
    "build_checkout_params",
    "build_status_params",
    "build_capture_params",
    "build_reverse_params",
    "build_recurring_params",
    "check_installment_request",
    "is_installment_available",
    "payment_from_response",
    "payment_from_checkout",
    "payment_from_capture",
    "refund_from_reverse",
    "installment_from_checkout",
    "installment_from_payment",
]


def minor_to_decimal(value: t.Any) -> Decimal | None:
    """Flitt amounts are integer minor units (``"1000"`` -> ``10.00``)."""
    minor = parse_decimal(value)
    return None if minor is None else from_minor_units(minor)


def order_id_param(order_id: t.Any) -> str:
    return validation.text(order_id, "order_id", ORDER_ID_MAX)


def resolve_reverse_id(reverse_id: str | None) -> str:
    """Flitt's idempotency key for reversals: the caller's, or a fresh one."""
    return reverse_id or str(uuid.uuid4())


# -- request parameters -----------------------------------------------------


def build_checkout_params(
    *,
    amount: Decimal | str | int,
    currency: str,
    order_id: str,
    order_desc: str,
    callback_url: str | None = None,
    response_url: str | None = None,
    cancel_url: str | None = None,
    pre_auth: bool = False,
    save_card: bool = False,
    lifetime: int | None = None,
    lang: str | None = None,
    merchant_data: str | None = None,
    sender_email: str | None = None,
    payment_systems: str | None = None,
    payment_method: str | None = None,
    extra: t.Mapping[str, str | int] | None = None,
) -> dict[str, t.Any]:
    """Parameters for ``/api/checkout/url`` (``None`` values are dropped
    later, when the request is signed)."""
    params: dict[str, t.Any] = {
        "order_id": order_id_param(order_id),
        "order_desc": order_desc,
        "amount": to_minor_units(amount),
        "currency": validation.currency(currency),
        "server_callback_url": callback_url,
        "response_url": response_url,
        "cancel_url": cancel_url,
        "lifetime": lifetime,
        "lang": lang,
        "merchant_data": merchant_data,
        "sender_email": sender_email,
        "payment_systems": payment_systems,
        "payment_method": payment_method,
        "preauth": "Y" if pre_auth else None,
        "required_rectoken": "Y" if save_card else None,
    }
    if not order_desc:
        raise ValidationError("order_desc is required")
    for key, value in (extra or {}).items():
        if key in params or key in RESERVED_PARAMS:
            raise ValidationError(f"extra cannot set {key!r}")
        params[key] = value
    return params


def build_status_params(order_id: str) -> dict[str, t.Any]:
    return {"order_id": order_id_param(order_id)}


def build_capture_params(
    order_id: str, currency: str, amount: Decimal | str | int
) -> dict[str, t.Any]:
    return {
        "order_id": order_id_param(order_id),
        "currency": validation.currency(currency),
        "amount": to_minor_units(amount),
    }


def build_reverse_params(
    order_id: str, reverse_id: str, currency: str, amount: Decimal
) -> dict[str, t.Any]:
    return {
        "order_id": order_id_param(order_id),
        "reverse_id": reverse_id,
        "currency": validation.currency(currency),
        "amount": to_minor_units(amount),
    }


def build_recurring_params(
    *,
    rectoken: str,
    amount: Decimal | str | int,
    order_id: str,
    order_desc: str,
    currency: str = "GEL",
) -> dict[str, t.Any]:
    if not isinstance(rectoken, str) or not rectoken:
        raise ValidationError("rectoken is required")
    return {
        "order_id": order_id_param(order_id),
        "order_desc": order_desc,
        "amount": to_minor_units(amount),
        "currency": validation.currency(currency),
        "rectoken": rectoken,
    }


# -- installments -----------------------------------------------------------


def is_installment_available(
    amount: Decimal | str | int, currency: str = "GEL"
) -> bool:
    """Flitt documents a 50 GEL minimum for installments."""
    return currency.upper() == "GEL" and to_decimal(amount) >= INSTALLMENT_MIN_AMOUNT


def check_installment_request(
    bank: str, amount: Decimal | str | int, currency: str = "GEL"
) -> None:
    if bank not in INSTALLMENT_BANKS:
        raise ValidationError(
            'Flitt installments support only bank="tbc" (or "x" in test '
            "mode); BOG and Credo are not available through Flitt"
        )
    if not is_installment_available(amount, currency):
        raise ValidationError(
            f"Flitt installments need at least {INSTALLMENT_MIN_AMOUNT} GEL"
        )


# -- response mappers -------------------------------------------------------


def payment_from_response(
    data: dict[str, t.Any], order_id: str | None = None
) -> Payment:
    status = data.get("order_status")
    return Payment(
        id=data.get("order_id") or order_id,
        status=map_payment_status(status, data),
        amount=minor_to_decimal(data.get("amount")),
        currency=data.get("currency"),
        provider_status=None if status is None else str(status),
        raw=data,
    )


def payment_from_checkout(
    data: dict[str, t.Any],
    *,
    order_id: str,
    amount: Decimal | str | int,
    currency: str,
) -> Payment:
    url = data.get("checkout_url")
    if not url:
        raise APIError("Flitt response had no checkout_url")
    pid = data.get("payment_id")
    return Payment(
        id=order_id,
        status=PaymentStatus.CREATED,
        amount=to_decimal(amount),
        currency=currency,
        checkout_url=url,
        provider_status=None,
        raw={**data, "payment_id": None if pid is None else str(pid)},
    )


def payment_from_capture(
    data: dict[str, t.Any],
    *,
    order_id: str,
    amount: Decimal | str | int,
    currency: str,
) -> Payment:
    status = data.get("capture_status")
    return Payment(
        id=order_id,
        status=(
            PaymentStatus.SUCCEEDED if status == "captured" else PaymentStatus.UNKNOWN
        ),
        amount=to_decimal(amount),
        currency=currency.upper(),
        provider_status=None if status is None else str(status),
        raw=data,
    )


def refund_from_reverse(
    data: dict[str, t.Any], *, order_id: str, reverse_id: str, amount: Decimal
) -> Refund:
    status = data.get("reverse_status")
    return Refund(
        id=data.get("reverse_id") or reverse_id,
        payment_id=order_id,
        amount=minor_to_decimal(data.get("reversal_amount")) or amount,
        status=map_reverse_status(status),
        provider_status=None if status is None else str(status),
        raw=data,
    )


def installment_from_checkout(pay: Payment) -> Installment:
    return Installment(
        id=pay.id,
        status=InstallmentStatus.CREATED,
        amount=pay.amount,
        checkout_url=pay.checkout_url,
        raw=pay.raw,
    )


def installment_from_payment(pay: Payment) -> Installment:
    return Installment(
        id=pay.id,
        status=map_installment_status(pay.provider_status),
        amount=pay.amount,
        provider_status=pay.provider_status,
        raw=pay.raw,
    )
