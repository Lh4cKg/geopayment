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

For Credo's server-to-server widget flow see ``widget.py``.
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.exceptions import ConfigurationError
from geopayment.core.http import HTTPClient
from geopayment.core.models import Installment
from geopayment.providers.credo.builders import (
    build_order_body,
    build_order_status_params,
    build_otp_confirm_body,
    build_otp_send_body,
    build_schedule_params,
    installment_from_order,
    installment_from_status,
    unwrap_body,
)
from geopayment.providers.credo.constants import (
    BASE_PATH,
    DEFAULT_LANG,
    SANDBOX_BASE_URL,
)

__all__ = ["CredoInstallmentsConfig", "CredoInstallmentsClient", "SANDBOX_BASE_URL"]


@dataclass
class CredoInstallmentsConfig:
    shop_id: int
    base_url: str = SANDBOX_BASE_URL  # sandbox by default; production is opt-in
    sub_merchant_id: int | None = None
    merchant_branch_id: str | None = None
    lang: str = DEFAULT_LANG
    timeout: float | tuple[float, float] = (3.05, 15)
    verbose: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.shop_id, int) or isinstance(self.shop_id, bool):
            raise ConfigurationError("shop_id must be an integer")
        validation.require_https(self.base_url, "base_url")


def unwrap(res: t.Any) -> tuple[dict[str, t.Any], dict[str, t.Any]]:
    """``(whole body, body["data"])`` of a Credo response."""
    return unwrap_body(res.json(), res.status_code)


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
        c = self.config
        body, price = build_order_body(
            shop_id=c.shop_id,
            order_code=order_code,
            personal_number=personal_number,
            products_name=products_name,
            total_price=total_price,
            lang=lang or c.lang,
            sub_merchant_id=c.sub_merchant_id,
            merchant_branch_id=c.merchant_branch_id,
            merchant_qr_code=merchant_qr_code,
        )
        res = self.http.request("POST", f"{BASE_PATH}/order", json=body)
        raw, data = unwrap(res)
        return installment_from_order(raw, data, price, res.status_code)

    def get_schedule(
        self, order_id: str, installment_period: int, *, lang: str | None = None
    ) -> dict[str, t.Any]:
        """Preview repayment schedule for a chosen period (months).
        Returns the ``data`` object (``standardPayments``, ``consentText`` ...)
        with the full response under ``'raw'``."""
        res = self.http.request(
            "GET",
            f"{BASE_PATH}/schedule",
            params=build_schedule_params(
                order_id, installment_period, lang or self.config.lang
            ),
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
            json=build_otp_send_body(order_id, lang or self.config.lang),
        )
        raw, data = unwrap(res)
        return {**data, "raw": raw}

    def confirm_otp(
        self, order_id: str, otp_code: int | str, *, lang: str | None = None
    ) -> dict[str, t.Any]:
        """Validate the customer's OTP. Per the docs, success completes,
        approves and disburses the application - so this is not retried and
        should only be called with a code the customer actually entered."""
        res = self.http.request(
            "POST",
            f"{BASE_PATH}/otp-confirm",
            json=build_otp_confirm_body(order_id, otp_code, lang or self.config.lang),
        )
        raw, data = unwrap(res)
        return {**data, "raw": raw}

    def get_installment(
        self, order_code: str, *, lang: str | None = None
    ) -> Installment:
        """Status by *your* ``order_code``. ``status`` is ``UNKNOWN``: the
        docs do not define ``applicationStatus``; use ``provider_status``."""
        res = self.http.request(
            "GET",
            f"{BASE_PATH}/order-status",
            params=build_order_status_params(
                order_code, lang or self.config.lang, self.config.shop_id
            ),
        )
        raw, data = unwrap(res)
        return installment_from_status(order_code, raw, data)
