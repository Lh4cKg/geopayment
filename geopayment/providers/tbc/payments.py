"""TBC Checkout (E-Commerce) API client - ``/v1/tpay``.

Implements the documented operations of
https://developers.tbcbank.ge/docs/checkout-api-overview :
create / get / cancel(+partial refund) / complete pre-auth / recurring
execute / delete saved card, plus callback handling.
"""

from __future__ import annotations

import json
import re
import typing as t
from dataclasses import dataclass
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.auth import TokenCache, read_access_token
from geopayment.core.callbacks import CallbackStore, ensure_new
from geopayment.core.exceptions import (
    APIError,
    AuthenticationError,
    ConfigurationError,
    ValidationError,
)
from geopayment.core.http import HTTPClient
from geopayment.core.models import CallbackEvent, Payment, Refund
from geopayment.core.money import parse_decimal, to_decimal
from geopayment.core.secrets import Secret, read_env
from geopayment.core.status import PaymentStatus

__all__ = [
    "TBCPaymentsConfig",
    "TBCPaymentsClient",
    "TBCPaymentMethod",
    "map_payment_status",
]

DEFAULT_BASE_URL = "https://api.tbcbank.ge"
CURRENCIES = frozenset({"GEL", "USD", "EUR"})
MMYY_PATTERN = re.compile(r"^(0[1-9]|1[0-2])\d{2}$")


class TBCPaymentMethod:
    """Codes accepted in ``methods`` (docs: /docs/payment-methods)."""

    WEB_QR = 4  # also BNPL; needs activation
    CARD = 5  # active by default
    INTERNET_BANK = 7  # needs activation
    INSTALLMENT = 8  # GEL only; needs campaignID/MerchantKey
    APPLE_PAY = 9  # needs activation
    GOOGLE_PAY = 14  # needs activation

    ALL = frozenset({4, 5, 7, 8, 9, 14})


STATUS_MAP = {
    "created": PaymentStatus.CREATED,
    "processing": PaymentStatus.PENDING,
    "succeeded": PaymentStatus.SUCCEEDED,
    "failed": PaymentStatus.FAILED,
    "expired": PaymentStatus.EXPIRED,
    "waitingconfirm": PaymentStatus.AUTHORIZED,
    "cancelpaymentprocessing": PaymentStatus.PENDING,
    "paymentcompletionprocessing": PaymentStatus.PENDING,
    "returned": PaymentStatus.REFUNDED,
    "partialreturned": PaymentStatus.PARTIALLY_REFUNDED,
}


def map_payment_status(value: str | None) -> PaymentStatus:
    if not value:
        return PaymentStatus.UNKNOWN
    return STATUS_MAP.get(value.lower(), PaymentStatus.UNKNOWN)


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


