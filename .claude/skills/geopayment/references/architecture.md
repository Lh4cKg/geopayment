# Architecture

Verified against `geopayment` `v0.8.0` source.

## Package layout

```text
geopayment/
  __init__.py            __version__; __getattr__ raises AttributeError naming the
                         replacement for removed legacy names (TBCProvider, BogProvider, ...)
  core/                  provider-independent building blocks
    models.py            Payment, Refund, Installment, CallbackEvent (dataclasses)
    status.py            PaymentStatus, InstallmentStatus (str enums, .is_final)
    money.py             to_decimal, to_api_amount, parse_decimal, to_minor_units,
                         from_minor_units, split_amount
    http.py              HTTPClient, HTTPResponse, redaction helpers
    auth.py              TokenCache, basic_auth_header, read_access_token
    callbacks.py         CallbackStore (Protocol), InMemoryCallbackStore, ensure_new,
                         constant_time_equals
    security.py          is_safe_redirect_url, deterministic_key, check_expected
    validation.py        parse_uuid, require_https, identifier, text, currency
    secrets.py           Secret, read_env
    exceptions.py        exception hierarchy
    interfaces.py        runtime_checkable capability Protocols
  providers/<tbc|bog|credo|flitt>/
    payments.py | installments.py | widget.py   *Config + *Client (public entry points)
    constants.py   endpoints, Literal types, runtime sets derived via typing.get_args
    builders.py    pure validation, request bodies, response -> model mapping (no HTTP)
    status.py      provider status -> core status maps            (not Credo)
    schemas.py     TypedDict / dataclass inputs                    (not Flitt)
    transport.py   tokens, signing, headers, the HTTP call wrapper (not Credo)
    callbacks.py   verification/parsing without a client           (bog, tbc, flitt)
    signature.py   signature primitives                            (bog, flitt)
```

`geopayment.core` re-exports: models, statuses, all exceptions, all
interfaces, `HTTPClient`, `HTTPResponse`, `Secret`, `CallbackStore`,
`InMemoryCallbackStore`, `constant_time_equals`, and the money helpers.
**Not** re-exported (import them from the submodule): `check_expected`,
`deterministic_key`, `is_safe_redirect_url` (`geopayment.core.security`),
`read_env` (`geopayment.core.secrets`), `ensure_new`
(`geopayment.core.callbacks`), `TokenCache` (`geopayment.core.auth`).

## Flow per provider

Generic: `Config -> Client -> create_* -> provider API -> Payment/Installment
(checkout_url) -> customer redirect -> callback -> verify -> re-fetch -> model
-> your idempotent update`.

| Provider | Deviation |
|---|---|
| TBC Checkout | Callback is unsigned and carries only `PaymentId`. `handle_callback` always re-fetches. Refund = `cancel_payment(amount=...)` |
| TBC Installments | No callbacks. Poll `get_installment` / `list_status_changes`, store, `sync_status_changes`, then `confirm_installment` at status 5 |
| BOG | RSA signature over raw bytes. Refund/capture/reject are asynchronous (`PENDING`), so the final state arrives via callback or `get_payment` |
| Flitt | Signature is inside the payload (SHA-1). Amounts are minor units on the wire. Every call is a signed POST, including status |
| Credo Open API | No auth, no callbacks, no status mapping. Flow: create -> schedule -> OTP send -> OTP confirm -> poll with your `order_code` |
| Credo Widget | `create_order` (server POST, returns redirect URL) or `sign_order` (offline, the browser posts a form). No status, callback or refund API |

## Models (`geopayment.core.models`)

```text
Payment(id, status: PaymentStatus, amount: Decimal|None, currency, checkout_url, provider_status, raw)
Refund(id, payment_id, amount, status: PaymentStatus, provider_status, raw)
Installment(id, status: InstallmentStatus, amount, checkout_url, provider_status, raw)
CallbackEvent(provider, event_id, resource_id, payload)   # verified; still only a hint
```

What `id` means differs by provider and is important to store:

| Client | `Payment.id` / `Installment.id` |
|---|---|
| TBC Checkout | TBC `payId` |
| TBC Installments | TBC `sessionId` (UUID) |
| BOG | BOG order id (your id goes in `external_order_id`) |
| Flitt | **your** `order_id` (Flitt `payment_id` is in `raw["payment_id"]`) |
| Credo Open API | `create_installment` -> Credo `orderId` (UUID, used for OTP). `get_installment(order_code)` -> **your** order code |

## Statuses (`geopayment.core.status`)

