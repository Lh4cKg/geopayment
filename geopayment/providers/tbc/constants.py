"""TBC endpoints and the vocabulary accepted by its APIs."""

from __future__ import annotations

import re
import typing as t

__all__ = [
    "DEFAULT_BASE_URL",
    "TEST_BASE_URL",
    "PRODUCTION_BASE_URL",
    "Currency",
    "Language",
    "CURRENCIES",
    "LANGUAGES",
    "MMYY_PATTERN",
    "DESCRIPTION_MAX",
    "EXTRA_MAX",
    "EXTRA2_MAX",
    "TBCPaymentMethod",
]

DEFAULT_BASE_URL = "https://api.tbcbank.ge"
TEST_BASE_URL = "https://test-api.tbcbank.ge"
PRODUCTION_BASE_URL = "https://api.tbcbank.ge"

Currency = t.Literal["GEL", "USD", "EUR"]
Language = t.Literal["KA", "EN", "ka", "en"]

CURRENCIES = frozenset(t.get_args(Currency))
# Accepted case-insensitively; always sent upper-case.
LANGUAGES = frozenset(lang.upper() for lang in t.get_args(Language))

MMYY_PATTERN = re.compile(r"^(0[1-9]|1[0-2])\d{2}$")

DESCRIPTION_MAX = 30
EXTRA_MAX = 25
EXTRA2_MAX = 52


class TBCPaymentMethod:
    """Codes accepted in ``methods`` (docs: /docs/payment-methods)."""

    WEB_QR = 4  # also BNPL; needs activation
    CARD = 5  # active by default
    INTERNET_BANK = 7  # needs activation
    INSTALLMENT = 8  # GEL only; needs campaignID/MerchantKey
    APPLE_PAY = 9  # needs activation
    GOOGLE_PAY = 14  # needs activation

    ALL = frozenset({4, 5, 7, 8, 9, 14})
