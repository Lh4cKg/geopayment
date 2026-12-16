"""Pure validation and request-body builders for BOG Payment Manager.

Nothing here performs HTTP or reads global state (except for generating a
random idempotency key in :func:`resolve_key`), so every function can be unit
tested without mocking :class:`geopayment.core.http.HTTPClient`.
"""

from __future__ import annotations

import typing as t
import uuid
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.exceptions import APIError, ValidationError
from geopayment.core.money import to_decimal
from geopayment.providers.bog.constants import (
    CURRENCIES,
    LANGUAGES,
    MANUAL_CAPTURE_METHODS,
    PAYMENT_METHODS,
    REDIRECT_KEYS,
    SAVE_CARD_MODES,
    THEMES,
    TTL_MAX_MINUTES,
    TTL_MIN_MINUTES,
)
from geopayment.providers.bog.schemas import BasketItem

__all__ = [
    "to_api_amount",
    "resolve_key",
    "check_basket_total",
    "normalize_basket",
    "validate_order_options",
    "build_order_body",
    "build_order_headers",
    "build_saved_card_order_body",
    "build_subscription_body",
    "build_refund_body",
    "build_capture_body",
    "build_reject_body",
    "parse_created_order",
]

Basket = t.Sequence[t.Union[BasketItem, t.Mapping[str, t.Any]]]

_BASKET_MONEY_FIELDS = ("unit_price", "unit_discount_price", "vat", "total_price")


def to_api_amount(value: Decimal) -> float:
    """Money as BOG expects it on the wire: a JSON number.

    ``value`` must already be validated (see :func:`geopayment.core.money.
    to_decimal`); this only performs the final ``Decimal`` -> JSON number step,
    in one documented place.
    """
    return float(value)


def resolve_key(key: uuid.UUID | str | None) -> str:
    """The caller's idempotency key (validated), or a fresh one."""
    if key is None:
        return str(uuid.uuid4())
    return validation.parse_uuid(key, "idempotency_key")


def check_basket_total(
    basket: Basket,
    amount: Decimal | str | int,
    discount: Decimal | str | int | None,
    delivery: Decimal | str | int | None,
) -> None:
    """Opt-in guard: ``amount`` must equal sum(unit_price*quantity) +
    delivery. Discounts are not guessed at, so they are rejected here."""
    if discount is not None or any(
        i.get("unit_discount_price") is not None for i in basket
    ):
        raise ValidationError("validate_basket_total does not support discounts")
    total = sum(
        (
            Decimal(str(i.get("unit_price") or 0)) * int(i.get("quantity") or 0)
            for i in basket
        ),
        Decimal("0"),
    )
    if delivery is not None:
        total += to_decimal(delivery)
    if total != to_decimal(amount):
        raise ValidationError("amount does not equal the basket total")


def normalize_basket(
    basket: Basket | None,
    *,
    amount: Decimal,
    default_product_id: str | None,
    validate_total: bool = False,
    discount: Decimal | None = None,
    delivery: Decimal | None = None,
) -> list[dict[str, t.Any]]:
    """Validate a basket and convert its money fields to API numbers.

    Without a ``basket`` a single line worth ``amount`` is built from
    ``default_product_id`` (``ValidationError`` if that is missing too). This
    is the one basket path shared by order creation and saved-card payments.
    """
    if not basket:
        if not default_product_id:
            raise ValidationError(
                "provide a basket, or external_order_id to build a "
                "single-line basket from"
            )
        basket = [
            {"product_id": default_product_id, "quantity": 1, "unit_price": amount}
        ]
    if validate_total:
        check_basket_total(basket, amount, discount, delivery)
    lines: list[dict[str, t.Any]] = []
    for item in basket:
        if not item.get("product_id"):
            raise ValidationError("basket item needs product_id")
        qty = item.get("quantity")
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
            raise ValidationError("basket quantity must be an integer >= 1")
        line: dict[str, t.Any] = dict(item)
        for k in _BASKET_MONEY_FIELDS:
            if line.get(k) is not None:
                v = Decimal(str(line[k]))
                if v < 0:
                    raise ValidationError(f"basket {k} must be >= 0")
                line[k] = to_api_amount(v)
        if line.get("unit_price") is None:
            raise ValidationError("basket item needs unit_price")
        lines.append(line)
    return lines


def validate_order_options(
    *,
    currency: str,
    callback_url: str,
    redirect_urls: t.Mapping[str, t.Any] | None,
    payment_methods: t.Sequence[str] | None,
    pre_auth: bool,
    ttl: int | None,
    language: str | None,
    theme: str | None,
    save_card: str | None,
    external_order_id: str | None,
) -> tuple[str, list[str] | None]:
    """Validate order options; return ``(currency, payment_methods)``."""
    currency = validation.currency(currency, CURRENCIES)
    validation.require_https(callback_url, "callback_url", error=ValidationError)
    for k, u in (redirect_urls or {}).items():
        if k not in REDIRECT_KEYS:
            raise ValidationError("redirect_urls keys must be 'success'/'fail'")
        validation.require_https(u, f"redirect_urls[{k}]", error=ValidationError)
    methods = list(payment_methods) if payment_methods else None
    if methods:
        bad = set(methods) - PAYMENT_METHODS
        if bad:
            raise ValidationError(f"unknown payment methods: {sorted(bad)}")
        if len(set(methods)) != len(methods):
            raise ValidationError("payment_methods must be unique")
    if pre_auth and methods and not set(methods) <= MANUAL_CAPTURE_METHODS:
        raise ValidationError(
            "pre-authorization works only with card, google_pay, apple_pay"
        )
    if ttl is not None and not (
        isinstance(ttl, int) and TTL_MIN_MINUTES <= ttl <= TTL_MAX_MINUTES
    ):
        raise ValidationError(
            f"ttl must be {TTL_MIN_MINUTES}..{TTL_MAX_MINUTES} minutes"
        )
    if language is not None and language not in LANGUAGES:
        raise ValidationError("language must be 'ka' or 'en'")
    if theme is not None and theme not in THEMES:
        raise ValidationError("theme must be 'light' or 'dark'")
    if save_card is not None and save_card not in SAVE_CARD_MODES:
        raise ValidationError("save_card must be 'recurrent'/'subscription'")
    if external_order_id is not None and not external_order_id:
        raise ValidationError("external_order_id must not be empty")
    return currency, methods


