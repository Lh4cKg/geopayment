"""Shared HTTP infrastructure for all providers."""

from __future__ import annotations

import logging
import typing as t
from dataclasses import dataclass, field

import requests

from geopayment.core.exceptions import (
    APIError,
    AuthenticationError,
    TimeoutError_,
    TransportError,
)

__all__ = [
    "HTTPClient",
    "HTTPResponse",
    "build_url",
    "error_from_response",
    "redact_headers",
    "redact_mapping",
]

logger = logging.getLogger("geopayment.http")

DEFAULT_TIMEOUT: tuple[float, float] = (3.05, 15)
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SENSITIVE_NAMES = (
    "authorization",
    "token",
    "secret",
    "password",
    "signature",
    "api-key",
    "apikey",
    "key",
    "cookie",
    "card",
    "cvv",
    "pan",
)
REDACTED = "***"


def is_sensitive(name: str) -> bool:
    n = name.lower()
    return any(s in n for s in SENSITIVE_NAMES)


def redact_headers(headers: t.Mapping[str, str]) -> dict[str, str]:
    return {k: REDACTED if is_sensitive(k) else v for k, v in headers.items()}


def redact_mapping(data: t.Any) -> t.Any:
    """Recursively mask values of sensitive-looking keys."""
    if isinstance(data, dict):
        return {
            k: (
                REDACTED
                if isinstance(k, str) and is_sensitive(k)
                else redact_mapping(v)
            )
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [redact_mapping(v) for v in data]
    return data


@dataclass
class HTTPResponse:
    status_code: int
    text: str
    headers: t.Mapping[str, str]
    raw: requests.Response = field(repr=False)

    def json(self) -> t.Any:
        try:
            return self.raw.json()
        except ValueError:
            return None

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300


def build_url(base_url: str, path: str) -> str:
    """Absolute ``path`` URLs are kept; relative ones join onto ``base_url``."""
    if path.startswith(("http://", "https://")):
        return path
    return f'{base_url}/{path.lstrip("/")}'


def error_from_response(response: HTTPResponse) -> APIError:
    body = redact_mapping(response.json())
    cls = AuthenticationError if response.status_code in (401, 403) else APIError
    code = None
    if isinstance(body, dict):
        code = body.get("resultCode") or body.get("code") or body.get("systemCode")
    return cls(
        f"Provider returned HTTP {response.status_code}"
        + (f" ({code})" if code else ""),
        status_code=response.status_code,
        code=code,
        body=body,
        response=response,
    )


class HTTPClient:
    """Thin wrapper over ``requests.Session``.

    * always sends a timeout;
    * maps transport failures to ``TransportError`` / ``TimeoutError_``;
    * maps HTTP errors to ``APIError`` / ``AuthenticationError``;
    * retries **only** safe methods (GET/HEAD/OPTIONS), never POST/PUT/...
      so payment creation can never be duplicated by the SDK.
    """

    def __init__(
        self,
        base_url: str = "",
        *,
        timeout: float | tuple[float, float] = DEFAULT_TIMEOUT,
        verify: bool | str = True,
        max_retries: int = 0,
        session: requests.Session | None = None,
        verbose: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.verify = verify
        self.max_retries = max(0, max_retries)
        self.session = session or requests.Session()
        self.verbose = verbose

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "HTTPClient":
        return self

    def __exit__(self, *exc: t.Any) -> None:
        self.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        params: t.Mapping[str, t.Any] | None = None,
        json: t.Any = None,
        data: t.Any = None,
        headers: t.Mapping[str, str] | None = None,
        timeout: float | tuple[float, float] | None = None,
        raise_for_status: bool = True,
        allow_redirects: bool = False,
    ) -> HTTPResponse:
        method = method.upper()
        url = build_url(self.base_url, path)
        attempts = 1 + (self.max_retries if method in SAFE_METHODS else 0)
        if self.verbose:
            logger.info(
                "%s %s headers=%s",
                method,
                url,
                redact_headers(headers or {}),
            )
        last: Exception | None = None
        for _ in range(attempts):
            try:
                raw = self.session.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    data=data,
                    headers=dict(headers or {}),
                    timeout=timeout or self.timeout,
                    verify=self.verify,
                    allow_redirects=allow_redirects,
                )
                break
            except requests.exceptions.Timeout as e:
                last = TimeoutError_(f"{method} request timed out")
                last.__cause__ = e
            except requests.exceptions.RequestException as e:
                last = TransportError(f"{method} request failed: {type(e).__name__}")
                last.__cause__ = e
        else:
            raise last  # type: ignore[misc]

        response = HTTPResponse(
            status_code=raw.status_code,
            text=raw.text,
            headers=raw.headers,
            raw=raw,
        )
        if self.verbose:
            logger.info("%s %s -> %s", method, url, raw.status_code)
        if raise_for_status and raw.status_code >= 400:
            raise error_from_response(response)
        return response
