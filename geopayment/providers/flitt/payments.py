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

import json
import typing as t
import uuid
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import parse_qsl

from geopayment.core import validation
from geopayment.core.callbacks import CallbackStore, ensure_new
from geopayment.core.exceptions import (
    APIError,
    ConfigurationError,
    SignatureVerificationError,
    ValidationError,
)
from geopayment.core.http import HTTPClient
from geopayment.core.models import (
    CallbackEvent,
    Installment,
    Payment,
    Refund,
)
from geopayment.core.money import (
    from_minor_units,
    parse_decimal,
    to_decimal,
    to_minor_units,
)
from geopayment.core.secrets import Secret
from geopayment.core.security import check_expected
from geopayment.core.status import InstallmentStatus, PaymentStatus
from geopayment.providers.flitt import signature as sig

__all__ = [
    "FlittPaymentsConfig",
    "FlittPaymentsClient",
    "map_payment_status",
    "map_installment_status",
    "BASE_URL",
]

BASE_URL = "https://pay.flitt.com"
VERSION = "1.0.1"
ORDER_ID_MAX = 1024  # documented length of order_id
INSTALLMENT_BANKS = ("tbc", "x")  # 'x' = demo bank, testing only
INSTALLMENT_MIN_AMOUNT = Decimal("50")  # GEL, documented by Flitt

PAYMENT_STATUS = {
    "created": PaymentStatus.PENDING,
    "processing": PaymentStatus.PENDING,
    "approved": PaymentStatus.SUCCEEDED,
    "declined": PaymentStatus.FAILED,
    "expired": PaymentStatus.EXPIRED,
    "reversed": PaymentStatus.REFUNDED,
}
INSTALLMENT_STATUS = {
    "created": InstallmentStatus.PENDING,
    "processing": InstallmentStatus.PENDING,
    "approved": InstallmentStatus.CONFIRMED,
    "declined": InstallmentStatus.REJECTED,
    "expired": InstallmentStatus.EXPIRED,
    "reversed": InstallmentStatus.CANCELLED,
}


def map_payment_status(
    order_status: t.Any, data: t.Mapping[str, t.Any] | None = None
) -> PaymentStatus:
    status = PAYMENT_STATUS.get(str(order_status).lower(), PaymentStatus.UNKNOWN)
    # `reversal_amount` is the total of all reversals; a still-"approved"
    # order with a positive reversal total is partially refunded.
    if status is PaymentStatus.SUCCEEDED and data:
        if (parse_decimal(data.get("reversal_amount")) or 0) > 0:
            return PaymentStatus.PARTIALLY_REFUNDED
    return status


def map_installment_status(order_status: t.Any) -> InstallmentStatus:
    return INSTALLMENT_STATUS.get(str(order_status).lower(), InstallmentStatus.UNKNOWN)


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