def check_ascii(name: str, value: str | None, max_len: int) -> None:
    if value is None:
        return
    if len(value) > max_len or not value.isascii():
        raise ValidationError(f"{name} must be ASCII, max {max_len} chars")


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
        self._tokens = TokenCache(self._fetch_token)

    # -- auth ---------------------------------------------------------------

    def _fetch_token(self) -> tuple[str, float]:
        try:
            res = self.http.request(
                "POST",
                "/v1/tpay/access-token",
                headers={
                    "apikey": self.config.api_key.reveal(),
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret.reveal(),
                },
            )
        except AuthenticationError:
            raise
        except APIError as e:
            if e.status_code == 400:  # docs: wrong client_id/secret -> 400
                raise AuthenticationError(
                    "TBC rejected client_id/client_secret",
                    status_code=400,
                    code=e.code,
                    body=e.body,
                ) from None
            raise
        token, data = read_access_token(res)
        return token, float(data.get("expires_in") or 86400)  # seconds

    def _call(self, method: str, path: str, *, json: t.Any = None) -> t.Any:
        """Authenticated call (one transparent retry after a 401, see
        :meth:`TokenCache.call`)."""

        def send(token: str):
            headers = {
                "apikey": self.config.api_key.reveal(),
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
            if json is not None:
                headers["Content-Type"] = "application/json"
            return self.http.request(method, path, json=json, headers=headers)

        res = self._tokens.call(send)
        body = res.json()
        if isinstance(body, dict):
            code = body.get("httpStatusCode")
            if isinstance(code, int) and code >= 400:
                raise APIError(
                    f"Provider reported error {code}",
                    status_code=code,
                    body={"developerMessage": body.get("developerMessage")},
                    response=res,
                )
        return body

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
        language: t.Literal["KA", "EN", "ka", "en"] | None = None,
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
        total = to_decimal(amount)
        return self._create(
            total,
            currency,
            return_url,
            callback_url,
            description,
            methods,
            pre_auth,
            save_card,
            save_card_to_date,
            language,
            merchant_payment_id,
            expiration_minutes,
            skip_info_message,
            extra,
            extra2,
        )

    def create_card_registration(
        self,
        *,
        currency: str,
        return_url: str,
        save_card_to_date: str | None = None,
        **kw: t.Any,
    ) -> Payment:
        """Zero-amount payment that only saves the card (``saveCard``);
        requires bank enablement. Returns ``recId`` in ``raw``."""
        return self._create(
            Decimal("0"),
            currency,
            return_url,
            kw.pop("callback_url", None),
            kw.pop("description", None),
            kw.pop("methods", None),
            False,
            True,
            save_card_to_date,
            kw.pop("language", None),
            kw.pop("merchant_payment_id", None),
            kw.pop("expiration_minutes", None),
            kw.pop("skip_info_message", None),
            kw.pop("extra", None),
            kw.pop("extra2", None),
        )

    def _create(
        self,
        total,
        currency,
        return_url,
        callback_url,
        description,
        methods,
        pre_auth,
        save_card,
        save_card_to_date,
        language,
        merchant_payment_id,
        expiration_minutes,
        skip_info_message,
        extra,
        extra2,
    ) -> Payment:
        currency = validation.currency(currency, CURRENCIES)
        validation.require_https(return_url, "return_url", error=ValidationError)
        check_ascii("extra", extra, 25)
        check_ascii("extra2", extra2, 52)
        if description is not None and len(description) > 30:
            raise ValidationError("description must be at most 30 characters")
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
                    "save_card is not allowed with WebQR, Apple Pay or " "Installments"
                )
        if save_card_to_date is not None and not MMYY_PATTERN.match(save_card_to_date):
            raise ValidationError("save_card_to_date must be MMYY")
        if language is not None and language.upper() not in ("KA", "EN"):
            raise ValidationError("language must be 'KA' or 'EN'")

        body: dict[str, t.Any] = {
            "amount": {"currency": currency, "total": float(total)},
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
        body = {"amount": float(to_decimal(amount))} if amount is not None else {}
        self._call(
            "POST",
            f"/v1/tpay/payments/{validation.identifier(payment_id)}/cancel",
            json=body,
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
        body = {"amount": float(to_decimal(amount))} if amount is not None else {}
        data = self._call(
            "POST",
            f"/v1/tpay/payments/{validation.identifier(payment_id)}/completion",
            json=body,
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
        currency = validation.currency(currency, CURRENCIES)
        check_ascii("extra", extra, 25)
        check_ascii("extra2", extra2, 52)
        body: dict[str, t.Any] = {
            "money": {"amount": float(to_decimal(amount)), "currency": currency},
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
        try:
            data = json.loads(body)
        except (TypeError, ValueError):
            raise ValidationError("callback body is not valid JSON") from None
        pid = data.get("PaymentId") if isinstance(data, dict) else None
        if not isinstance(pid, str) or not pid:
            raise ValidationError("callback has no PaymentId")
        validation.identifier(pid)
        return CallbackEvent(
            provider=self.name, event_id=f"tbc:{pid}", resource_id=pid, payload=data
        )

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

    # -- helpers ------------------------------------------------------------
