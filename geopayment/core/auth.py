"""Thread-safe access-token cache."""

from __future__ import annotations

import base64
import threading
import time
import typing as t

from geopayment.core.exceptions import APIError, AuthenticationError
from geopayment.core.secrets import Secret

__all__ = ["TokenCache", "basic_auth_header", "read_access_token"]

R = t.TypeVar("R")


def basic_auth_header(user: str, secret: Secret) -> str:
    """``Authorization`` value for OAuth client-credentials requests."""
    raw = f"{user}:{secret.reveal()}".encode()
    return "Basic " + base64.b64encode(raw).decode()


def read_access_token(response: t.Any) -> tuple[str, dict[str, t.Any]]:
    """``(access_token, body)`` from a token response, or :class:`APIError`."""
    body = response.json()
    token = body.get("access_token") if isinstance(body, dict) else None
    if not token:
        raise APIError(
            "Token response had no access_token", status_code=response.status_code
        )
    return token, body


class TokenCache:
    """Caches a bearer token and refreshes it shortly before expiry.

    ``fetch`` must return ``(token, lifetime_seconds)``.
    """

    def __init__(
        self,
        fetch: t.Callable[[], tuple[str, float]],
        *,
        skew: float = 60.0,
        clock: t.Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._skew = skew
        self._clock = clock
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at = 0.0

    def get(self) -> str | None:
        with self._lock:
            if self._token is None or self._clock() >= self._expires_at:
                token, lifetime = self._fetch()
                self._token = token
                self._expires_at = self._clock() + max(lifetime - self._skew, 0)
            return self._token

    def call(self, send: t.Callable[[str], R]) -> R:
        """``send(token)``; on a 401 the token is refreshed and ``send`` runs
        once more. Safe even for POST: a 401 means nothing was processed."""
        try:
            return send(t.cast(str, self.get()))
        except AuthenticationError as error:
            if error.status_code != 401:
                raise
            self.invalidate()
            return send(t.cast(str, self.get()))

    def invalidate(self) -> None:
        with self._lock:
            self._token = None
