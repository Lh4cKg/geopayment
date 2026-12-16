"""Bank of Georgia *Payment Manager* client (``/payments/v1``).

https://api.bog.ge/docs/en/payments/introduction.md

Implements card/online payments, refunds, pre-authorization, saved cards,
BOG installments (``bog_loan``) / BNPL (``bnpl``) orders and signed
callbacks. The old iPay API is not supported (BOG no longer offers it to new
integrations).

Idempotency: every state-changing call sends an ``Idempotency-Key``. Pass the
same ``idempotency_key`` when you retry after a timeout - BOG then returns the
original result instead of creating a duplicate.
"""

from __future__ import annotations

import typing as t
import uuid
from dataclasses import dataclass
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.auth import TokenCache, basic_auth_header, read_access_token
from geopayment.core.callbacks import CallbackStore, ensure_new
from geopayment.core.exceptions import (
    APIError,
    ConfigurationError,
    ValidationError,
)
from geopayment.core.http import HTTPClient
from geopayment.core.models import (
    CallbackEvent,
    Installment,
    Payment,
    Refund,
)
from geopayment.core.money import parse_decimal, to_decimal
from geopayment.core.secrets import Secret, read_env
from geopayment.core.security import check_expected
from geopayment.core.status import InstallmentStatus, PaymentStatus
from geopayment.providers.bog.signature import (
    get_header,
    verify_callback_signature,
)

__all__ = [
    "BOGPaymentsConfig",
    "BOGPaymentsClient",
    "map_payment_status",
    "map_installment_status",
    "PAYMENT_METHODS",
]

PRODUCTION_API = "https://api.bog.ge"
PRODUCTION_AUTH = (
    "https://oauth2.bog.ge/auth/realms/bog/protocol/" "openid-connect/token"
)
SANDBOX_API = "https://api-sandbox.bog.ge"
SANDBOX_AUTH = (
    "https://oauth2-sandbox.bog.ge/auth/realms/bog/protocol/" "openid-connect/token"
)

CURRENCIES = frozenset({"GEL", "USD", "EUR", "GBP"})
PAYMENT_METHODS = frozenset(
    {
        "card",
        "google_pay",
        "apple_pay",
        "bog_p2p",
        "bog_loyalty",
        "bnpl",
        "bog_loan",
        "gift_card",
    }
)
MANUAL_CAPTURE_METHODS = frozenset({"card", "google_pay", "apple_pay"})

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
    return {
        "created": InstallmentStatus.CREATED,
        "processing": InstallmentStatus.PENDING,
        "completed": InstallmentStatus.CONFIRMED,
        "refund_requested": InstallmentStatus.PENDING,
        "refunded": InstallmentStatus.CANCELLED,
        "refunded_partially": InstallmentStatus.CONFIRMED,
    }.get(key, InstallmentStatus.UNKNOWN)


@dataclass
class BOGPaymentsConfig:
    client_id: str
    client_secret: Secret
    base_url: str = PRODUCTION_API
    auth_url: str = PRODUCTION_AUTH
    timeout: float | tuple[float, float] = (3.05, 15)
    verbose: bool = False
    callback_public_key: str | None = None  # override only if BOG rotates it

    def __post_init__(self) -> None:
        self.client_secret = Secret(self.client_secret)
        if not (self.client_id and self.client_secret):
            raise ConfigurationError("client_id and client_secret are required")
        validation.require_https(self.base_url, "base_url")
        validation.require_https(self.auth_url, "auth_url")

    @classmethod
    def sandbox(
        cls, client_id: str, client_secret: str | Secret, **kw: t.Any
    ) -> "BOGPaymentsConfig":
        """Sandbox credentials only; sandbox supports card payments only."""
        return cls(
            client_id=client_id,
            client_secret=Secret(client_secret),
            base_url=SANDBOX_API,
            auth_url=SANDBOX_AUTH,
            **kw,
        )

    @classmethod
    def from_env(cls, prefix: str = "BOG_") -> "BOGPaymentsConfig":
        env = read_env(prefix, "client_id", "client_secret")
        return cls(
            client_id=env["client_id"], client_secret=Secret(env["client_secret"])
        )


