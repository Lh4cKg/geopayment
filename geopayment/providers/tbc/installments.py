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
from geopayment.core.auth import TokenCache, basic_auth_header, read_access_token
from geopayment.core.exceptions import (
    APIError,
    ConfigurationError,
    ValidationError,
)
from geopayment.core.http import HTTPClient
from geopayment.core.models import Installment
from geopayment.core.money import parse_decimal, to_decimal
from geopayment.core.secrets import Secret
from geopayment.core.status import InstallmentStatus

__all__ = [
    "TBCInstallmentsConfig",
    "TBCInstallmentsClient",
    "TBCInstallmentProduct",
    "map_installment_status",
    "TEST_BASE_URL",
    "PRODUCTION_BASE_URL",
]

TEST_BASE_URL = "https://test-api.tbcbank.ge"
PRODUCTION_BASE_URL = "https://api.tbcbank.ge"

# Status ids documented at /docs/installment-get-application-status (0-13).
# 9 ("pending disbursement") is deliberately NOT mapped to CONFIRMED: the docs
# say details may need verifying with the bank before shipping; wait for 8.
STATUS_MAP: dict[int, InstallmentStatus] = {
    0: InstallmentStatus.PENDING,  # client authentication at TBC
    1: InstallmentStatus.PENDING,  # in progress / under review
    2: InstallmentStatus.PENDING,  # approved, client has not accepted terms
    3: InstallmentStatus.EXPIRED,
    4: InstallmentStatus.CANCELLED,  # by client / installment team
    5: InstallmentStatus.APPROVED,  # waiting for MERCHANT decision
    6: InstallmentStatus.REJECTED,  # declined by TBC
    7: InstallmentStatus.CANCELLED,  # by merchant
    8: InstallmentStatus.CONFIRMED,  # disbursed
    9: InstallmentStatus.PENDING,  # pending disbursement
    10: InstallmentStatus.PENDING,  # client must re-confirm contract
    11: InstallmentStatus.PENDING,  # waiting for income documents
    12: InstallmentStatus.PENDING,  # income documents under review
    13: InstallmentStatus.REJECTED,  # income documents declined
}


def map_installment_status(status_id: t.Any) -> InstallmentStatus:
    try:
        return STATUS_MAP.get(int(status_id), InstallmentStatus.UNKNOWN)
    except (TypeError, ValueError):
        return InstallmentStatus.UNKNOWN


@dataclass
class TBCInstallmentProduct:
    price: Decimal | str | int
    quantity: int = 1
    name: str | None = None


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
        self._tokens = TokenCache(self._fetch_token)

    def _fetch_token(self) -> tuple[str, float]:
        res = self.http.request(
            "POST",
            "/oauth/token",
            headers={
                "Authorization": basic_auth_header(
                    self.config.api_key.reveal(), self.config.api_secret
                ),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials", "scope": "online_installments"},
        )
        token, data = read_access_token(res)
        # docs: expires_in is in MILLISECONDS
        return token, float(data.get("expires_in") or 0) / 1000.0

    def _call(self, method: str, path: str, body: dict[str, t.Any]):
        """A 401 can also mean "no active installment for this session"
        (documented); :meth:`TokenCache.call` retries only once."""

        def send(token: str):
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            return self.http.request(method, path, json=body, headers=headers)

        return self._tokens.call(send)

    # -- operations ---------------------------------------------------------

    def create_installment(
        self,
        *,
        products: t.Sequence[TBCInstallmentProduct | dict],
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
        if not products:
            raise ValidationError("products must not be empty")
        items, total = [], Decimal("0")
        for p in products:
            if isinstance(p, dict):
                p = TBCInstallmentProduct(**p)
            price = to_decimal(p.price)
            if (
                not isinstance(p.quantity, int)
                or isinstance(p.quantity, bool)
                or p.quantity < 1
            ):
                raise ValidationError("product quantity must be an integer >= 1")
            total += price
            item: dict[str, t.Any] = {"price": float(price), "quantity": p.quantity}
            if p.name:
                item["name"] = p.name
            items.append(item)
        if price_total is not None:
            total = to_decimal(price_total)
        body: dict[str, t.Any] = {
            "merchantKey": self.config.merchant_key,
            "priceTotal": float(total),
            "products": items,
        }
        campaign = campaign_id or self.config.campaign_id
        if campaign:
            body["campaignId"] = campaign
        if invoice_id:
            body["invoiceId"] = invoice_id
        res = self._call("POST", "/v1/online-installments/applications", body)
        data = res.json() or {}
        session_id = data.get("sessionId")
        location = res.headers.get("location") or res.headers.get("Location")
        if not session_id or not location:
            raise APIError(
                "TBC response had no sessionId/location", status_code=res.status_code
            )
        return Installment(
            id=session_id,
            status=InstallmentStatus.CREATED,
            amount=total,
            checkout_url=location,
            raw=data,
        )

    def get_installment(self, session_id: str) -> Installment:
        """Documented as ``GET`` with a JSON body (``merchantKey``)."""
        sid = validation.parse_uuid(session_id, "session_id")
        res = self._call(
            "GET",
            f"/v1/online-installments/applications/{sid}/status",
            {"merchantKey": self.config.merchant_key},
        )
        data = res.json() or {}
        return Installment(
            id=sid,
            status=map_installment_status(data.get("statusId")),
            amount=parse_decimal(data.get("amount")),
            provider_status=(
                None if data.get("statusId") is None else str(data["statusId"])
            ),
            raw=data,
        )

    def confirm_installment(self, session_id: str) -> None:
        """Merchant confirms the goods are available (status 5 -> disbursal).
        Only call when the status is 'waiting for merchant' (5)."""
        sid = validation.parse_uuid(session_id, "session_id")
        self._call(
            "POST",
            f"/v1/online-installments/applications/{sid}/confirm",
            {"merchantKey": self.config.merchant_key},
        )

    def cancel_installment(self, session_id: str) -> None:
        sid = validation.parse_uuid(session_id, "session_id")
        self._call(
            "POST",
            f"/v1/online-installments/applications/{sid}/cancel",
            {"merchantKey": self.config.merchant_key},
        )

    def list_status_changes(self, *, take: int | None = None) -> dict[str, t.Any]:
        """Returns ``{'synchronization_request_id', 'total_count',
        'changes': [Installment...], 'raw'}``. Acknowledge with
        :meth:`sync_status_changes` once your system has stored them."""
        body: dict[str, t.Any] = {"merchantKey": self.config.merchant_key}
        if take is not None:
            if not isinstance(take, int) or take < 1:
                raise ValidationError("take must be a positive integer")
            body["take"] = take
        res = self._call(
            "GET",
            "/v1/online-installments/merchant/applications/" "status-changes",
            body,
        )
        data = res.json() or {}
        changes = [
            Installment(
                id=c.get("sessionId"),
                status=map_installment_status(c.get("statusId")),
                amount=parse_decimal(c.get("amount")),
                provider_status=(
                    None if c.get("statusId") is None else str(c["statusId"])
                ),
                raw=c,
            )
            for c in data.get("statusChanges") or []
        ]
        return {
            "synchronization_request_id": data.get("synchronizationRequestId"),
            "total_count": data.get("totalCount"),
            "changes": changes,
            "raw": data,
        }

    def sync_status_changes(
        self, synchronization_request_id: str | None = None
    ) -> None:
        body: dict[str, t.Any] = {"merchantKey": self.config.merchant_key}
        if synchronization_request_id:
            body["synchronizationRequestId"] = synchronization_request_id
        self._call(
            "POST",
            "/v1/online-installments/merchant/applications/" "status-changes-sync",
            body,
        )
