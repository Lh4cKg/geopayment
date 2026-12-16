"""Argument validators shared by every provider."""

from __future__ import annotations

import re
import typing as t
import uuid

from geopayment.core.exceptions import ConfigurationError, ValidationError

__all__ = [
    "parse_uuid",
    "require_https",
    "identifier",
    "text",
    "currency",
    "ISO_CURRENCY",
]

IDENTIFIER = re.compile(r"[\w.\-]{1,128}")
ISO_CURRENCY = re.compile(r"[A-Za-z]{3}")


def parse_uuid(value: t.Any, name: str) -> str:
    """Canonical UUID string, or :class:`ValidationError`."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise ValidationError(f"{name} must be a UUID") from None


def require_https(
    url: t.Any, name: str, *, error: type[Exception] = ConfigurationError
) -> str:
    """Return ``url`` if it is an ``https://`` URL, else raise ``error``."""
    if not isinstance(url, str) or not url.startswith("https://"):
        raise error(f"{name} must be an https URL")
    return url


def identifier(value: t.Any, name: str = "identifier") -> str:
    """Provider object id used in a URL path: 1-128 of ``[A-Za-z0-9_.-]``."""
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValidationError(f"invalid {name}")
    return value


def text(value: t.Any, name: str, max_length: int) -> str:
    """Non-empty string of at most ``max_length`` characters."""
    if not isinstance(value, str) or not value or len(value) > max_length:
        raise ValidationError(f"{name} must be a non-empty string")
    return value


def currency(value: t.Any, allowed: t.Collection[str] | None = None) -> str:
    """Upper-cased currency code. With ``allowed`` it must be a member;
    otherwise any 3-letter code is accepted."""
    code = value.upper() if isinstance(value, str) else ""
    if allowed is not None:
        if code not in allowed:
            raise ValidationError(f"currency must be one of {sorted(allowed)}")
    elif not ISO_CURRENCY.fullmatch(code):
        raise ValidationError("currency must be a 3-letter code")
    return code
