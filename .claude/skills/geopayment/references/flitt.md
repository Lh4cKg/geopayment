# Flitt

Source: `geopayment/providers/flitt/`. Docs: https://docs.flitt.com/
(signature: https://docs.flitt.com/api/building-signature/, testing:
https://docs.flitt.com/api/testing/).

```python
from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig, sign, verify
from geopayment.providers.flitt import callbacks as flitt_callbacks
```

## Config

```text
FlittPaymentsConfig(
    merchant_id: int,              # must be int (not str, not bool)
    secret_key: Secret,            # "payment key" from the Merchant Portal
    base_url="https://pay.flitt.com",
    timeout=(3.05, 15), verbose=False,
    verify_responses=True,         # verify response signatures when present
)
FlittPaymentsConfig.test_mode(**kw)   # public shared test merchant 1549901 / "test"
```

There is no `from_env`. Read the env vars yourself and convert `merchant_id`
with `int(...)`.

## Wire format

Every call is a signed `POST {"request": {...}}`, and the response is
unwrapped from `{"response": {...}}`. `response_status != "success"` raises
`APIError(code=error_code)` **even on HTTP 200**. `merchant_id` and
`version="1.0.1"` are added automatically and `None` params are dropped.

Signature: `sha1("|".join([secret] + values sorted by param name))`. It
excludes `signature`/`response_signature_string` and empty values (`0` is
kept). Booleans and nested structures are **rejected** (serialise them to a
string first). The comparison is constant-time. SHA-1 is mandated by Flitt.

Amounts are major-unit `Decimal` at the SDK boundary and integer **minor
units** on the wire, so only 2-decimal currencies work.

## Operations

| Method | Endpoint | Notes |
|---|---|---|
| `create_payment(*, amount, currency="GEL", order_id, order_desc, callback_url=None, response_url=None, cancel_url=None, pre_auth=False, save_card=False, lifetime=None, lang=None, merchant_data=None, sender_email=None, payment_systems=None, payment_method=None, extra=None) -> Payment` | `/api/checkout/url` | `order_id` is **yours**, unique, <= 1024 characters, and becomes `Payment.id`. Flitt `payment_id` is in `raw`. `callback_url` is sent as `server_callback_url`. `save_card` sets `required_rectoken=Y`, and the **`rectoken` arrives in the callback**. `extra` adds other documented scalar params but cannot override any set above, or `merchant_id`/`signature`/`version`/`rectoken` |
| `get_payment(order_id)` | `/api/status/order_id` | a POST, so it is never retried |
| `capture_payment(order_id, *, currency="GEL", amount)` | `/api/capture/order_id` | `amount` is **required**. A single capture per order; partial releases the rest. `SUCCEEDED` only if `capture_status == "captured"`, else `UNKNOWN` |
| `refund_payment(order_id, *, amount, currency="GEL", reverse_id=None) -> Refund` | `/api/reverse/order_id` | `amount` is **required**. Multiple partials are allowed up to `actual_amount`. `reverse_id` is the idempotency key: persist it and reuse it on retry. A generated one is returned as `Refund.id` |
| `pay_with_saved_card(*, rectoken, amount, order_id, order_desc, currency="GEL")` | `/api/recurring/` | host-to-host, no 3DS. Must be enabled by Flitt for production |
| `create_installment(*, amount, order_id, order_desc, callback_url=None, response_url=None, bank="tbc", currency="GEL", merchant_data=None) -> Installment` | checkout with `payment_systems="installments"`, `payment_method=bank` | **TBC only** (`"x"` = demo bank for tests). >= 50 GEL and GEL only, otherwise `ValidationError` |
| `is_installment_available(amount, currency="GEL") -> bool` | static | use it to hide the option in the UI |
| `get_installment(order_id) -> Installment` | status | |
| `parse_callback(body, headers=None)` / `handle_callback(body, headers=None, *, store=None, verify_with_api=True, expected_amount=None, expected_currency=None) -> Payment` | - | see below |

**Not validated by the SDK:** `callback_url`/`response_url`/`cancel_url`
scheme (http is accepted, so enforce https yourself), `lang` values,
`lifetime` range, and `payment_systems`.

## Status maps

Payment (`order_status`): created->PENDING, processing->PENDING,
approved->SUCCEEDED (-> PARTIALLY_REFUNDED if `reversal_amount` > 0),
declined->FAILED, expired->EXPIRED, reversed->REFUNDED.
Installment: created/processing->PENDING, approved->CONFIRMED,
declined->REJECTED, expired->EXPIRED, reversed->CANCELLED.
Reverse: approved->REFUNDED, declined->FAILED, processing/created->PENDING.

## Callbacks

* The signature is **inside** the payload. The body may be JSON or
  form-encoded, and a `{"response": {...}}` wrapper is tolerated.
* `parse_callback` verifies the signature, then checks that `merchant_id`
  equals the config (otherwise `SignatureVerificationError`), then requires
  `order_id`.
* `event_id = "flitt:" + ":".join(order_id, order_status, tran_type, reversal_amount, payment_id)`.
* `handle_callback`: verify, re-fetch (default), check amount/currency (only
  when SUCCEEDED, against `payment.amount`), then `ensure_new`.
* Flitt treats HTTP 200 as delivered and otherwise retries after 2 s, 1 m,
  5 m, 10 m, 1 h and 24 h. Answer 200 after success **and** after
  `DuplicateCallbackError`.
* Client-free verification: `flitt_callbacks.parse_callback(body, secret_key=..., merchant_id=...)`.
* Flitt publishes IP allow-lists. Restrict the endpoint at the network layer.

## Testing

`FlittPaymentsConfig.test_mode()` hits the real Flitt API with the public
test merchant. The repo's only sandbox test is
`tests/sandbox/test_flitt_sandbox.py` (`RUN_SANDBOX_TESTS=1`); it creates an
order and never charges. In unit tests, sign fake callbacks with
`geopayment.providers.flitt.sign(secret, params)`.
