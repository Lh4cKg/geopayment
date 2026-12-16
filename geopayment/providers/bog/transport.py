"""OAuth token handling and authenticated HTTP calls for BOG."""

from __future__ import annotations

import typing as t
import uuid

from geopayment.core.auth import TokenCache, basic_auth_header, read_access_token
from geopayment.core.http import HTTPClient

if t.TYPE_CHECKING:  # pragma: no cover
    from geopayment.providers.bog.payments import BOGPaymentsConfig

__all__ = ["BOGTransport", "token_lifetime"]

DEFAULT_TOKEN_LIFETIME = 300.0
MAX_TOKEN_LIFETIME = 86400.0


def token_lifetime(data: t.Mapping[str, t.Any]) -> float:
    """Seconds to cache a token for.

    BOG's docs show an implausible ``expires_in`` example (looks like a
    timestamp), so only trust sane values and otherwise refresh often.
    """
    try:
        lifetime = float(data.get("expires_in"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        lifetime = 0.0
    if not 0 < lifetime <= MAX_TOKEN_LIFETIME:
        return DEFAULT_TOKEN_LIFETIME
    return lifetime


class BOGTransport:
    """Token caching, auth/idempotency headers and the ``call`` wrapper."""

    def __init__(self, config: BOGPaymentsConfig, http: HTTPClient) -> None:
        self.config = config
        self.http = http
        self.tokens = TokenCache(self.fetch_token)

    def fetch_token(self) -> tuple[str, float]:
        res = self.http.request(
            "POST",
            self.config.auth_url,
            headers={
                "Authorization": basic_auth_header(
                    self.config.client_id, self.config.client_secret
                ),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials"},
        )
        token, data = read_access_token(res)
        return token, token_lifetime(data)

    def call(
        self,
        method: str,
        path: str,
        *,
        json: t.Any = None,
        idempotency_key: uuid.UUID | str | None = None,
        headers: t.Mapping[str, str] | None = None,
    ) -> t.Any:
        extra = dict(headers or {})
        if idempotency_key is not None:
            extra["Idempotency-Key"] = str(idempotency_key)

        def send(token: str) -> t.Any:
            h = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                **extra,
            }
            if json is not None:
                h["Content-Type"] = "application/json"
            return self.http.request(method, path, json=json, headers=h)

        return self.tokens.call(send)
