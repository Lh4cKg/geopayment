"""Credo Bank "Dayavi" / online-installment *Widget API* (server-to-server).

PROVENANCE - read first: this flow is **not** in the public Open API portal
(see ``installments_api.py``). It is taken from a downstream production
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

import hashlib
import time
import typing as t
from dataclasses import asdict, dataclass
from decimal import ROUND_HALF_UP, Decimal

from geopayment.core import validation
from geopayment.core.exceptions import (
    APIError,
    ConfigurationError,
    ValidationError,
)
from geopayment.core.http import HTTPClient
from geopayment.core.secrets import Secret
from geopayment.core.security import is_safe_redirect_url

__all__ = [
    "CredoWidgetConfig",
    "CredoWidgetProduct",
    "CredoWidgetClient",
    "CredoWidgetOrder",
    "DEFAULT_URL",
]

DEFAULT_URL = "https://ganvadeba.credo.ge/widget_api/order.php"
ALLOWED_REDIRECT_DOMAINS = ("credo.ge",)


@dataclass(frozen=True)
class CredoWidgetProduct:
    id: str
    title: str
    amount: int  # quantity
    price: int  # unit price in tetri
    type: int = 0

    @classmethod
    def from_line(
        cls,
        product_id: t.Any,
        title: str,
        quantity: int,
        line_total: Decimal | str | int,
    ) -> "CredoWidgetProduct":
        """Build from a cart line whose *total* (after discounts) is
        authoritative. If the total does not split into whole-tetri unit
        prices, the line is sent as one item so the sum stays exact."""
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValidationError("quantity must be an integer >= 1")
        total = int(
            (Decimal(str(line_total)) * 100).quantize(
                Decimal(1), rounding=ROUND_HALF_UP
            )
        )
        if total <= 0:
            raise ValidationError("line total must be positive")
        if total % quantity == 0:
            return cls(str(product_id), title, quantity, total // quantity)
        return cls(str(product_id), f"{title} x{quantity}", 1, total)


@dataclass
class CredoWidgetOrder:
    url: str  # redirect the customer here
    order_code: str
    status: int | None = None
    message: str | None = None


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
        data = "".join(f"{p.id}{p.title}{p.amount}{p.price}{p.type}" for p in products)
        return hashlib.md5(
            (data + self.config.password.reveal()).encode("utf-8")
        ).hexdigest()

    def create_order(
        self, products: t.Sequence[CredoWidgetProduct], *, order_code: str | None = None
    ) -> CredoWidgetOrder:
        """Never retried automatically. ``order_code`` defaults to the
        current unix time - pass your own unique order number instead."""
        if not products:
            raise ValidationError("products must not be empty")
        code = str(order_code or int(time.time()))
        payload = {
            "merchantId": self.config.merchant_id,
            "orderCode": code,
            "products": [asdict(p) for p in products],
            "check": self.check(products),
        }
        res = self.http.request(
            "POST", self.config.url, json=payload, raise_for_status=False
        )
        body = res.json()
        data = body.get("data") if isinstance(body, dict) else None
        url = data.get("URL") if isinstance(data, dict) else None
        if res.status_code != 200 or not is_safe_redirect_url(
            url, ALLOWED_REDIRECT_DOMAINS
        ):
            # the payload (personal/commercial data and check) is not included
            detail = body.get("message") if isinstance(body, dict) else None
            raise APIError(
                "Credo rejected the order or returned an unsafe redirect"
                + (f": {detail}" if isinstance(detail, str) else ""),
                status_code=res.status_code,
            )
        assert isinstance(url, str)
        return CredoWidgetOrder(
            url=url,
            order_code=code,
            status=body.get("status"),
            message=body.get("message"),
        )
