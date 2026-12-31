# Error handling

All exceptions come from `geopayment.core.exceptions` (also importable from
`geopayment.core`). The SDK **raises**; it never returns error objects.

```text
GeoPaymentError
├── ConfigurationError            bad/missing config, non-https base URL, missing env var
├── ValidationError (ValueError)  bad arguments; raised BEFORE any request is sent
├── UnsupportedOperationError     defined, but not raised by any current client
├── TransportError                DNS/connection/TLS failure; request MAY have reached the provider
│   └── TimeoutError_             no answer in time; outcome UNKNOWN
├── APIError                      provider answered with an error (.status_code, .code, .body redacted, .response)
│   └── AuthenticationError       HTTP 401/403 (TBC token 400 is also mapped here)
├── SignatureVerificationError    callback/response signature missing or invalid; Flitt merchant_id mismatch
├── DuplicateCallbackError        CallbackStore already saw this event
└── AmountMismatchError           provider amount/currency != your expectation
```

Note the trailing underscore in `TimeoutError_`, which avoids shadowing the
builtin. Catch `TimeoutError_` **before** `TransportError`.

## Errors on HTTP 200

* TBC: a body with `httpStatusCode` >= 400 raises `APIError` (`body` holds
  only `developerMessage`).
* Flitt: `response_status != "success"` raises `APIError(code=error_code)`,
  with `body` = `{error_code, error_message, request_id}`.
* Credo Open API: a 200 without `orderId` on create raises `APIError(code=errorCode)`.
* Credo Widget: a non-200 or an unsafe/missing redirect raises `APIError`
  (`raise_for_status=False` internally).
* BOG/TBC/Flitt: an unexpected shape (no id, no checkout url, non-object)
  raises `APIError`.

## What to do per exception

| Exception | Creation call (`create_*`, `pay_with_saved_card`, refunds) | Read call (`get_*`) | Callback endpoint |
|---|---|---|---|
| `ValidationError` | bug or bad input; fix it, nothing was sent | same | HTTP 400 |
| `ConfigurationError` | deployment error; fail fast at startup (build configs at boot) | same | 500 |
| `TimeoutError_` / `TransportError` | **outcome unknown**. Do not blindly re-create. BOG: retry with the same `idempotency_key`. Flitt: `get_payment(order_id)` first. Flitt refunds: retry with the same `reverse_id`. TBC: no lookup without `payId`, so mark the attempt `unknown` and reconcile | safe to retry (or configure `HTTPClient(max_retries=n)`) | 503, so the provider retries (nothing recorded) |
| `AuthenticationError` | credentials or activation problem; alert, do not retry in a loop | same | 503 |
| `APIError` | the provider refused; show a generic failure. Log `status_code`/`code`, not `body` wholesale | 404-like: unknown id | 503 for 5xx, else 200 + alert |
| `SignatureVerificationError` | - | Flitt response tampering (`verify_responses=True`) | 400; log at warning without the body |
| `DuplicateCallbackError` | - | - | **200** |
| `AmountMismatchError` | - | - | do not fulfil; flag for review; 200 |

## Pattern

```python
from geopayment.core.exceptions import (
    APIError, AuthenticationError, TransportError, ValidationError,
)

try:
    pay = bog.create_payment(..., idempotency_key=attempt.idempotency_key)
except ValidationError:
    raise                                     # programming/input error
except TransportError:                       # includes TimeoutError_: outcome unknown
    attempt.mark_unknown()                    # reconcile later; same key makes a retry safe on BOG
    raise PaymentTemporarilyUnavailable
except AuthenticationError as e:
    log.error("bog auth failed status=%s", e.status_code)
    raise
except APIError as e:
    log.warning("bog refused code=%s status=%s", e.code, e.status_code)
    attempt.mark_failed(code=e.code)
```

Wrap the SDK exceptions in your own domain exceptions at the gateway layer,
so that business code never imports provider details.
