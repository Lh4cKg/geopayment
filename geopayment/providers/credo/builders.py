"""Pure request builders and response parsers for Credo.

No HTTP happens here, so everything can be unit tested without mocking
:class:`geopayment.core.http.HTTPClient`.
"""

from __future__ import annotations

import hashlib
import time
import typing as t
from dataclasses import asdict
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.exceptions import APIError, ValidationError
from geopayment.core.models import Installment
from geopayment.core.money import parse_decimal, to_api_amount, to_decimal
from geopayment.core.security import is_safe_redirect_url
from geopayment.core.status import InstallmentStatus
from geopayment.providers.credo.constants import (
    ALLOWED_REDIRECT_DOMAINS,
    OTP_MAX_DIGITS,
)
from geopayment.providers.credo.schemas import CredoWidgetOrder, CredoWidgetProduct

__all__ = [
    "unwrap_body",
    "build_order_body",
    "installment_from_order",
    "build_schedule_params",
    "build_otp_send_body",
    "parse_otp_code",
    "build_otp_confirm_body",
    "build_order_status_params",
    "installment_from_status",
    "compute_check",
    "resolve_order_code",
    "build_widget_payload",
    "order_from_widget_response",
]


# -- installment API --------------------------------------------------------


def unwrap_body(
    body: t.Any, status_code: int | None
) -> tuple[dict[str, t.Any], dict[str, t.Any]]:
    """``(whole body, body["data"])`` of a Credo response."""
    if not isinstance(body, dict):
        raise APIError("Credo response was not a JSON object", status_code=status_code)
    data = body.get("data")
    return body, data if isinstance(data, dict) else {}


def build_order_body(
    *,
    shop_id: int,
    order_code: str,
    personal_number: str,
    products_name: str,
    total_price: Decimal | str | int,
    lang: str,
    sub_merchant_id: int | None = None,
    merchant_branch_id: str | None = None,
    merchant_qr_code: str | None = None,
) -> tuple[dict[str, t.Any], Decimal]:
    """``(body, price)`` for ``POST .../order``."""
    if not order_code or not products_name or not personal_number:
        raise ValidationError(
            "order_code, personal_number and products_name are required"
        )
    price = to_decimal(total_price)
    body: dict[str, t.Any] = {
        "shopId": shop_id,
        "orderCode": str(order_code),
        "personalNumber": str(personal_number),
        "productsName": products_name,
        "totalPrice": to_api_amount(price),
        "lang": lang,
    }
    if sub_merchant_id is not None:
        body["subMerchantId"] = sub_merchant_id
    if merchant_branch_id:
        body["merchantBranchId"] = merchant_branch_id
    if merchant_qr_code:
        body["merchantQrCode"] = merchant_qr_code
    return body, price


def installment_from_order(
    raw: dict[str, t.Any],
    data: dict[str, t.Any],
    price: Decimal,
    status_code: int | None = None,
) -> Installment:
    order_id = data.get("orderId")
    if not order_id:
        # 200 without an orderId: prerequisites failed (see message/errorCode)
        raise APIError(
            "Credo did not create an application"
            + (f" ({raw.get('errorCode')})" if raw.get("errorCode") else ""),
            status_code=status_code,
            code=raw.get("errorCode"),
            body={
                k: raw.get(k)
                for k in ("message", "errorCode", "state", "externalState")
            },
        )
    return Installment(
        id=str(order_id), status=InstallmentStatus.CREATED, amount=price, raw=raw
    )


def build_schedule_params(
    order_id: str, installment_period: int, lang: str
) -> dict[str, t.Any]:
    if not isinstance(installment_period, int) or installment_period < 1:
        raise ValidationError("installment_period must be a positive int")
    return {
        "OrderId": validation.parse_uuid(order_id, "order_id"),
        "InstallmentPeriod": installment_period,
        "Lang": lang,
    }


def build_otp_send_body(order_id: str, lang: str) -> dict[str, t.Any]:
    return {"orderId": validation.parse_uuid(order_id, "order_id"), "lang": lang}


