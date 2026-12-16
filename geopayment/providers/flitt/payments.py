"""Flitt (https://flitt.com) payment client.

Implemented: hosted checkout (redirect URL), order status, partial/full
reversal, pre-authorisation capture, saved-card (recurring) payments,
card-token registration, TBC installments through Flitt, signed callbacks.

Not implemented (documented by Flitt but out of scope here): direct (PCI)
card payments, embedded checkout, withdrawals/payouts, subscriptions,
open banking, wallet-specific flows, reports, fiscalisation.

Installments: Flitt documents **only TBC Bank** (plus ``x``, a demo bank for
testing). BOG and Credo installments are NOT available through Flitt - use
their own integrations.

Amounts are ``Decimal`` in major units at the SDK boundary and converted to
integer minor units (x100) for Flitt. Currencies without 2 decimals are not
supported by this conversion.
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.callbacks import CallbackStore, ensure_new
from geopayment.core.exceptions import ConfigurationError
from geopayment.core.http import HTTPClient
from geopayment.core.models import (
    CallbackEvent,
    Installment,
    Payment,
    Refund,
)
from geopayment.core.money import to_decimal
from geopayment.core.secrets import Secret
from geopayment.providers.flitt import callbacks as _callbacks
from geopayment.providers.flitt.builders import (
    build_capture_params,
    build_checkout_params,
    build_recurring_params,
    build_reverse_params,
    build_status_params,
    check_installment_request,
    installment_from_checkout,
    installment_from_payment,
    is_installment_available,
    payment_from_capture,
    payment_from_checkout,
    payment_from_response,
    refund_from_reverse,
    resolve_reverse_id,
)
from geopayment.providers.flitt.constants import (
    BASE_URL,
    INSTALLMENT_MIN_AMOUNT,
)
from geopayment.providers.flitt.status import (
    map_installment_status,
    map_payment_status,
)
from geopayment.providers.flitt.transport import FlittTransport

# Names that used to be defined here; kept importable from this module.
from geopayment.providers.flitt.builders import (  # noqa: F401  isort: skip
    minor_to_decimal,
)
from geopayment.providers.flitt.constants import (  # noqa: F401  isort: skip
    INSTALLMENT_BANKS,
    ORDER_ID_MAX,
    VERSION,
)
from geopayment.providers.flitt.status import (  # noqa: F401  isort: skip
    INSTALLMENT_STATUS,
    PAYMENT_STATUS,
)

__all__ = [
    "FlittPaymentsConfig",
    "FlittPaymentsClient",
    "map_payment_status",
    "map_installment_status",
    "BASE_URL",
]


@dataclass
class FlittPaymentsConfig:
    merchant_id: int
    secret_key: Secret  # "payment key" from the Merchant Portal
    base_url: str = BASE_URL
    timeout: float | tuple[float, float] = (3.05, 15)
    verbose: bool = False
    verify_responses: bool = True

    def __post_init__(self) -> None:
        self.secret_key = Secret(self.secret_key)
        if not isinstance(self.merchant_id, int) or isinstance(self.merchant_id, bool):
            raise ConfigurationError("merchant_id must be an integer")
        if not self.secret_key:
            raise ConfigurationError("secret_key is required")
        validation.require_https(self.base_url, "base_url")

    @classmethod
    def test_mode(cls, **kw: t.Any) -> "FlittPaymentsConfig":
        """Flitt's *publicly documented* shared test merchant (purchases).
        https://docs.flitt.com/api/testing/ - never real money."""
        return cls(merchant_id=1549901, secret_key=Secret("test"), **kw)


