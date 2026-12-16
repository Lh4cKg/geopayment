"""Credo Bank "Dayavi" / online-installment *Widget API* (server-to-server).

PROVENANCE - read first: this flow is **not** in the public Open API portal
(see ``installments.py``). It is taken from a downstream production
integration (mysmartdotge) that was written against Credo's "Online Installment
Widget API" manual, which the SDK authors have not seen. Verify against that
manual and Credo's sandbox before relying on it.

* ``POST <host>/widget_api/order.php`` with JSON
  ``{merchantId, orderCode, products[], check}``.
* ``check = MD5(id + title + amount + price + type [per product...] + password)``
  (the same scheme as Credo's older widget form). Prices are in **tetri**.
* The answer carries the redirect target in ``data.URL``. The customer is only
  redirected to ``https`` hosts under ``credo.ge``.
* No status endpoint, callback or refund API is documented for this flow.

MD5 is Credo's mandated scheme, not our choice.
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass

from geopayment.core import validation
from geopayment.core.exceptions import ConfigurationError
from geopayment.core.http import HTTPClient
from geopayment.core.secrets import Secret
from geopayment.providers.credo.builders import (
    build_widget_payload,
    compute_check,
    order_from_widget_response,
    resolve_order_code,
)
from geopayment.providers.credo.constants import DEFAULT_URL
from geopayment.providers.credo.schemas import CredoWidgetOrder, CredoWidgetProduct

# Names that used to be defined here; kept importable from this module.
from geopayment.providers.credo.constants import (  # noqa: F401  isort: skip
    ALLOWED_REDIRECT_DOMAINS,
)

__all__ = [
    "CredoWidgetConfig",
    "CredoWidgetProduct",
    "CredoWidgetClient",
    "CredoWidgetOrder",
    "DEFAULT_URL",
]


@dataclass
class CredoWidgetConfig:
    merchant_id: str
    password: Secret
    url: str = DEFAULT_URL
    timeout: float | tuple[float, float] = (3.05, 15)
    verbose: bool = False

    def __post_init__(self) -> None:
        self.merchant_id = str(self.merchant_id)
        self.password = Secret(self.password)
        if not (self.merchant_id and self.password and self.url):
            raise ConfigurationError("merchant_id, password and url required")
        validation.require_https(self.url, "url")


class CredoWidgetClient:
    name = "credo-widget"

    def __init__(
        self, config: CredoWidgetConfig, *, http: HTTPClient | None = None
    ) -> None:
        self.config = config
        self.http = http or HTTPClient(
            config.url, timeout=config.timeout, verbose=config.verbose
        )

    def check(self, products: t.Sequence[CredoWidgetProduct]) -> str:
        return compute_check(products, self.config.password.reveal())

    def create_order(
        self, products: t.Sequence[CredoWidgetProduct], *, order_code: str | None = None
    ) -> CredoWidgetOrder:
        """Never retried automatically. ``order_code`` defaults to the
        current unix time - pass your own unique order number instead."""
        code = resolve_order_code(order_code)
        payload = build_widget_payload(
            merchant_id=self.config.merchant_id,
            password=self.config.password.reveal(),
            products=products,
            order_code=code,
        )
        res = self.http.request(
            "POST", self.config.url, json=payload, raise_for_status=False
        )
        return order_from_widget_response(res.json(), res.status_code, code)