def parse_otp_code(otp_code: int | str) -> int:
    code = str(otp_code)
    if not code.isdigit() or len(code) > OTP_MAX_DIGITS:
        raise ValidationError("otp_code must be numeric")
    return int(code)


def build_otp_confirm_body(
    order_id: str, otp_code: int | str, lang: str
) -> dict[str, t.Any]:
    code = parse_otp_code(otp_code)
    return {
        "orderId": validation.parse_uuid(order_id, "order_id"),
        "otpCode": code,
        "lang": lang,
    }


def build_order_status_params(
    order_code: str, lang: str, shop_id: int
) -> dict[str, t.Any]:
    if not order_code:
        raise ValidationError("order_code is required")
    return {"OrderCode": str(order_code), "Lang": lang, "ShopId": shop_id}


def installment_from_status(
    order_code: str, raw: dict[str, t.Any], data: dict[str, t.Any]
) -> Installment:
    """``status`` stays ``UNKNOWN``: the docs do not define
    ``applicationStatus``; callers read ``provider_status``."""
    app = data.get("application") or {}
    status = data.get("applicationStatus")
    return Installment(
        id=str(order_code),
        status=InstallmentStatus.UNKNOWN,
        amount=parse_decimal(app.get("installmentAmount")),
        provider_status=None if status is None else str(status),
        raw=raw,
    )


# -- widget API -------------------------------------------------------------


def compute_check(products: t.Sequence[CredoWidgetProduct], password: str) -> str:
    """``MD5(id+title+amount+price+type [per product] + password)``.
    MD5 is Credo's mandated scheme, not our choice."""
    data = "".join(f"{p.id}{p.title}{p.amount}{p.price}{p.type}" for p in products)
    return hashlib.md5((data + password).encode("utf-8")).hexdigest()


def resolve_order_code(order_code: str | None) -> str:
    """The caller's order code, or the current unix time."""
    return str(order_code or int(time.time()))


def build_widget_payload(
    *,
    merchant_id: str,
    password: str,
    products: t.Sequence[CredoWidgetProduct],
    order_code: str,
) -> dict[str, t.Any]:
    if not products:
        raise ValidationError("products must not be empty")
    return {
        "merchantId": merchant_id,
        "orderCode": order_code,
        "products": [asdict(p) for p in products],
        "check": compute_check(products, password),
    }


def build_browser_payload(
    *,
    merchant_id: str,
    password: str,
    products: t.Sequence[CredoWidgetProduct],
    order_code: str,
    installment_length: int,
    client_full_name: str,
    mobile: str,
    email: str,
    fact_address: str,
) -> dict[str, t.Any]:
    if isinstance(installment_length, bool) or not (
        isinstance(installment_length, int) and installment_length >= 1
    ):
        raise ValidationError("installment_length must be an integer >= 1")
    return {
        **build_widget_payload(
            merchant_id=merchant_id,
            password=password,
            products=products,
            order_code=order_code,
        ),
        "installmentLength": installment_length,
        "clientFullName": client_full_name,
        "mobile": mobile,
        "email": email,
        "factAddress": fact_address,
    }


def order_from_widget_response(
    body: t.Any, status_code: int | None, order_code: str
) -> CredoWidgetOrder:
    data = body.get("data") if isinstance(body, dict) else None
    url = data.get("URL") if isinstance(data, dict) else None
    if (
        status_code != 200
        or not isinstance(url, str)
        or not is_safe_redirect_url(url, ALLOWED_REDIRECT_DOMAINS)
    ):
        # the payload (personal/commercial data and check) is not included
        detail = body.get("message") if isinstance(body, dict) else None
        raise APIError(
            "Credo rejected the order or returned an unsafe redirect"
            + (f": {detail}" if isinstance(detail, str) else ""),
            status_code=status_code,
        )
    return CredoWidgetOrder(
        url=url,
        order_code=order_code,
        status=body.get("status"),
        message=body.get("message"),
    )