class FlittPaymentsClient:
    name = "flitt"
    INSTALLMENT_MIN_AMOUNT = INSTALLMENT_MIN_AMOUNT

    def __init__(
        self, config: FlittPaymentsConfig, *, http: HTTPClient | None = None
    ) -> None:
        self.config = config
        self.http = http or HTTPClient(
            config.base_url, timeout=config.timeout, verbose=config.verbose
        )
        self.transport = FlittTransport(config, self.http)

    # -- plumbing -----------------------------------------------------------

    def _call(self, path: str, params: dict[str, t.Any]) -> dict[str, t.Any]:
        """Sign and POST ``{"request": {...}}``; return the ``response``
        object. A ``failure`` body raises :class:`APIError` even on HTTP 200.
        POSTs are never retried automatically."""
        return self.transport.call(path, params)

    # -- payments -----------------------------------------------------------

    def create_payment(
        self,
        *,
        amount: Decimal | str | int,
        currency: str = "GEL",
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
    ) -> Payment:
        """Hosted checkout. Redirect the customer to ``checkout_url``.

        ``order_id`` is yours and must be unique; it is also what makes a
        manual retry after a timeout safe to reconcile (call
        :meth:`get_payment` first). ``save_card=True`` sets
        ``required_rectoken=Y`` - the token arrives in the **callback**
        (``rectoken``). ``extra`` passes any other documented scalar
        parameter (it cannot override security-relevant ones)."""
        params = build_checkout_params(
            amount=amount,
            currency=currency,
            order_id=order_id,
            order_desc=order_desc,
            callback_url=callback_url,
            response_url=response_url,
            cancel_url=cancel_url,
            pre_auth=pre_auth,
            save_card=save_card,
            lifetime=lifetime,
            lang=lang,
            merchant_data=merchant_data,
            sender_email=sender_email,
            payment_systems=payment_systems,
            payment_method=payment_method,
            extra=extra,
        )
        data = self._call("/api/checkout/url", params)
        return payment_from_checkout(
            data,
            order_id=params["order_id"],
            amount=amount,
            currency=params["currency"],
        )

    def get_payment(self, order_id: str) -> Payment:
        data = self._call("/api/status/order_id", build_status_params(order_id))
        return payment_from_response(data, order_id)

    def capture_payment(
        self, order_id: str, *, currency: str = "GEL", amount: Decimal | str | int
    ) -> Payment:
        """Capture a ``pre_auth`` hold. Flitt allows a single capture per
        order (full = the order's ``actual_amount``; a partial capture
        releases the remainder). ``amount`` is required by the API, so it is
        required here. Retrying with the same amount is safe (documented)."""
        data = self._call(
            "/api/capture/order_id", build_capture_params(order_id, currency, amount)
        )
        return payment_from_capture(
            data, order_id=order_id, amount=amount, currency=currency
        )

    def refund_payment(
        self,
        order_id: str,
        *,
        amount: Decimal | str | int,
        currency: str = "GEL",
        reverse_id: str | None = None,
    ) -> Refund:
        """Reverse (refund) an approved order. Multiple partial reversals are
        allowed up to ``actual_amount``. ``reverse_id`` is Flitt's idempotency
        key: a fresh one is generated and returned as ``Refund.id``; after a
        network error, call again **with the same** ``reverse_id`` so the
        reversal cannot be applied twice."""
        rid = resolve_reverse_id(reverse_id)
        value = to_decimal(amount)
        data = self._call(
            "/api/reverse/order_id",
            build_reverse_params(order_id, rid, currency, value),
        )
        return refund_from_reverse(
            data, order_id=order_id, reverse_id=rid, amount=value
        )

    def pay_with_saved_card(
        self,
        *,
        rectoken: str,
        amount: Decimal | str | int,
        order_id: str,
        order_desc: str,
        currency: str = "GEL",
    ) -> Payment:
        """Host-to-host charge of a saved card (``/api/recurring``): no
        customer present, so no 3DS. Must be enabled by Flitt for production.
        Never retried automatically - on timeout, reconcile with
        :meth:`get_payment` using the same ``order_id``."""
        data = self._call(
            "/api/recurring/",
            build_recurring_params(
                rectoken=rectoken,
                amount=amount,
                order_id=order_id,
                order_desc=order_desc,
                currency=currency,
            ),
        )
        return payment_from_response(data, order_id)

    # -- installments (TBC only) ---------------------------------------------

    def create_installment(
        self,
        *,
        amount: Decimal | str | int,
        order_id: str,
        order_desc: str,
        callback_url: str | None = None,
        response_url: str | None = None,
        bank: str = "tbc",
        currency: str = "GEL",
        merchant_data: str | None = None,
    ) -> Installment:
        """TBC installments via Flitt checkout (redirect only). Flitt
        documents a 50 GEL minimum and lets the customer pick the period on
        the TBC page. ``bank='x'`` is the demo bank for testing."""
        check_installment_request(bank, amount, currency)
        pay = self.create_payment(
            amount=amount,
            currency=currency,
            order_id=order_id,
            merchant_data=merchant_data,
            order_desc=order_desc,
            callback_url=callback_url,
            response_url=response_url,
            payment_systems="installments",
            payment_method=bank,
        )
        return installment_from_checkout(pay)

    @staticmethod
    def is_installment_available(
        amount: Decimal | str | int, currency: str = "GEL"
    ) -> bool:
        """Flitt documents a 50 GEL minimum for installments."""
        return is_installment_available(amount, currency)

    def get_installment(self, order_id: str) -> Installment:
        return installment_from_payment(self.get_payment(order_id))

    # -- callbacks ------------------------------------------------------------

    def parse_callback(
        self, body: bytes | str, headers: t.Mapping[str, str] | None = None
    ) -> CallbackEvent:
        """Verify the Flitt signature carried **inside** the payload and
        return the event. Accepts JSON (default) or form-encoded bodies."""
        return _callbacks.parse_callback(
            body,
            secret_key=self.config.secret_key.reveal(),
            merchant_id=self.config.merchant_id,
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
        """Verify, optionally re-fetch the order (default; authoritative),
        and reject duplicates. Flitt considers the callback delivered on
        HTTP 200 and retries otherwise (2s, 1m, 5m, 10m, 1h, 24h), so answer
        200 after success **and** after ``DuplicateCallbackError``."""
        event = self.parse_callback(body, headers)
        if verify_with_api:
            payment = self.get_payment(event.resource_id)  # type: ignore[arg-type]
        else:
            payment = _callbacks.payment_from_callback(event)
        _callbacks.check_paid_amount(payment, expected_amount, expected_currency)
        ensure_new(store, event.event_id)
        return payment
