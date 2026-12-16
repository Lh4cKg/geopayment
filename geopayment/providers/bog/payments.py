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
from geopayment.core.status import InstallmentStatus, PaymentStatus
from geopayment.providers.bog import callbacks as _callbacks
from geopayment.providers.bog.builders import (
    build_capture_body,
    build_order_body,
    build_order_headers,
    build_refund_body,
    build_reject_body,
    build_saved_card_order_body,
    build_subscription_body,
    parse_created_order,
    resolve_key,
)
from geopayment.providers.bog.constants import (
    PRODUCTION_API,
    PRODUCTION_AUTH,
    SANDBOX_API,
    SANDBOX_AUTH,
    ApplicationType,
    Language,
    SaveCard,
    Theme,
)
from geopayment.providers.bog.schemas import BasketItem, Buyer, RedirectUrls
from geopayment.providers.bog.status import (
    map_installment_status,
    map_payment_status,
)
from geopayment.providers.bog.transport import BOGTransport

# Names that used to be defined here; kept importable from this module.
from geopayment.providers.bog.builders import (  # noqa: F401  isort: skip
    check_basket_total,
)
from geopayment.providers.bog.constants import (  # noqa: F401  isort: skip
    CURRENCIES,
    MANUAL_CAPTURE_METHODS,
    PAYMENT_METHODS,
)
from geopayment.providers.bog.status import PAYMENT_STATUS  # noqa: F401  isort: skip

__all__ = [
    "BOGPaymentsConfig",
    "BOGPaymentsClient",
    "map_payment_status",
    "map_installment_status",
    "PAYMENT_METHODS",
]

Basket = t.Sequence[t.Union[BasketItem, dict[str, t.Any]]]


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


class BOGPaymentsClient:
    name = "bog"

    def __init__(
        self, config: BOGPaymentsConfig, *, http: HTTPClient | None = None
    ) -> None:
        self.config = config
        self.http = http or HTTPClient(
            config.base_url, timeout=config.timeout, verbose=config.verbose
        )
        self.transport = BOGTransport(config, self.http)
        self._tokens = self.transport.tokens

    # -- auth / transport ---------------------------------------------------

    def _fetch_token(self) -> tuple[str, float]:
        return self.transport.fetch_token()

    def _call(
        self,
        method: str,
        path: str,
        *,
        json: t.Any = None,
        idempotency_key: uuid.UUID | str | None = None,
        headers: t.Mapping[str, str] | None = None,
    ):
        return self.transport.call(
            method,
            path,
            json=json,
            idempotency_key=idempotency_key,
            headers=headers,
        )

    # -- order creation -----------------------------------------------------

    def _create_order(
        self,
        *,
        amount: Decimal,
        currency: str,
        callback_url: str,
        basket: Basket | None,
        redirect_urls: RedirectUrls | dict[str, str] | None,
        external_order_id: str | None,
        payment_methods: t.Sequence[str] | None,
        pre_auth: bool,
        ttl: int | None,
        language: str | None,
        theme: str | None,
        buyer: Buyer | dict[str, str] | None,
        config: dict[str, t.Any] | None,
        save_card: str | None,
        application_type: str | None,
        discount: Decimal | None,
        delivery: Decimal | None,
        idempotency_key: uuid.UUID | str | None,
        validate_basket_total: bool = False,
    ) -> dict[str, t.Any]:
        body = build_order_body(
            amount=amount,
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
            discount=discount,
            delivery=delivery,
            validate_basket_total=validate_basket_total,
        )
        res = self._call(
            "POST",
            "/payments/v1/ecommerce/orders",
            json=body,
            idempotency_key=resolve_key(idempotency_key),
            headers=build_order_headers(language, theme),
        )
        return parse_created_order(res.json(), res.status_code)

    def create_payment(
        self,
        *,
        amount: Decimal | str | int,
        currency: str = "GEL",
        callback_url: str,
        basket: Basket | None = None,
        redirect_urls: RedirectUrls | dict[str, str] | None = None,
        external_order_id: str | None = None,
        payment_methods: t.Sequence[str] | None = None,
        pre_auth: bool = False,
        ttl: int | None = None,
        language: Language | None = None,
        theme: Theme | None = None,
        buyer: Buyer | dict[str, str] | None = None,
        config: dict[str, t.Any] | None = None,
        save_card: SaveCard | None = None,
        application_type: ApplicationType | None = None,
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
            json=build_refund_body(value),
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
        return self._action(
            f"/payments/v1/payment/authorization/approve/{validation.identifier(order_id)}",
            order_id,
            build_capture_body(amount, description),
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
        return self._action(
            f"/payments/v1/payment/authorization/cancel/{validation.identifier(order_id)}",
            order_id,
            build_reject_body(description),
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
        basket: Basket | None = None,
        external_order_id: str | None = None,
        idempotency_key: uuid.UUID | str | None = None,
    ) -> Payment:
        """Customer-present payment with a previously saved card
        (``POST /ecommerce/orders/{parent_order_id}``). A new order id is
        returned; there is no redirect."""
        total = to_decimal(amount)
        body = build_saved_card_order_body(
            total=total,
            callback_url=callback_url,
            basket=basket,
            external_order_id=external_order_id,
            parent_order_id=parent_order_id,
        )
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
        body = build_subscription_body(callback_url, external_order_id)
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
        basket: Basket | None = None,
        redirect_urls: RedirectUrls | dict[str, str] | None = None,
        external_order_id: str | None = None,
        ttl: int | None = None,
        language: Language | None = None,
        buyer: Buyer | dict[str, str] | None = None,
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
        return _callbacks.parse_callback(
            body, headers, public_key=self.config.callback_public_key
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
            payment = _callbacks.payment_from_callback(event)
        _callbacks.check_paid_amount(payment, expected_amount, expected_currency)
        ensure_new(store, event.event_id)
        return payment