`PaymentStatus`: CREATED, PENDING, AUTHORIZED, SUCCEEDED, FAILED, CANCELLED,
REFUNDED, PARTIALLY_REFUNDED, EXPIRED, UNKNOWN.
`is_final` is true for SUCCEEDED, FAILED, CANCELLED, REFUNDED, EXPIRED.
PARTIALLY_REFUNDED and AUTHORIZED are **not** final.

`InstallmentStatus`: CREATED, PENDING, APPROVED, CONFIRMED, REJECTED,
CANCELLED, EXPIRED, FAILED, UNKNOWN. Final: CONFIRMED, REJECTED, CANCELLED,
EXPIRED, FAILED.

An unmapped provider value becomes `UNKNOWN`, never success. The raw value
is always in `provider_status`. The full maps are in each provider's
`status.py` and in the provider reference pages.

## Money (`geopayment.core.money`)

* `to_decimal(x)`: accepts `Decimal`/`str`/`int` (and `float` via `str`).
  It must be finite, > 0 and have at most 2 decimal places, otherwise it
  raises `ValidationError`. It returns a value quantized to `0.01`. Every
  client validates amounts with it.
* `to_api_amount(Decimal) -> float`: the one place where JSON numbers are
  produced (TBC, BOG, Credo send numbers).
* `to_minor_units` / `from_minor_units`: Flitt (tetri). Credo widget prices are
  also tetri (`CredoWidgetProduct.price: int`).
* `parse_decimal`: tolerant parsing of provider responses (may return None,
  0 or a negative value).
* `split_amount(total, parts)`: equal parts that sum exactly. The remainder
  goes to the first parts. Display only.

## HTTP (`geopayment.core.http.HTTPClient`)

* `HTTPClient(base_url, *, timeout=(3.05, 15), verify=True, max_retries=0, session=None, verbose=False)`.
* Always sends a timeout. Maps `requests` timeouts to `TimeoutError_`, other
  `RequestException`s to `TransportError`, HTTP >= 400 to `APIError`
  (401/403 -> `AuthenticationError`). The error body is redacted.
* Retries **only** GET/HEAD/OPTIONS, and only when `max_retries > 0`. The
  default is 0, so nothing is retried. POST is never retried. Flitt's status
  call is a POST, so it is never retried either.
* `verbose=True` logs method, URL and redacted headers to the
  `geopayment.http` logger. It never logs bodies.
* `allow_redirects=False` by default.
* Inject your own: `Client(config, http=HTTPClient(base_url, session=...))`.
  This is the testing seam, and also how you set retries for GETs, proxies or
  a custom CA bundle (`verify=`).

## Auth (`geopayment.core.auth.TokenCache`)

Thread-safe bearer-token cache, refreshed 60 s before expiry. `call(send)`
retries **once** after a 401, with a fresh token. That is safe for POST
because a 401 means nothing was processed.

* TBC Checkout: `POST /v1/tpay/access-token` with an `apikey` header and form
  `client_id`/`client_secret`. A 400 is re-raised as `AuthenticationError`.
  `expires_in` is in seconds (default 86400).
* TBC Installments: `POST /oauth/token`, Basic(api_key:api_secret),
  `scope=online_installments`. `expires_in` is in **milliseconds**.
* BOG: client credentials, Basic(client_id:client_secret) against
  `auth_url`. Implausible `expires_in` values are replaced by 300 s.
* Flitt: no tokens. Every request is signed with `secret_key`.
* Credo: no auth (the Open API is documented with `security: []`). The widget
  uses an MD5 `check`.

## Capability protocols (`geopayment.core.interfaces`)

`SupportsCardPayments`, `SupportsRefunds`, `SupportsCancellation`,
`SupportsPreAuthorization`, `SupportsInstallments`, `SupportsCallbacks` are
all `runtime_checkable`. Clients implement only what exists, so there are no
stubs that raise. Results asserted in the tests:

| Client | Cards | Refunds | Cancel | Pre-auth | Installments | Callbacks |
|---|---|---|---|---|---|---|
| TBCPaymentsClient | y | y | y | y | n | y |
| TBCInstallmentsClient | - | - | - | - | y | n |
| BOGPaymentsClient | y | y | **n** | y | y | y |
| FlittPaymentsClient | (y) | y | **n** | y | y | y |

`isinstance` checks only that the method names exist, not their signatures.
Signatures differ per provider (for example Flitt `refund_payment` requires
`amount`), so do not write provider-agnostic call sites that rely on identical
keyword arguments.

## Extending the SDK itself

If a task is to change the library rather than an app, follow
`CONTRIBUTING.md`: implement documented REST APIs only, cite the doc URL,
put pure logic in `builders.py`, use mocked-HTTP tests, never remove an
importable name, define `*Client`/`*Config` in the product module, and use
uniform naming (`tests/test_public_api.py` enforces it).