def build_order_body(
    *,
    amount: Decimal,
    currency: str,
    callback_url: str,
    basket: Basket | None,
    redirect_urls: t.Mapping[str, t.Any] | None,
    external_order_id: str | None,
    payment_methods: t.Sequence[str] | None,
    pre_auth: bool,
    ttl: int | None,
    language: str | None,
    theme: str | None,
    buyer: t.Mapping[str, t.Any] | None,
    config: t.Mapping[str, t.Any] | None,
    save_card: str | None,
    application_type: str | None,
    discount: Decimal | None,
    delivery: Decimal | None,
    validate_basket_total: bool = False,
) -> dict[str, t.Any]:
    """Validate everything and build the ``POST /ecommerce/orders`` body."""
    currency, methods = validate_order_options(
        currency=currency,
        callback_url=callback_url,
        redirect_urls=redirect_urls,
        payment_methods=payment_methods,
        pre_auth=pre_auth,
        ttl=ttl,
        language=language,
        theme=theme,
        save_card=save_card,
        external_order_id=external_order_id,
    )
    lines = normalize_basket(
        basket,
        amount=amount,
        default_product_id=external_order_id,
        validate_total=validate_basket_total,
        discount=discount,
        delivery=delivery,
    )
    units: dict[str, t.Any] = {
        "currency": currency,
        "total_amount": to_api_amount(amount),
        "basket": lines,
    }
    if discount is not None:
        units["total_discount_amount"] = to_api_amount(to_decimal(discount))
    if delivery is not None:
        units["delivery"] = {"amount": to_api_amount(to_decimal(delivery))}
    body: dict[str, t.Any] = {"callback_url": callback_url, "purchase_units": units}
    if external_order_id:
        body["external_order_id"] = external_order_id
    if redirect_urls:
        body["redirect_urls"] = dict(redirect_urls)
    if methods:
        body["payment_method"] = methods
    if pre_auth:
        body["capture"] = "manual"
    if ttl is not None:
        body["ttl"] = ttl
    if buyer:
        body["buyer"] = dict(buyer)
    if config:
        body["config"] = dict(config)
    if save_card:
        body["save_card"] = save_card  # effective 15 Dec 2026 per docs
    if application_type:
        body["application_type"] = application_type
    return body


def build_order_headers(
    language: str | None = None, theme: str | None = None
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if language:
        headers["Accept-Language"] = language
    if theme:
        headers["Theme"] = theme
    return headers


def build_saved_card_order_body(
    *,
    total: Decimal,
    callback_url: str,
    basket: Basket | None,
    external_order_id: str | None,
    parent_order_id: str,
) -> dict[str, t.Any]:
    """Body for ``POST /ecommerce/orders/{parent_order_id}``."""
    validation.require_https(callback_url, "callback_url", error=ValidationError)
    lines = normalize_basket(
        basket,
        amount=total,
        default_product_id=external_order_id or parent_order_id,
    )
    body: dict[str, t.Any] = {
        "callback_url": callback_url,
        "purchase_units": {"total_amount": to_api_amount(total), "basket": lines},
    }
    if external_order_id:
        body["external_order_id"] = external_order_id
    return body


def build_subscription_body(
    callback_url: str | None, external_order_id: str | None
) -> dict[str, t.Any]:
    body: dict[str, t.Any] = {}
    if callback_url:
        validation.require_https(callback_url, "callback_url", error=ValidationError)
        body["callback_url"] = callback_url
    if external_order_id:
        body["external_order_id"] = external_order_id
    return body


def build_refund_body(amount: Decimal | None) -> dict[str, t.Any]:
    return {} if amount is None else {"amount": to_api_amount(amount)}


def build_capture_body(
    amount: Decimal | str | int | None, description: str | None
) -> dict[str, t.Any]:
    body: dict[str, t.Any] = {}
    if amount is not None:
        body["amount"] = to_api_amount(to_decimal(amount))
    if description:
        body["description"] = description
    return body


def build_reject_body(description: str | None) -> dict[str, t.Any]:
    return {"description": description} if description else {}


def parse_created_order(data: t.Any, status_code: int | None) -> dict[str, t.Any]:
    """Check an order-creation response and add ``_checkout_url``."""
    if not isinstance(data, dict) or not data.get("id"):
        raise APIError("Unexpected response from BOG", status_code=status_code)
    links = data.get("_links") or {}
    data["_checkout_url"] = (links.get("redirect") or {}).get("href")
    return data
