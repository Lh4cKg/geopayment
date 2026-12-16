"""Pure validation and body builders / response mappers for TBC.

No HTTP happens here, so everything can be unit tested without mocking
:class:`geopayment.core.http.HTTPClient`.
"""

from __future__ import annotations

import typing as t
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.exceptions import APIError, ValidationError
from geopayment.core.models import Installment, Payment
from geopayment.core.money import parse_decimal, to_api_amount, to_decimal
from geopayment.core.status import InstallmentStatus
from geopayment.providers.tbc.constants import (
    CURRENCIES,
    DESCRIPTION_MAX,
    EXTRA2_MAX,
    EXTRA_MAX,
    LANGUAGES,
    MMYY_PATTERN,
    TBCPaymentMethod,
)
from geopayment.providers.tbc.schemas import (
    InstallmentProductDict,
    TBCInstallmentProduct,
)
from geopayment.providers.tbc.status import (
    map_installment_status,
    map_payment_status,
)

__all__ = [
    "check_ascii",
    "build_payment_body",
    "build_saved_card_payment_body",
    "build_amount_body",
    "payment_from_response",
    "normalize_products",
    "build_installment_body",
    "merchant_body",
    "build_status_changes_body",
    "build_sync_body",
    "installment_from_created",
    "installment_from_status",
    "parse_status_changes",
]

Products = t.Sequence[
    t.Union[TBCInstallmentProduct, InstallmentProductDict, dict[str, t.Any]]
]


# -- payments ---------------------------------------------------------------


def check_ascii(name: str, value: str | None, max_len: int) -> None:
    if value is None:
        return
    if len(value) > max_len or not value.isascii():
        raise ValidationError(f"{name} must be ASCII, max {max_len} chars")


def build_payment_body(
    *,
    total: Decimal,
    currency: str,
    return_url: str,
    callback_url: str | None = None,
    description: str | None = None,
    methods: t.Iterable[int] | None = None,
    pre_auth: bool = False,
    save_card: bool = False,
    save_card_to_date: str | None = None,
    language: str | None = None,
    merchant_payment_id: str | None = None,
    expiration_minutes: int | None = None,
    skip_info_message: bool | None = None,
    extra: str | None = None,
    extra2: str | None = None,
) -> dict[str, t.Any]:
    """Validate and build the ``POST /v1/tpay/payments`` body.

    ``total`` may be zero (card registration); positivity of user-supplied
    amounts is enforced by the caller with :func:`to_decimal`.
    """
    currency = validation.currency(currency, CURRENCIES)
    validation.require_https(return_url, "return_url", error=ValidationError)
    check_ascii("extra", extra, EXTRA_MAX)
    check_ascii("extra2", extra2, EXTRA2_MAX)
    if description is not None and len(description) > DESCRIPTION_MAX:
        raise ValidationError(
            f"description must be at most {DESCRIPTION_MAX} characters"
        )
    method_list: list[int] | None = None
    if methods is not None:
        method_list = list(methods)
        if len(set(method_list)) != len(method_list):
            raise ValidationError("methods must be unique")
        bad = set(method_list) - TBCPaymentMethod.ALL
        if bad:
            raise ValidationError(f"unknown payment methods: {sorted(bad)}")
        if TBCPaymentMethod.INSTALLMENT in method_list and currency != "GEL":
            raise ValidationError("installment (8) supports GEL only")
    if save_card:
        blocked = {
            TBCPaymentMethod.WEB_QR,
            TBCPaymentMethod.APPLE_PAY,
            TBCPaymentMethod.INSTALLMENT,
        } & set(method_list or [])
        if blocked:
            raise ValidationError(
                "save_card is not allowed with WebQR, Apple Pay or Installments"
            )
    if save_card_to_date is not None and not MMYY_PATTERN.match(save_card_to_date):
        raise ValidationError("save_card_to_date must be MMYY")
    if language is not None and language.upper() not in LANGUAGES:
        raise ValidationError("language must be 'KA' or 'EN'")

    body: dict[str, t.Any] = {
        "amount": {"currency": currency, "total": to_api_amount(total)},
        "returnurl": return_url,
        "preAuth": bool(pre_auth),
    }
    optional = {
        "callbackUrl": callback_url,
        "description": description,
        "methods": method_list,
        "language": language and language.upper(),
        "merchantPaymentId": merchant_payment_id,
        "expirationMinutes": expiration_minutes,
        "skipInfoMessage": skip_info_message,
        "extra": extra,
        "extra2": extra2,
        "saveCard": True if save_card else None,
        "saveCardToDate": save_card_to_date,
    }
    body.update({k: v for k, v in optional.items() if v is not None})
    return body


def build_saved_card_payment_body(
    *,
    rec_id: str,
    amount: Decimal | str | int,
    currency: str,
    pre_auth: bool = False,
    merchant_initiated: bool = False,
    merchant_payment_id: str | None = None,
    extra: str | None = None,
    extra2: str | None = None,
) -> dict[str, t.Any]:
    """Body for ``POST /v1/tpay/payments/execution``."""
    currency = validation.currency(currency, CURRENCIES)
    check_ascii("extra", extra, EXTRA_MAX)
    check_ascii("extra2", extra2, EXTRA2_MAX)
    body: dict[str, t.Any] = {
        "money": {"amount": to_api_amount(to_decimal(amount)), "currency": currency},
        "recId": validation.identifier(rec_id),
        "preAuth": bool(pre_auth),
    }
    if merchant_initiated:
        body["initiator"] = "merchant"
    for k, v in (
        ("merchantPaymentId", merchant_payment_id),
        ("extra", extra),
        ("extra2", extra2),
    ):
        if v is not None:
            body[k] = v
    return body


