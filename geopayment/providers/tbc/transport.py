"""Token handling and authenticated HTTP calls for TBC's two APIs."""

from __future__ import annotations

import typing as t

from geopayment.core.auth import TokenCache, basic_auth_header, read_access_token
from geopayment.core.exceptions import APIError, AuthenticationError
from geopayment.core.http import HTTPClient

if t.TYPE_CHECKING:  # pragma: no cover
    from geopayment.providers.tbc.installments import TBCInstallmentsConfig
    from geopayment.providers.tbc.payments import TBCPaymentsConfig

__all__ = ["TBCPaymentsTransport", "TBCInstallmentsTransport", "raise_for_body_error"]

DEFAULT_PAYMENTS_TOKEN_LIFETIME = 86400.0


def raise_for_body_error(body: t.Any, response: t.Any) -> None:
    """TBC can report failures inside a 2xx body (``httpStatusCode``)."""
    if isinstance(body, dict):
        code = body.get("httpStatusCode")
        if isinstance(code, int) and code >= 400:
            raise APIError(
                f"Provider reported error {code}",
                status_code=code,
                body={"developerMessage": body.get("developerMessage")},
                response=response,
            )


class TBCPaymentsTransport:
    """``/v1/tpay``: ``apikey`` header + OAuth client credentials."""

    def __init__(self, config: TBCPaymentsConfig, http: HTTPClient) -> None:
        self.config = config
        self.http = http
        self.tokens = TokenCache(self.fetch_token)

    def fetch_token(self) -> tuple[str, float]:
        try:
            res = self.http.request(
                "POST",
                "/v1/tpay/access-token",
                headers={
                    "apikey": self.config.api_key.reveal(),
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret.reveal(),
                },
            )
        except AuthenticationError:
            raise
        except APIError as e:
            if e.status_code == 400:  # docs: wrong client_id/secret -> 400
                raise AuthenticationError(
                    "TBC rejected client_id/client_secret",
                    status_code=400,
                    code=e.code,
                    body=e.body,
                ) from None
            raise
        token, data = read_access_token(res)
        # seconds
        return token, float(data.get("expires_in") or DEFAULT_PAYMENTS_TOKEN_LIFETIME)

    def call(self, method: str, path: str, *, json: t.Any = None) -> t.Any:
        """Authenticated call (one transparent retry after a 401, see
        :meth:`TokenCache.call`). Returns the decoded JSON body."""

        def send(token: str) -> t.Any:
            headers = {
                "apikey": self.config.api_key.reveal(),
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
            if json is not None:
                headers["Content-Type"] = "application/json"
            return self.http.request(method, path, json=json, headers=headers)

        res = self.tokens.call(send)
        body = res.json()
        raise_for_body_error(body, res)
        return body


class TBCInstallmentsTransport:
    """``/v1/online-installments``: OAuth with the developer-app key/secret."""

    def __init__(self, config: TBCInstallmentsConfig, http: HTTPClient) -> None:
        self.config = config
        self.http = http
        self.tokens = TokenCache(self.fetch_token)

    def fetch_token(self) -> tuple[str, float]:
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

    def call(self, method: str, path: str, body: dict[str, t.Any]) -> t.Any:
        """A 401 can also mean "no active installment for this session"
        (documented); :meth:`TokenCache.call` retries only once."""

        def send(token: str) -> t.Any:
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            return self.http.request(method, path, json=body, headers=headers)

        return self.tokens.call(send)
