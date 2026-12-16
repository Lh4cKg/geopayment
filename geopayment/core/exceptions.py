"""Exception hierarchy shared by all providers.

Messages never include credentials, card data or full request bodies.
"""

from __future__ import annotations

import typing as t

__all__ = [
    "GeoPaymentError",
    "ConfigurationError",
    "ValidationError",
    "UnsupportedOperationError",
    "TransportError",
    "TimeoutError_",
    "APIError",
    "AuthenticationError",
    "SignatureVerificationError",
    "DuplicateCallbackError",
    "AmountMismatchError",
]


class GeoPaymentError(Exception):
    """Base class for every error raised by GeoPayment."""


class ConfigurationError(GeoPaymentError):
    """Missing or invalid provider configuration."""


class ValidationError(GeoPaymentError, ValueError):
    """Invalid arguments supplied by the caller (raised before any request)."""


class UnsupportedOperationError(GeoPaymentError, NotImplementedError):
    """The provider (or the merchant's account) does not offer the operation."""


class TransportError(GeoPaymentError):
    """Network-level failure (DNS, connection, TLS). The request may or may
    not have reached the provider; payment creation is never auto-retried."""


class TimeoutError_(TransportError):
    """The provider did not answer in time. The outcome is *unknown* - check
    the payment status before retrying a non-idempotent operation."""


class APIError(GeoPaymentError):
    """The provider answered with an error.

    ``body`` is the (redacted) decoded response, ``response`` the raw
    provider response for debugging.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        body: t.Any = None,
        response: t.Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.body = body
        self.response = response


class AuthenticationError(APIError):
    """Invalid credentials or expired/rejected token (HTTP 401/403)."""


class SignatureVerificationError(GeoPaymentError):
    """A callback signature is missing or does not match."""


class DuplicateCallbackError(GeoPaymentError):
    """A callback that was already processed was received again."""


class AmountMismatchError(GeoPaymentError):
    """The amount/currency the provider reports does not match what the
    caller expected for the order. Never fulfil the order."""