def build_amount_body(amount: Decimal | str | int | None) -> dict[str, t.Any]:
    """Body for cancel / completion: empty, or a (partial) ``amount``."""
    return {} if amount is None else {"amount": to_api_amount(to_decimal(amount))}


def payment_from_response(data: t.Any) -> Payment:
    if not isinstance(data, dict):
        raise APIError("Unexpected response from TBC")
    links = data.get("links") or []
    if isinstance(links, dict):
        links = [links]
    url = next(
        (
            link.get("uri")
            for link in links
            if isinstance(link, dict) and link.get("rel") == "approval_url"
        ),
        None,
    )
    raw_status = data.get("status")
    return Payment(
        id=data.get("payId"),
        status=map_payment_status(raw_status),
        amount=parse_decimal(data.get("amount")),
        currency=data.get("currency"),
        checkout_url=url,
        provider_status=raw_status,
        raw=data,
    )


# -- installments -----------------------------------------------------------


def normalize_products(
    products: Products, price_total: Decimal | str | None = None
) -> tuple[list[dict[str, t.Any]], Decimal]:
    """Validate products; return API items and ``priceTotal``.

    The total defaults to the sum of each product's ``price`` (matching TBC's
    example) unless ``price_total`` is given.
    """
    if not products:
        raise ValidationError("products must not be empty")
    items: list[dict[str, t.Any]] = []
    total = Decimal("0")
    for p in products:
        if isinstance(p, dict):
            p = TBCInstallmentProduct(**p)  # type: ignore[arg-type]
        price = to_decimal(p.price)
        if (
            not isinstance(p.quantity, int)
            or isinstance(p.quantity, bool)
            or p.quantity < 1
        ):
            raise ValidationError("product quantity must be an integer >= 1")
        total += price
        item: dict[str, t.Any] = {
            "price": to_api_amount(price),
            "quantity": p.quantity,
        }
        if p.name:
            item["name"] = p.name
        items.append(item)
    if price_total is not None:
        total = to_decimal(price_total)
    return items, total


def merchant_body(merchant_key: str) -> dict[str, t.Any]:
    return {"merchantKey": merchant_key}


def build_installment_body(
    *,
    merchant_key: str,
    products: Products,
    campaign_id: str | None = None,
    invoice_id: str | None = None,
    price_total: Decimal | str | None = None,
) -> tuple[dict[str, t.Any], Decimal]:
    """``(body, total)`` for ``POST /v1/online-installments/applications``."""
    items, total = normalize_products(products, price_total)
    body: dict[str, t.Any] = {
        "merchantKey": merchant_key,
        "priceTotal": to_api_amount(total),
        "products": items,
    }
    if campaign_id:
        body["campaignId"] = campaign_id
    if invoice_id:
        body["invoiceId"] = invoice_id
    return body, total


def build_status_changes_body(
    merchant_key: str, take: int | None = None
) -> dict[str, t.Any]:
    body = merchant_body(merchant_key)
    if take is not None:
        if not isinstance(take, int) or take < 1:
            raise ValidationError("take must be a positive integer")
        body["take"] = take
    return body


def build_sync_body(
    merchant_key: str, synchronization_request_id: str | None = None
) -> dict[str, t.Any]:
    body = merchant_body(merchant_key)
    if synchronization_request_id:
        body["synchronizationRequestId"] = synchronization_request_id
    return body


def _provider_status(data: t.Mapping[str, t.Any]) -> str | None:
    return None if data.get("statusId") is None else str(data["statusId"])


def installment_from_created(
    data: t.Mapping[str, t.Any],
    location: str | None,
    total: Decimal,
    status_code: int | None = None,
) -> Installment:
    """Map a create-application response (body + ``Location`` header)."""
    session_id = data.get("sessionId")
    if not session_id or not location:
        raise APIError(
            "TBC response had no sessionId/location", status_code=status_code
        )
    return Installment(
        id=session_id,
        status=InstallmentStatus.CREATED,
        amount=total,
        checkout_url=location,
        raw=dict(data),
    )


def installment_from_status(
    data: t.Mapping[str, t.Any], session_id: str | None = None
) -> Installment:
    """Map a status payload; ``session_id`` defaults to ``data['sessionId']``."""
    return Installment(
        id=session_id if session_id is not None else data.get("sessionId"),
        status=map_installment_status(data.get("statusId")),
        amount=parse_decimal(data.get("amount")),
        provider_status=_provider_status(data),
        raw=dict(data),
    )


def parse_status_changes(data: t.Mapping[str, t.Any]) -> dict[str, t.Any]:
    return {
        "synchronization_request_id": data.get("synchronizationRequestId"),
        "total_count": data.get("totalCount"),
        "changes": [
            installment_from_status(c) for c in data.get("statusChanges") or []
        ],
        "raw": data,
    }
