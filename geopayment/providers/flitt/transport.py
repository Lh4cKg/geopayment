"""Request signing and the signed-POST wrapper for Flitt."""

from __future__ import annotations

import typing as t

from geopayment.core.exceptions import APIError
from geopayment.core.http import HTTPClient
from geopayment.providers.flitt import signature as sig
from geopayment.providers.flitt.constants import VERSION

if t.TYPE_CHECKING:  # pragma: no cover
    from geopayment.providers.flitt.payments import FlittPaymentsConfig

__all__ = ["FlittTransport", "build_signed_body", "unwrap_response"]

_JSON_HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}


def build_signed_body(
    secret_key: str, merchant_id: int, params: t.Mapping[str, t.Any]
) -> dict[str, t.Any]:
    """Drop ``None`` params, add ``merchant_id``/``version`` and sign."""
    body = {k: v for k, v in params.items() if v is not None}
    body["merchant_id"] = merchant_id
    body["version"] = VERSION
    body["signature"] = sig.sign(secret_key, body)
    return body


def unwrap_response(
    payload: t.Any, status_code: int | None, *, secret_key: str, verify: bool
) -> dict[str, t.Any]:
    """The ``response`` object of a Flitt reply. A ``failure`` body raises
    :class:`APIError` even on HTTP 200; its signature is checked if present
    and ``verify`` is true."""
    data = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise APIError(
            'Flitt response had no "response" object', status_code=status_code
        )
    if data.get("response_status") != "success":
        code = data.get("error_code")
        raise APIError(
            f"Flitt error {code}" if code else "Flitt request failed",
            status_code=status_code,
            code=None if code is None else str(code),
            body={
                k: data.get(k) for k in ("error_code", "error_message", "request_id")
            },
        )
    if verify and data.get("signature"):
        sig.verify(secret_key, data)
    return data


class FlittTransport:
    def __init__(self, config: FlittPaymentsConfig, http: HTTPClient) -> None:
        self.config = config
        self.http = http

    def call(self, path: str, params: t.Mapping[str, t.Any]) -> dict[str, t.Any]:
        """Sign and POST ``{"request": {...}}``; return the ``response``
        object. POSTs are never retried automatically."""
        secret = self.config.secret_key.reveal()
        body = build_signed_body(secret, self.config.merchant_id, params)
        res = self.http.request(
            "POST", path, json={"request": body}, headers=dict(_JSON_HEADERS)
        )
        return unwrap_response(
            res.json(),
            res.status_code,
            secret_key=secret,
            verify=self.config.verify_responses,
        )
