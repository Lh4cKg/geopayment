"""Credo Bank Installment Open API (``/open-api-installment/api/v1``).

https://4developers.credo.ge/apidoc/docs-site/6000023

Scope and limits - read before use:

* Only the **installment** product is publicly documented. Credo's other
  public portal (openapi.credo.ge) describes *Business Internet Banking*
  (accounts, statements, transfers); that is a different product and is NOT
  a merchant card-payment API, so nothing here touches it. No public Georgian
  Credo card-acquiring API was found, so none is implemented.
* The documentation does **not** define the meaning of ``state``,
  ``externalState`` or ``applicationStatus``. They are therefore never mapped
  to a common status: ``Installment.status`` is ``CREATED`` right after
  initiation and ``UNKNOWN`` afterwards; read ``provider_status`` / ``raw``.
* The installment endpoints are documented without authentication
  (``security: []``) and without callbacks or signatures. No ``Authorization``
  header is sent. ``orderCode`` is your own reference.
* Only a sandbox host is published. Production requires an explicit
  ``base_url`` supplied by Credo during merchant onboarding.

For Credo's server-to-server widget flow see ``widget_api.py``.
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.exceptions import (
    APIError,
    ConfigurationError,
    ValidationError,
)
from geopayment.core.http import HTTPClient
from geopayment.core.models import Installment
from geopayment.core.money import parse_decimal, to_decimal
from geopayment.core.status import InstallmentStatus

__all__ = ["CredoInstallmentsConfig", "CredoInstallmentsClient", "SANDBOX_BASE_URL"]

SANDBOX_BASE_URL = "https://openapigatewaysandbox.credo.ge"
BASE_PATH = "/open-api-installment/api/v1/installments"


@dataclass
class CredoInstallmentsConfig:
    shop_id: int
    base_url: str = SANDBOX_BASE_URL  # sandbox by default; production is opt-in
    sub_merchant_id: int | None = None
    merchant_branch_id: str | None = None
    lang: str = "en"
    timeout: float | tuple[float, float] = (3.05, 15)
    verbose: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.shop_id, int) or isinstance(self.shop_id, bool):
            raise ConfigurationError("shop_id must be an integer")
        validation.require_https(self.base_url, "base_url")


def unwrap(res: t.Any) -> tuple[dict[str, t.Any], dict[str, t.Any]]:
    """``(whole body, body["data"])`` of a Credo response."""
    body = res.json()
    if not isinstance(body, dict):
        raise APIError(
            "Credo response was not a JSON object", status_code=res.status_code
        )
    data = body.get("data")
    return body, data if isinstance(data, dict) else {}


class CredoInstallmentsClient:
    """Customer-facing flow: initiate -> (preview schedule) -> send OTP ->
    confirm OTP -> poll status. Nothing here is retried automatically."""

    name = "credo-installments"

    def __init__(
        self, config: CredoInstallmentsConfig, *, http: HTTPClient | None = None
    ) -> None:
        self.config = config
        self.http = http or HTTPClient(
            config.base_url, timeout=config.timeout, verbose=config.verbose
        )

    def create_installment(
        self,
        *,
        order_code: str,
        personal_number: str,
        products_name: str,
        total_price: Decimal | str | int,
        merchant_qr_code: str | None = None,
        lang: str | None = None,
    ) -> Installment:
        """Initiate an application. ``personal_number`` is personal data;
        it is sent but never logged or placed in exceptions. The returned
        ``Installment.id`` is Credo's ``orderId`` (needed for the OTP steps);
        ``raw['data']['installmentConditions']`` lists the allowed periods."""
        if not order_code or not products_name or not personal_number:
            raise ValidationError(
                "order_code, personal_number and products_name are required"
            )
        price = to_decimal(total_price)
        c = self.config
        body: dict[str, t.Any] = {
            "shopId": c.shop_id,
            "orderCode": str(order_code),
            "personalNumber": str(personal_number),
            "productsName": products_name,
            "totalPrice": float(price),
            "lang": lang or c.lang,
        }
        if c.sub_merchant_id is not None:
            body["subMerchantId"] = c.sub_merchant_id
        if c.merchant_branch_id:
            body["merchantBranchId"] = c.merchant_branch_id
        if merchant_qr_code:
            body["merchantQrCode"] = merchant_qr_code
        res = self.http.request("POST", f"{BASE_PATH}/order", json=body)
        raw, data = unwrap(res)
        order_id = data.get("orderId")
        if not order_id:
            # 200 without an orderId: prerequisites failed (see message/errorCode)
            raise APIError(
                "Credo did not create an application"
                + (f" ({raw.get('errorCode')})" if raw.get("errorCode") else ""),
                status_code=res.status_code,
                code=raw.get("errorCode"),
                body={
                    k: raw.get(k)
                    for k in ("message", "errorCode", "state", "externalState")
                },
            )
        return Installment(
            id=str(order_id), status=InstallmentStatus.CREATED, amount=price, raw=raw
        )

    def get_schedule(
        self, order_id: str, installment_period: int, *, lang: str | None = None
    ) -> dict[str, t.Any]:
        """Preview repayment schedule for a chosen period (months).
        Returns the ``data`` object (``standardPayments``, ``consentText`` ...)
        with the full response under ``'raw'``."""
        if not isinstance(installment_period, int) or installment_period < 1:
            raise ValidationError("installment_period must be a positive int")
        res = self.http.request(
            "GET",
            f"{BASE_PATH}/schedule",
            params={
                "OrderId": validation.parse_uuid(order_id, "order_id"),
                "InstallmentPeriod": installment_period,
                "Lang": lang or self.config.lang,
            },
        )
        raw, data = unwrap(res)
        return {**data, "raw": raw}

    def send_otp(self, order_id: str, *, lang: str | None = None) -> dict[str, t.Any]:
        """Send an SMS OTP to the customer. If no mobile number is on file,
        Credo answers with ``redirectUrl``/``redirectText`` (registration at
        ganvadeba.credo.ge) - present those to the customer."""
        res = self.http.request(
            "POST",
            f"{BASE_PATH}/otp-send",
            json={
                "orderId": validation.parse_uuid(order_id, "order_id"),
                "lang": lang or self.config.lang,
            },
        )
        raw, data = unwrap(res)
        return {**data, "raw": raw}

    def confirm_otp(
        self, order_id: str, otp_code: int | str, *, lang: str | None = None
    ) -> dict[str, t.Any]:
        """Validate the customer's OTP. Per the docs, success completes,
        approves and disburses the application - so this is not retried and
        should only be called with a code the customer actually entered."""
        code = str(otp_code)
        if not code.isdigit() or len(code) > 9:
            raise ValidationError("otp_code must be numeric")
        res = self.http.request(
            "POST",
            f"{BASE_PATH}/otp-confirm",
            json={
                "orderId": validation.parse_uuid(order_id, "order_id"),
                "otpCode": int(code),
                "lang": lang or self.config.lang,
            },
        )
        raw, data = unwrap(res)
        return {**data, "raw": raw}

    def get_installment(
        self, order_code: str, *, lang: str | None = None
    ) -> Installment:
        """Status by *your* ``order_code``. ``status`` is ``UNKNOWN``: the
        docs do not define ``applicationStatus``; use ``provider_status``."""
        if not order_code:
            raise ValidationError("order_code is required")
        res = self.http.request(
            "GET",
            f"{BASE_PATH}/order-status",
            params={
                "OrderCode": str(order_code),
                "Lang": lang or self.config.lang,
                "ShopId": self.config.shop_id,
            },
        )
        raw, data = unwrap(res)
        app = data.get("application") or {}
        status = data.get("applicationStatus")
        amount = app.get("installmentAmount")
        return Installment(
            id=str(order_code),
            status=InstallmentStatus.UNKNOWN,
            amount=parse_decimal(amount),
            provider_status=None if status is None else str(status),
            raw=raw,
        )
