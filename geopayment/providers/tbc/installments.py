"""TBC Online Installments API (``/v1/online-installments``).

https://developers.tbcbank.ge/reference/online-installments-api-reference

There are **no callbacks** in this API: merchants poll
:meth:`~TBCInstallmentsClient.get_installment` or
:meth:`~TBCInstallmentsClient.list_status_changes` and then acknowledge with
:meth:`~TBCInstallmentsClient.sync_status_changes`.

"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from decimal import Decimal

from geopayment.core import validation
from geopayment.core.exceptions import ConfigurationError
from geopayment.core.http import HTTPClient
from geopayment.core.models import Installment
from geopayment.core.secrets import Secret
from geopayment.providers.tbc.builders import (
    build_installment_body,
    build_status_changes_body,
    build_sync_body,
    installment_from_created,
    installment_from_status,
    merchant_body,
    parse_status_changes,
)
from geopayment.providers.tbc.constants import PRODUCTION_BASE_URL, TEST_BASE_URL
from geopayment.providers.tbc.schemas import (
    InstallmentProductDict,
    TBCInstallmentProduct,
)
from geopayment.providers.tbc.status import map_installment_status
from geopayment.providers.tbc.transport import TBCInstallmentsTransport

# Names that used to be defined here; kept importable from this module.
from geopayment.providers.tbc.status import (  # noqa: F401  isort: skip
    INSTALLMENT_STATUS_MAP as STATUS_MAP,
)

__all__ = [
    "TBCInstallmentsConfig",
    "TBCInstallmentsClient",
    "TBCInstallmentProduct",
    "map_installment_status",
    "TEST_BASE_URL",
    "PRODUCTION_BASE_URL",
]


@dataclass
class TBCInstallmentsConfig:
    api_key: Secret  # developer-app key (OAuth client id)
    api_secret: Secret  # developer-app secret
    merchant_key: str
    campaign_id: str | None = None
    base_url: str = TEST_BASE_URL  # sandbox by default; opt in to production
    timeout: float | tuple[float, float] = (3.05, 15)
    verbose: bool = False

    def __post_init__(self) -> None:
        self.api_key = Secret(self.api_key)
        self.api_secret = Secret(self.api_secret)
        if not (self.api_key and self.api_secret and self.merchant_key):
            raise ConfigurationError(
                "api_key, api_secret and merchant_key are required"
            )
        validation.require_https(self.base_url, "base_url")


class TBCInstallmentsClient:
    name = "tbc-installments"

    def __init__(
        self, config: TBCInstallmentsConfig, *, http: HTTPClient | None = None
    ) -> None:
        self.config = config
        self.http = http or HTTPClient(
            config.base_url, timeout=config.timeout, verbose=config.verbose
        )
        self.transport = TBCInstallmentsTransport(config, self.http)
        self._tokens = self.transport.tokens

    def _fetch_token(self) -> tuple[str, float]:
        return self.transport.fetch_token()

    def _call(self, method: str, path: str, body: dict[str, t.Any]):
        return self.transport.call(method, path, body)

    # -- operations ---------------------------------------------------------

    def create_installment(
        self,
        *,
        products: t.Sequence[
            TBCInstallmentProduct | InstallmentProductDict | dict[str, t.Any]
        ],
        invoice_id: str | None = None,
        campaign_id: str | None = None,
        price_total: Decimal | str | None = None,
    ) -> Installment:
        """Initiate an application; redirect the customer to
        ``checkout_url``. GEL only. Not retried automatically.

        ``priceTotal`` must equal "the sum of all product prices" (docs). By
        default it is the sum of each product's ``price`` (matching TBC's
        example); pass ``price_total`` explicitly if your ``price``
        values are per-unit and quantity > 1 - this is sandbox-unverified.
        """
        body, total = build_installment_body(
            merchant_key=self.config.merchant_key,
            products=products,
            campaign_id=campaign_id or self.config.campaign_id,
            invoice_id=invoice_id,
            price_total=price_total,
        )
        res = self._call("POST", "/v1/online-installments/applications", body)
        location = res.headers.get("location") or res.headers.get("Location")
        return installment_from_created(
            res.json() or {}, location, total, res.status_code
        )

    def get_installment(self, session_id: str) -> Installment:
        """Documented as ``GET`` with a JSON body (``merchantKey``)."""
        sid = validation.parse_uuid(session_id, "session_id")
        res = self._call(
            "GET",
            f"/v1/online-installments/applications/{sid}/status",
            merchant_body(self.config.merchant_key),
        )
        return installment_from_status(res.json() or {}, sid)

    def confirm_installment(self, session_id: str) -> None:
        """Merchant confirms the goods are available (status 5 -> disbursal).
        Only call when the status is 'waiting for merchant' (5)."""
        sid = validation.parse_uuid(session_id, "session_id")
        self._call(
            "POST",
            f"/v1/online-installments/applications/{sid}/confirm",
            merchant_body(self.config.merchant_key),
        )

    def cancel_installment(self, session_id: str) -> None:
        sid = validation.parse_uuid(session_id, "session_id")
        self._call(
            "POST",
            f"/v1/online-installments/applications/{sid}/cancel",
            merchant_body(self.config.merchant_key),
        )

    def list_status_changes(self, *, take: int | None = None) -> dict[str, t.Any]:
        """Returns ``{'synchronization_request_id', 'total_count',
        'changes': [Installment...], 'raw'}``. Acknowledge with
        :meth:`sync_status_changes` once your system has stored them."""
        body = build_status_changes_body(self.config.merchant_key, take)
        res = self._call(
            "GET",
            "/v1/online-installments/merchant/applications/status-changes",
            body,
        )
        return parse_status_changes(res.json() or {})

    def sync_status_changes(
        self, synchronization_request_id: str | None = None
    ) -> None:
        self._call(
            "POST",
            "/v1/online-installments/merchant/applications/status-changes-sync",
            build_sync_body(self.config.merchant_key, synchronization_request_id),
        )
