"""Credo endpoints and fixed values."""

from __future__ import annotations

__all__ = [
    "SANDBOX_BASE_URL",
    "BASE_PATH",
    "DEFAULT_URL",
    "DEFAULT_BROWSER_URL",
    "BROWSER_FIELD",
    "ALLOWED_REDIRECT_DOMAINS",
    "DEFAULT_LANG",
    "OTP_MAX_DIGITS",
]

# Installment Open API (sandbox only; production base_url comes from Credo).
SANDBOX_BASE_URL = "https://openapigatewaysandbox.credo.ge"
BASE_PATH = "/open-api-installment/api/v1/installments"

# Widget API.
DEFAULT_URL = "https://ganvadeba.credo.ge/widget_api/order.php"
# Same merchant, but the customer's browser posts the signed order here.
DEFAULT_BROWSER_URL = "https://ganvadeba.credo.ge/widget/index.php"
BROWSER_FIELD = "credoinstallment"
# The customer is only redirected to https hosts under these domains.
ALLOWED_REDIRECT_DOMAINS = ("credo.ge",)

DEFAULT_LANG = "en"
OTP_MAX_DIGITS = 9