def resolve_key(key: uuid.UUID | str | None) -> str:
    """The caller's idempotency key (validated), or a fresh one."""
    if key is None:
        return str(uuid.uuid4())
    return validation.parse_uuid(key, "idempotency_key")


def check_basket_total(basket, amount, discount, delivery) -> None:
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


class BOGPaymentsClient:
    name = "bog"

    def __init__(
        self, config: BOGPaymentsConfig, *, http: HTTPClient | None = None
    ) -> None:
        self.config = config
        self.http = http or HTTPClient(
            config.base_url, timeout=config.timeout, verbose=config.verbose
        )
        self._tokens = TokenCache(self._fetch_token)

    # -- auth / transport ---------------------------------------------------

    def _fetch_token(self) -> tuple[str, float]:
        res = self.http.request(
            "POST",
            self.config.auth_url,
            headers={
                "Authorization": basic_auth_header(
                    self.config.client_id, self.config.client_secret
                ),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials"},
        )
        token, data = read_access_token(res)
        # BOG's docs show an implausible ``expires_in`` example (looks like a
        # timestamp), so only trust sane values and otherwise refresh often.
        try:
            lifetime = float(data.get("expires_in"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            lifetime = 0.0
        if not 0 < lifetime <= 86400:
            lifetime = 300.0
        return token, lifetime

    def _call(
        self,
        method: str,
        path: str,
        *,
        json: t.Any = None,
        idempotency_key: uuid.UUID | str | None = None,
        headers: t.Mapping[str, str] | None = None,
    ):
        extra = dict(headers or {})
        if idempotency_key is not None:
            extra["Idempotency-Key"] = str(idempotency_key)

        def send(token: str):
            h = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                **extra,
            }
            if json is not None:
                h["Content-Type"] = "application/json"
            return self.http.request(method, path, json=json, headers=h)

        return self._tokens.call(send)

    # -- order creation -----------------------------------------------------

    def _create_order(
        self,
        *,
        amount: Decimal,
        currency: str,
        callback_url: str,
        basket: t.Sequence[dict[str, t.Any]] | None,
        redirect_urls: dict[str, str] | None,
        external_order_id: str | None,
        payment_methods: t.Sequence[str] | None,
        pre_auth: bool,
        ttl: int | None,
        language: str | None,
        theme: str | None,
        buyer: dict[str, str] | None,
        config: dict[str, t.Any] | None,
        save_card: str | None,
        application_type: str | None,
        discount: Decimal | None,
        delivery: Decimal | None,
        idempotency_key: uuid.UUID | str | None,
        validate_basket_total: bool = False,
    ) -> dict[str, t.Any]:
        currency = validation.currency(currency, CURRENCIES)
        validation.require_https(callback_url, "callback_url", error=ValidationError)
        for k, u in (redirect_urls or {}).items():
            if k not in ("success", "fail"):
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
        if ttl is not None and not (isinstance(ttl, int) and 2 <= ttl <= 1440):
            raise ValidationError("ttl must be 2..1440 minutes")
        if language is not None and language not in ("ka", "en"):
            raise ValidationError("language must be 'ka' or 'en'")
        if theme is not None and theme not in ("light", "dark"):
            raise ValidationError("theme must be 'light' or 'dark'")
        if save_card is not None and save_card not in ("recurrent", "subscription"):
            raise ValidationError("save_card must be 'recurrent'/'subscription'")
        if external_order_id is not None and not external_order_id:
            raise ValidationError("external_order_id must not be empty")

        if not basket:
            if not external_order_id:
                raise ValidationError(
                    "provide a basket, or external_order_id to build a "
                    "single-line basket from"
                )
            basket = [
                {"product_id": external_order_id, "quantity": 1, "unit_price": amount}
            ]
        if validate_basket_total:
            check_basket_total(basket, amount, discount, delivery)
        lines = []
        for item in basket:
            if not item.get("product_id"):
                raise ValidationError("basket item needs product_id")
            qty = item.get("quantity")
            if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
                raise ValidationError("basket quantity must be an integer >= 1")
            line = dict(item)
            for k in ("unit_price", "unit_discount_price", "vat", "total_price"):
                if line.get(k) is not None:
                    v = Decimal(str(line[k]))
                    if v < 0:
                        raise ValidationError(f"basket {k} must be >= 0")
                    line[k] = float(v)
            if line.get("unit_price") is None:
                raise ValidationError("basket item needs unit_price")
            lines.append(line)

        units: dict[str, t.Any] = {
            "currency": currency,
            "total_amount": float(amount),
            "basket": lines,
        }
        if discount is not None:
            units["total_discount_amount"] = float(to_decimal(discount))
        if delivery is not None:
            units["delivery"] = {"amount": float(to_decimal(delivery))}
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
        headers = {}
        if language:
            headers["Accept-Language"] = language
        if theme:
            headers["Theme"] = theme
        res = self._call(
            "POST",
            "/payments/v1/ecommerce/orders",
            json=body,
            idempotency_key=resolve_key(idempotency_key),
            headers=headers,
        )
        data = res.json()
        links = (data or {}).get("_links") or {}
        if not isinstance(data, dict) or not data.get("id"):
            raise APIError("Unexpected response from BOG", status_code=res.status_code)
        data["_checkout_url"] = (links.get("redirect") or {}).get("href")
        return data

    def create_payment(
        self,
        *,
        amount: Decimal | str | int,
        currency: str = "GEL",
        callback_url: str,
        basket: t.Sequence[dict[str, t.Any]] | None = None,
        redirect_urls: dict[str, str] | None = None,
        external_order_id: str | None = None,
        payment_methods: t.Sequence[str] | None = None,
        pre_auth: bool = False,
        ttl: int | None = None,
        language: t.Literal["ka", "en"] | None = None,
        theme: t.Literal["light", "dark"] | None = None,
        buyer: dict[str, str] | None = None,
        config: dict[str, t.Any] | None = None,
        save_card: t.Literal["recurrent", "subscription"] | None = None,
        application_type: t.Literal["web", "mobile"] | None = None,
        total_discount_amount: Decimal | str | int | None = None,
        delivery_amount: Decimal | str | int | None = None,
        idempotency_key: uuid.UUID | str | None = None,
        validate_basket_total: bool = False,
    ) -> Payment:
        """Create an order and return it with ``checkout_url``.

        ``payment_methods`` omitted = every method enabled for your merchant.
        ``config`` is passed through for provider-specific options (``split``,
        ``account`` tag, ``campaign``, ``google_pay``/``apple_pay`` ...).
        ``pre_auth=True`` sends ``capture='manual'`` (confirm or reject within
        30 days, per the docs' introduction).
        To retry after a timeout, reuse the same ``idempotency_key``.
        """
        data = self._create_order(
            amount=to_decimal(amount),
            currency=currency,
            callback_url=callback_url,
            basket=basket,
            redirect_urls=redirect_urls,
            external_order_id=external_order_id,
            payment_methods=payment_methods,
            pre_auth=pre_auth,
            ttl=ttl,
            language=language,
            theme=theme,
            buyer=buyer,
            config=config,
            save_card=save_card,
            application_type=application_type,
            discount=(
                None
                if total_discount_amount is None
                else to_decimal(total_discount_amount)
            ),
            delivery=None if delivery_amount is None else to_decimal(delivery_amount),
            idempotency_key=idempotency_key,
            validate_basket_total=validate_basket_total,
        )
        return Payment(
            id=data["id"],
            status=PaymentStatus.CREATED,
            amount=to_decimal(amount),
            currency=currency.upper(),
            checkout_url=data["_checkout_url"],
            provider_status="created",
            raw=data,
        )

    def get_payment(self, order_id: str) -> Payment:
        """Authoritative payment details (``GET /payments/v1/receipt/{id}``).
        The customer redirect is *not* proof of payment; this is."""
        data = self.get_receipt(order_id)
        key = (data.get("order_status") or {}).get("key")
        units = data.get("purchase_units") or {}
        return Payment(
            id=data.get("order_id") or order_id,
            status=map_payment_status(key),
            amount=parse_decimal(units.get("request_amount")),
            currency=units.get("currency_code"),
            provider_status=key,
            raw=data,
        )

    def get_receipt(self, order_id: str) -> dict[str, t.Any]:
        res = self._call(
            "GET", f"/payments/v1/receipt/{validation.identifier(order_id)}"
        )
        data = res.json()
        if not isinstance(data, dict):
            raise APIError("Unexpected response from BOG", status_code=res.status_code)
        return data

    # -- refunds / pre-auth ---------------------------------------------------

    def refund_payment(
        self,
        order_id: str,
        *,
        amount: Decimal | str | int | None = None,
        idempotency_key: uuid.UUID | str | None = None,
    ) -> Refund:
        """Full refund, or partial with ``amount`` (card, Apple/Google Pay,
        BOG authorization, loyalty points). Asynchronous: the response only
        says the request was received; watch the callback / ``get_payment``.
        """
        value = None if amount is None else to_decimal(amount)
        res = self._call(
            "POST",
            f"/payments/v1/payment/refund/{validation.identifier(order_id)}",
            json={} if value is None else {"amount": float(value)},
            idempotency_key=resolve_key(idempotency_key),
        )
        data = res.json() or {}
        return Refund(
            id=data.get("action_id"),
            payment_id=order_id,
            amount=value,
            status=PaymentStatus.PENDING,
            provider_status=data.get("key"),
            raw=data,
        )

    def capture_payment(
        self,
        order_id: str,
        *,
        amount: Decimal | str | int | None = None,
        description: str | None = None,
        idempotency_key: uuid.UUID | str | None = None,
    ) -> Payment:
        """Confirm a pre-authorization (``capture='manual'``); a smaller
        ``amount`` confirms partially. Asynchronous (``PENDING`` result)."""
        body: dict[str, t.Any] = {}
        if amount is not None:
            body["amount"] = float(to_decimal(amount))
        if description:
            body["description"] = description
        return self._action(
            f"/payments/v1/payment/authorization/approve/{validation.identifier(order_id)}",
            order_id,
            body,
            idempotency_key,
        )

    def reject_preauthorization(
        self,
        order_id: str,
        *,
        description: str | None = None,
        idempotency_key: uuid.UUID | str | None = None,
    ) -> Payment:
        """Release a pre-authorization. BOG has no cancel API for ordinary
        (already captured) payments - use :meth:`refund_payment` for those."""
        body = {"description": description} if description else {}
        return self._action(
            f"/payments/v1/payment/authorization/cancel/{validation.identifier(order_id)}",
            order_id,
            body,
            idempotency_key,
        )

    def _action(self, path, order_id, body, idempotency_key) -> Payment:
        res = self._call(
            "POST", path, json=body, idempotency_key=resolve_key(idempotency_key)
        )
        data = res.json() or {}
        return Payment(
            id=order_id,
            status=PaymentStatus.PENDING,
            provider_status=data.get("key"),
            raw=data,
        )

    # -- saved cards ----------------------------------------------------------

    def save_card_for_recurring(
        self, order_id: str, *, idempotency_key: uuid.UUID | str | None = None
    ) -> None:
        """``PUT /orders/{id}/cards`` - call after creating the order and
        before redirecting the customer. Mandatory from 15 Dec 2026."""
        self._call(
            "PUT",
            f"/payments/v1/orders/{validation.identifier(order_id)}/cards",
            idempotency_key=resolve_key(idempotency_key),
        )

    def save_card_for_subscription(
        self, order_id: str, *, idempotency_key: uuid.UUID | str | None = None
    ) -> None:
        """``PUT /orders/{id}/subscriptions`` - for automatic charges.
        The customer must have consented to saving the card."""
        self._call(
            "PUT",
            f"/payments/v1/orders/{validation.identifier(order_id)}/subscriptions",
            idempotency_key=resolve_key(idempotency_key),
        )

    def pay_with_saved_card(
        self,
        parent_order_id: str,
        *,
        amount: Decimal | str | int,
        callback_url: str,
        basket: t.Sequence[dict[str, t.Any]] | None = None,
        external_order_id: str | None = None,
        idempotency_key: uuid.UUID | str | None = None,
    ) -> Payment:
        """Customer-present payment with a previously saved card
        (``POST /ecommerce/orders/{parent_order_id}``). A new order id is
        returned; there is no redirect."""
        total = to_decimal(amount)
        validation.require_https(callback_url, "callback_url", error=ValidationError)
        if not basket:
            basket = [
                {
                    "product_id": external_order_id or parent_order_id,
                    "quantity": 1,
                    "unit_price": total,
                }
            ]
        body: dict[str, t.Any] = {
            "callback_url": callback_url,
            "purchase_units": {
                "total_amount": float(total),
                "basket": [
                    {**b, "unit_price": float(Decimal(str(b["unit_price"])))}
                    for b in basket
                ],
            },
        }
        if external_order_id:
            body["external_order_id"] = external_order_id
        res = self._call(
            "POST",
            f"/payments/v1/ecommerce/orders/{validation.identifier(parent_order_id)}",
            json=body,
            idempotency_key=resolve_key(idempotency_key),
        )
        data = res.json() or {}
        if not data.get("id"):
            raise APIError("Unexpected response from BOG", status_code=res.status_code)
        return Payment(
            id=data["id"],
            status=PaymentStatus.PENDING,
            amount=total,
            provider_status="created",
            raw=data,
        )

    def charge_subscription(
        self,
        parent_order_id: str,
        *,
        callback_url: str | None = None,
        external_order_id: str | None = None,
        idempotency_key: uuid.UUID | str | None = None,
    ) -> Payment:
        """Automatic charge (``.../{parent}/subscribe``); amount, currency
        and buyer are taken from the parent order, without the customer."""
        body: dict[str, t.Any] = {}
        if callback_url:
            validation.require_https(
                callback_url, "callback_url", error=ValidationError
            )
            body["callback_url"] = callback_url
        if external_order_id:
            body["external_order_id"] = external_order_id
        res = self._call(
            "POST",
            f"/payments/v1/ecommerce/orders/{validation.identifier(parent_order_id)}/subscribe",
            json=body,
            idempotency_key=resolve_key(idempotency_key),
        )
        data = res.json() or {}
        if not data.get("id"):
            raise APIError("Unexpected response from BOG", status_code=res.status_code)
        return Payment(
            id=data["id"],
            status=PaymentStatus.PENDING,
            provider_status="created",
            raw=data,
        )

    def delete_saved_card(
        self, order_id: str, *, idempotency_key: uuid.UUID | str | None = None
    ) -> None:
        self._call(
            "DELETE",
            f"/payments/v1/charges/card/{validation.identifier(order_id)}",
            idempotency_key=resolve_key(idempotency_key),
        )

    # -- installments / BNPL ------------------------------------------------

    def create_installment(
        self,
        *,
        amount: Decimal | str | int,
        callback_url: str,
        months: int,
        loan_type: str = "standard",
        bnpl: bool = False,
        basket: t.Sequence[dict[str, t.Any]] | None = None,
        redirect_urls: dict[str, str] | None = None,
        external_order_id: str | None = None,
        ttl: int | None = None,
        language: t.Literal["ka", "en"] | None = None,
        buyer: dict[str, str] | None = None,
        idempotency_key: uuid.UUID | str | None = None,
    ) -> Installment:
        """BOG installment (``bog_loan``) or BNPL (``bnpl``) order.

        ``months`` and ``loan_type`` (the calculator's discount code, e.g.
        ``'standard'`` for installments, ``'zero'`` for BNPL) must come from
        your agreement with the bank. Payment Manager has **no REST
        calculator**: the plan list is only exposed through BOG's JS SDK
        (``BOG.Calculator.open``); the old REST calculator belongs to the
        deprecated installment API and is not used here. Only GEL.
        """
        if not isinstance(months, int) or isinstance(months, bool) or months < 1:
            raise ValidationError("months must be a positive integer")
        if not loan_type:
            raise ValidationError("loan_type is required")
        data = self._create_order(
            amount=to_decimal(amount),
            currency="GEL",
            callback_url=callback_url,
            basket=basket,
            redirect_urls=redirect_urls,
            external_order_id=external_order_id,
            payment_methods=["bnpl" if bnpl else "bog_loan"],
            pre_auth=False,
            ttl=ttl,
            language=language,
            theme=None,
            buyer=buyer,
            config={"loan": {"type": loan_type, "month": months}},
            save_card=None,
            application_type=None,
            discount=None,
            delivery=None,
            idempotency_key=idempotency_key,
        )
        return Installment(
            id=data["id"],
            status=InstallmentStatus.CREATED,
            amount=to_decimal(amount),
            checkout_url=data["_checkout_url"],
            provider_status="created",
            raw=data,
        )

    def get_installment(self, order_id: str) -> Installment:
        data = self.get_receipt(order_id)
        key = (data.get("order_status") or {}).get("key")
        units = data.get("purchase_units") or {}
        return Installment(
            id=data.get("order_id") or order_id,
            status=map_installment_status(key, data.get("reject_reason")),
            amount=parse_decimal(units.get("request_amount")),
            provider_status=key,
            raw=data,
        )

    # -- callbacks ------------------------------------------------------------

    def parse_callback(
        self, body: bytes | str, headers: t.Mapping[str, str] | None = None
    ) -> CallbackEvent:
        """Verify ``Callback-Signature`` over the **raw** body, then parse.

        Pass the body bytes exactly as received (before any JSON parsing).
        Raises ``SignatureVerificationError`` on a missing/invalid signature.
        """
        verify_callback_signature(
            body,
            get_header(headers, "Callback-Signature"),
            self.config.callback_public_key,
        )
        import json

        try:
            data = json.loads(body)
        except (TypeError, ValueError):
            raise ValidationError("callback body is not valid JSON") from None
        inner = data.get("body") if isinstance(data, dict) else None
        order_id = inner.get("order_id") if isinstance(inner, dict) else None
        if not isinstance(order_id, str) or not order_id:
            raise ValidationError("callback has no body.order_id")
        assert isinstance(inner, dict)
        key = (inner.get("order_status") or {}).get("key")
        actions = inner.get("actions") or []
        last = (
            actions[-1].get("action_id")
            if actions and isinstance(actions[-1], dict)
            else None
        )
        return CallbackEvent(
            provider=self.name,
            event_id=f"bog:{order_id}:{key}:{last}",
            resource_id=order_id,
            payload=data,
        )

    def handle_callback(
        self,
        body: bytes | str,
        headers: t.Mapping[str, str] | None = None,
        *,
        store: CallbackStore | None = None,
        verify_with_api: bool = True,
        expected_amount: Decimal | str | int | None = None,
        expected_currency: str | None = None,
    ) -> Payment:
        """Verify the signature, optionally re-fetch the order from BOG
        (default, authoritative), and reject already-processed callbacks.
        Answer HTTP 200 afterwards, also for ``DuplicateCallbackError``."""
        event = self.parse_callback(body, headers)
        if verify_with_api:
            payment = self.get_payment(event.resource_id)  # type: ignore[arg-type]
        else:
            inner = event.payload["body"]
            key = (inner.get("order_status") or {}).get("key")
            payment = Payment(
                id=event.resource_id,
                status=map_payment_status(key),
                provider_status=key,
                raw=inner,
            )
        if payment.status is PaymentStatus.SUCCEEDED and (
            expected_amount is not None or expected_currency is not None
        ):
            units = (payment.raw or {}).get("purchase_units") or {}
            # money actually transferred, not just requested
            paid = parse_decimal(units.get("transfer_amount"))
            check_expected(
                paid,
                units.get("currency_code") or payment.currency,
                expected_amount,
                expected_currency,
            )
        ensure_new(store, event.event_id)
        return payment
