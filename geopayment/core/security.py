"""Small safety helpers shared by providers and integrators."""

from __future__ import annotations

import typing as t
import uuid
from decimal import Decimal
from urllib.parse import urlparse

from geopayment.core.exceptions import AmountMismatchError
from geopayment.core.money import to_decimal

__all__ = ["is_safe_redirect_url", "deterministic_key", "check_expected"]


def is_safe_redirect_url(url: t.Any, allowed_domains: t.Iterable[str]) -> bool:
    """``True`` only for ``https`` URLs whose host is one of
    ``allowed_domains`` or a subdomain of one. Use before redirecting a
    customer to a URL that came back from a provider API."""
    if (
        not isinstance(url, str)
        or not url.isascii()
        or not url.isprintable()
        or "\\" in url
        or " " in url
    ):
        # backslashes/whitespace/control chars are parsed differently by
        # browsers and urllib ("https://evil.com\\@good.com" -> evil.com)
        return False
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    if parsed.scheme != "https" or not host or "@" in parsed.netloc:
        return False  # no userinfo tricks
    return any(
        host == d.lower() or host.endswith("." + d.lower()) for d in allowed_domains
    )


def deterministic_key(*parts: t.Any, namespace: str = "geopayment") -> str:
    """Stable UUID5 idempotency key: identical inputs (double click, retry
    of the same cart) give the same key, so the provider returns the same
    order instead of creating a second one. Include whatever makes a request
    "the same" (session id, items, amount, term)."""
    name = "|".join(str(p) for p in parts)
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{namespace}:{name}"))


def check_expected(
    actual_amount: Decimal | None,
    actual_currency: str | None,
    expected_amount: t.Any = None,
    expected_currency: str | None = None,
) -> None:
    """Raise :class:`AmountMismatchError` when the provider's amount/currency
    differs from what *your* order says. Skipped values are not checked."""
    if expected_amount is not None:
        if actual_amount is None or to_decimal(expected_amount) != actual_amount:
            raise AmountMismatchError("provider amount does not match the order")
    if (
        expected_currency is not None
        and actual_currency is not None
        and expected_currency.upper() != str(actual_currency).upper()
    ):
        raise AmountMismatchError("provider currency does not match the order")