def minor_to_decimal(value: t.Any) -> Decimal | None:
    """Flitt amounts are integer minor units (``"1000"`` -> ``10.00``)."""
    minor = parse_decimal(value)
    return None if minor is None else from_minor_units(minor)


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

    # -- plumbing -----------------------------------------------------------

    def _call(self, path: str, params: dict[str, t.Any]) -> dict[str, t.Any]:
        """Sign and POST ``{"request": {...}}``; return the ``response``
        object. A ``failure`` body raises :class:`APIError` even on HTTP 200.
        POSTs are never retried automatically."""
        body = {k: v for k, v in params.items() if v is not None}
        body["merchant_id"] = self.config.merchant_id
        body["version"] = VERSION
        body["signature"] = sig.sign(self.config.secret_key.reveal(), body)
        res = self.http.request(
            "POST",
            path,
            json={"request": body},
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        payload = res.json()
        data = payload.get("response") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise APIError(
                'Flitt response had no "response" object', status_code=res.status_code
            )
        if data.get("response_status") != "success":
            code = data.get("error_code")
            raise APIError(
                f"Flitt error {code}" if code else "Flitt request failed",
                status_code=res.status_code,
                code=None if code is None else str(code),
                body={
                    k: data.get(k)
                    for k in ("error_code", "error_message", "request_id")
                },
            )
        if self.config.verify_responses and data.get("signature"):
            sig.verify(self.config.secret_key.reveal(), data)
        return data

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
        params: dict[str, t.Any] = {
            "order_id": validation.text(order_id, "order_id", ORDER_ID_MAX),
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
            if key in params or key in (
                "merchant_id",
                "signature",
                "version",
                "rectoken",
            ):
                raise ValidationError(f"extra cannot set {key!r}")
            params[key] = value
        data = self._call("/api/checkout/url", params)
        url = data.get("checkout_url")
        if not url:
            raise APIError("Flitt response had no checkout_url")
        pid = data.get("payment_id")
        return Payment(
            id=params["order_id"],
            status=PaymentStatus.CREATED,
            amount=to_decimal(amount),
            currency=params["currency"],
            checkout_url=url,
            provider_status=None,
            raw={**data, "payment_id": None if pid is None else str(pid)},
        )

    def get_payment(self, order_id: str) -> Payment:
        data = self._call(
            "/api/status/order_id",
            {"order_id": validation.text(order_id, "order_id", ORDER_ID_MAX)},
        )
        return payment_from_response(data, order_id)

    def capture_payment(
        self, order_id: str, *, currency: str = "GEL", amount: Decimal | str | int
    ) -> Payment:
        """Capture a ``pre_auth`` hold. Flitt allows a single capture per
        order (full = the order's ``actual_amount``; a partial capture
        releases the remainder). ``amount`` is required by the API, so it is
        required here. Retrying with the same amount is safe (documented)."""
        data = self._call(
            "/api/capture/order_id",
            {
                "order_id": validation.text(order_id, "order_id", ORDER_ID_MAX),
                "currency": validation.currency(currency),
                "amount": to_minor_units(amount),
            },
        )
        status = data.get("capture_status")
        return Payment(
            id=order_id,
            status=(
                PaymentStatus.SUCCEEDED
                if status == "captured"
                else PaymentStatus.UNKNOWN
            ),
            amount=to_decimal(amount),
            currency=currency.upper(),
            provider_status=None if status is None else str(status),
            raw=data,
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
        rid = reverse_id or str(uuid.uuid4())
        value = to_decimal(amount)
        data = self._call(
            "/api/reverse/order_id",
            {
                "order_id": validation.text(order_id, "order_id", ORDER_ID_MAX),
                "reverse_id": rid,
                "currency": validation.currency(currency),
                "amount": to_minor_units(value),
            },
        )
        status = data.get("reverse_status")
        mapped = {
            "approved": PaymentStatus.REFUNDED,
            "declined": PaymentStatus.FAILED,
            "processing": PaymentStatus.PENDING,
            "created": PaymentStatus.PENDING,
        }.get(str(status).lower(), PaymentStatus.UNKNOWN)
        return Refund(
            id=data.get("reverse_id") or rid,
            payment_id=order_id,
            amount=minor_to_decimal(data.get("reversal_amount")) or value,
            status=mapped,
            provider_status=None if status is None else str(status),
            raw=data,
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
        if not isinstance(rectoken, str) or not rectoken:
            raise ValidationError("rectoken is required")
        data = self._call(
            "/api/recurring/",
            {
                "order_id": validation.text(order_id, "order_id", ORDER_ID_MAX),
                "order_desc": order_desc,
                "amount": to_minor_units(amount),
                "currency": validation.currency(currency),
                "rectoken": rectoken,
            },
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
        if bank not in INSTALLMENT_BANKS:
            raise ValidationError(
                'Flitt installments support only bank="tbc" (or "x" in test '
                "mode); BOG and Credo are not available through Flitt"
            )
        if not self.is_installment_available(amount, currency):
            raise ValidationError(
                f"Flitt installments need at least {INSTALLMENT_MIN_AMOUNT} GEL"
            )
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
        return Installment(
            id=pay.id,
            status=InstallmentStatus.CREATED,
            amount=pay.amount,
            checkout_url=pay.checkout_url,
            raw=pay.raw,
        )

    @staticmethod
    def is_installment_available(
        amount: Decimal | str | int, currency: str = "GEL"
    ) -> bool:
        """Flitt documents a 50 GEL minimum for installments."""
        return (
            currency.upper() == "GEL" and to_decimal(amount) >= INSTALLMENT_MIN_AMOUNT
        )

    def get_installment(self, order_id: str) -> Installment:
        pay = self.get_payment(order_id)
        return Installment(
            id=pay.id,
            status=map_installment_status(pay.provider_status),
            amount=pay.amount,
            provider_status=pay.provider_status,
            raw=pay.raw,
        )

    # -- callbacks ------------------------------------------------------------

    def parse_callback(
        self, body: bytes | str, headers: t.Mapping[str, str] | None = None
    ) -> CallbackEvent:
        """Verify the Flitt signature carried **inside** the payload and
        return the event. Accepts JSON (default) or form-encoded bodies."""
        text = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            data = (
                dict(parse_qsl(text, keep_blank_values=True))
                if isinstance(text, str) and "=" in text
                else None
            )
        if not isinstance(data, dict):
            raise ValidationError("callback body is not a JSON/form object")
        if isinstance(data.get("response"), dict):  # tolerate wrapped form
            data = data["response"]
        sig.verify(self.config.secret_key.reveal(), data)
        if str(data.get("merchant_id")) != str(self.config.merchant_id):
            raise SignatureVerificationError("callback merchant_id mismatch")
        order_id = data.get("order_id")
        if not isinstance(order_id, str) or not order_id:
            raise ValidationError("callback has no order_id")
        event_id = ":".join(
            str(data.get(k) or "")
            for k in (
                "order_id",
                "order_status",
                "tran_type",
                "reversal_amount",
                "payment_id",
            )
        )
        return CallbackEvent(
            provider=self.name,
            event_id=f"flitt:{event_id}",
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
        """Verify, optionally re-fetch the order (default; authoritative),
        and reject duplicates. Flitt considers the callback delivered on
        HTTP 200 and retries otherwise (2s, 1m, 5m, 10m, 1h, 24h), so answer
        200 after success **and** after ``DuplicateCallbackError``."""
        event = self.parse_callback(body, headers)
        if verify_with_api:
            payment = self.get_payment(event.resource_id)  # type: ignore[arg-type]
        else:
            payment = payment_from_response(event.payload, event.resource_id)
        if payment.status is PaymentStatus.SUCCEEDED:
            check_expected(
                payment.amount, payment.currency, expected_amount, expected_currency
            )
        ensure_new(store, event.event_id)
        return payment
