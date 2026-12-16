"""TBC Checkout (E-Commerce) API client - ``/v1/tpay``.

Implements the documented operations of
https://developers.tbcbank.ge/docs/checkout-api-overview :
create / get / cancel(+partial refund) / complete pre-auth / recurring
execute / delete saved card, plus callback handling.
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.callbacks import CallbackStore, ensure_new
from geopayment.core.exceptions import ConfigurationError
from geopayment.core.http import HTTPClient
from geopayment.core.models import CallbackEvent, Payment, Refund
from geopayment.core.money import to_decimal
from geopayment.core.secrets import Secret, read_env
from geopayment.providers.tbc import callbacks as _callbacks
from geopayment.providers.tbc.builders import (
    build_amount_body,
    build_payment_body,
    build_saved_card_payment_body,
    payment_from_response,
)
from geopayment.providers.tbc.constants import DEFAULT_BASE_URL, Language
from geopayment.providers.tbc.status import map_payment_status
from geopayment.providers.tbc.transport import TBCPaymentsTransport

# Names that used to be defined here; kept importable from this module.
from geopayment.providers.tbc.builders import check_ascii  # noqa: F401  isort: skip
from geopayment.providers.tbc.constants import (  # noqa: F401  isort: skip
    CURRENCIES,
    MMYY_PATTERN,
    TBCPaymentMethod,
)
from geopayment.providers.tbc.status import (  # noqa: F401  isort: skip
    PAYMENT_STATUS_MAP as STATUS_MAP,
)

__all__ = [
    "TBCPaymentsConfig",
    "TBCPaymentsClient",
    "TBCPaymentMethod",
    "map_payment_status",
]


@dataclass
class TBCPaymentsConfig:
    api_key: Secret  # developer-app key, sent as ``apikey`` header
    client_id: str  # merchant client_id
    client_secret: Secret
    base_url: str = DEFAULT_BASE_URL
    timeout: float | tuple[float, float] = (3.05, 15)
    verbose: bool = False

    def __post_init__(self) -> None:
        self.api_key = Secret(self.api_key)
        self.client_secret = Secret(self.client_secret)
        if not (self.api_key and self.client_id and self.client_secret):
            raise ConfigurationError(
                "api_key, client_id and client_secret are required"
            )
        validation.require_https(self.base_url, "base_url")

    @classmethod
    def from_env(cls, prefix: str = "TBC_") -> "TBCPaymentsConfig":
        """Reads ``TBC_API_KEY``, ``TBC_CLIENT_ID``, ``TBC_CLIENT_SECRET``."""
        env = read_env(prefix, "api_key", "client_id", "client_secret")
        return cls(
            api_key=Secret(env["api_key"]),
            client_id=env["client_id"],
            client_secret=Secret(env["client_secret"]),
        )


class TBCPaymentsClient:
    """Card and other e-commerce payments through TBC Checkout.

    Capabilities: card payments, refunds (via cancel), cancellation,
    pre-authorization completion, saved cards / recurring, callbacks.
    Installments are a separate API: see ``TBCInstallmentsClient``.
    """

    name = "tbc"

    def __init__(
        self, config: TBCPaymentsConfig, *, http: HTTPClient | None = None
    ) -> None:
        self.config = config
        self.http = http or HTTPClient(
            config.base_url, timeout=config.timeout, verbose=config.verbose
        )
        self.transport = TBCPaymentsTransport(config, self.http)
        self._tokens = self.transport.tokens

    # -- auth / transport ---------------------------------------------------

    def _fetch_token(self) -> tuple[str, float]:
        return self.transport.fetch_token()

    def _call(self, method: str, path: str, *, json: t.Any = None) -> t.Any:
        return self.transport.call(method, path, json=json)

    # -- payments -----------------------------------------------------------

    def create_payment(
        self,
        *,
        amount: Decimal | str | int,
        currency: str,
        return_url: str,
        callback_url: str | None = None,
        description: str | None = None,
        methods: t.Iterable[int] | None = None,
        pre_auth: bool = False,
        save_card: bool = False,
        save_card_to_date: str | None = None,
        language: Language | None = None,
        merchant_payment_id: str | None = None,
        expiration_minutes: int | None = None,
        skip_info_message: bool | None = None,
        extra: str | None = None,
        extra2: str | None = None,
    ) -> Payment:
        """Create a payment and return it with ``checkout_url`` to redirect
        the customer to. Never retried automatically (not idempotent):
        after a timeout, check with the ``merchant_payment_id`` you issued
        before creating another payment.

        ``save_card`` allows a zero amount per the docs, but ``amount`` must
        be > 0 here; use :meth:`create_card_registration` for zero amounts.
        """
        body = build_payment_body(
            total=to_decimal(amount),
            currency=currency,
            return_url=return_url,
            callback_url=callback_url,
            description=description,
            methods=methods,
            pre_auth=pre_auth,
            save_card=save_card,
            save_card_to_date=save_card_to_date,
            language=language,
            merchant_payment_id=merchant_payment_id,
            expiration_minutes=expiration_minutes,
            skip_info_message=skip_info_message,
            extra=extra,
            extra2=extra2,
        )
        return payment_from_response(self._call("POST", "/v1/tpay/payments", json=body))

    def create_card_registration(
        self,
        *,
        currency: str,
        return_url: str,
        save_card_to_date: str | None = None,
        callback_url: str | None = None,
        description: str | None = None,
        methods: t.Iterable[int] | None = None,
        language: Language | None = None,
        merchant_payment_id: str | None = None,
        expiration_minutes: int | None = None,
        skip_info_message: bool | None = None,
        extra: str | None = None,
        extra2: str | None = None,
    ) -> Payment:
        """Zero-amount payment that only saves the card (``saveCard``);
        requires bank enablement. Returns ``recId`` in ``raw``."""
        body = build_payment_body(
            total=Decimal("0"),
            currency=currency,
            return_url=return_url,
            callback_url=callback_url,
            description=description,
            methods=methods,
            pre_auth=False,
            save_card=True,
            save_card_to_date=save_card_to_date,
            language=language,
            merchant_payment_id=merchant_payment_id,
            expiration_minutes=expiration_minutes,
            skip_info_message=skip_info_message,
            extra=extra,
            extra2=extra2,
        )
        return payment_from_response(self._call("POST", "/v1/tpay/payments", json=body))

    def get_payment(self, payment_id: str) -> Payment:
        """Authoritative payment state. Always use this (not the customer
        redirect) to decide whether a payment succeeded."""
        return payment_from_response(
            self._call("GET", f"/v1/tpay/payments/{validation.identifier(payment_id)}")
        )

    def cancel_payment(
        self, payment_id: str, *, amount: Decimal | str | int | None = None
    ) -> Payment:
        """Cancel/return a payment (``amount`` for a partial return).

        TBC's response has no body, so the resulting state is read back with
        :meth:`get_payment` (an extra safe GET).
        """
        self._call(
            "POST",
            f"/v1/tpay/payments/{validation.identifier(payment_id)}/cancel",
            json=build_amount_body(amount),
        )
        return self.get_payment(payment_id)

    def refund_payment(
        self, payment_id: str, *, amount: Decimal | str | int | None = None
    ) -> Refund:
        """TBC has no separate refund endpoint; refunds are ``cancel`` with
        an optional ``amount`` (docs: a partial amount may be cancelled only
        once on the transaction day; later returns go through the bank)."""
        payment = self.cancel_payment(payment_id, amount=amount)
        return Refund(
            payment_id=payment.id,
            amount=to_decimal(amount) if amount is not None else payment.amount,
            status=payment.status,
            provider_status=payment.provider_status,
            raw=payment.raw,
        )

    def capture_payment(
        self, payment_id: str, *, amount: Decimal | str | int | None = None
    ) -> Payment:
        """Complete a pre-authorized payment (within 30 days). A smaller
        ``amount`` returns the difference to the customer automatically."""
        data = self._call(
            "POST",
            f"/v1/tpay/payments/{validation.identifier(payment_id)}/completion",
            json=build_amount_body(amount),
        )
        payment = payment_from_response(data)
        payment.id = payment.id or payment_id
        return payment

    # -- saved cards / recurring -------------------------------------------

    def pay_with_saved_card(
        self,
        *,
        rec_id: str,
        amount: Decimal | str | int,
        currency: str,
        pre_auth: bool = False,
        merchant_initiated: bool = False,
        merchant_payment_id: str | None = None,
        extra: str | None = None,
        extra2: str | None = None,
    ) -> Payment:
        body = build_saved_card_payment_body(
            rec_id=rec_id,
            amount=amount,
            currency=currency,
            pre_auth=pre_auth,
            merchant_initiated=merchant_initiated,
            merchant_payment_id=merchant_payment_id,
            extra=extra,
            extra2=extra2,
        )
        return payment_from_response(
            self._call("POST", "/v1/tpay/payments/execution", json=body)
        )

    def delete_saved_card(self, rec_id: str) -> None:
        self._call("POST", f"/v1/tpay/payments/{validation.identifier(rec_id)}/delete")

    # -- callbacks ----------------------------------------------------------

    def parse_callback(
        self, body: bytes | str, headers: t.Mapping[str, str] | None = None
    ) -> CallbackEvent:
        """Parse a callback body (``{"PaymentId": "..."}``).

        TBC documents no callback signature: the body carries only the id and
        is **not** proof of payment. Never act on it directly - use
        :meth:`handle_callback` or call :meth:`get_payment`. Restrict the
        endpoint to TBC's published callback IPs in your network layer.
        """
        return _callbacks.parse_callback(body)

    def handle_callback(
        self,
        body: bytes | str,
        headers: t.Mapping[str, str] | None = None,
        *,
        store: CallbackStore | None = None,
    ) -> Payment:
        """Parse, fetch the authoritative payment state and (if ``store`` is
        given) reject repeats. Respond HTTP 200 to TBC afterwards; also on
        ``DuplicateCallbackError``. If the fetch fails nothing is recorded,
        so TBC's retry is processed normally."""
        event = self.parse_callback(body, headers)
        payment = self.get_payment(event.resource_id)  # type: ignore[arg-type]
        if payment.status.is_final:
            ensure_new(store, f"{event.event_id}:{payment.status.value}")
        return payment
