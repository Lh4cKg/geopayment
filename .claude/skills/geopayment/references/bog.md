# Bank of Georgia: Payment Manager (`/payments/v1`)

Source: `geopayment/providers/bog/`. Docs:
https://api.bog.ge/docs/en/payments/introduction.md. The old iPay API is
not supported.

```python
from geopayment.providers.bog import BOGPaymentsClient, BOGPaymentsConfig
from geopayment.providers.bog.schemas import BasketItem, Buyer, RedirectUrls   # TypedDicts
from geopayment.providers.bog import callbacks as bog_callbacks                 # client-free verification
```

## Config

```text
BOGPaymentsConfig(
    client_id: str, client_secret: Secret,
    base_url="https://api.bog.ge",
    auth_url="https://oauth2.bog.ge/auth/realms/bog/protocol/openid-connect/token",
    timeout=(3.05, 15), verbose=False,
    callback_public_key: str | None = None,   # override only if BOG rotates its key
)
BOGPaymentsConfig.sandbox(client_id, client_secret, **kw)   # api-sandbox.bog.ge + oauth2-sandbox
BOGPaymentsConfig.from_env(prefix="BOG_")                   # BOG_CLIENT_ID, BOG_CLIENT_SECRET (production URLs)
```

The sandbox supports **card payments only**.

## Idempotency

Every state-changing call sends an `Idempotency-Key`. If you do not pass
`idempotency_key`, a random UUID4 is generated, which gives **no**
protection on retry. Persist your own UUID per attempt (for example
`geopayment.core.security.deterministic_key(order.pk, attempt_no)`) and reuse
it when you retry after a timeout. BOG then returns the original order. The
key must be a UUID (`ValidationError` otherwise).

## Operations

| Method | Endpoint | Result |
|---|---|---|
| `create_payment(*, amount, currency="GEL", callback_url, basket=None, redirect_urls=None, external_order_id=None, payment_methods=None, pre_auth=False, ttl=None, language=None, theme=None, buyer=None, config=None, save_card=None, application_type=None, total_discount_amount=None, delivery_amount=None, idempotency_key=None, validate_basket_total=False)` | POST `/ecommerce/orders` | `Payment(CREATED, checkout_url=_links.redirect.href)` |
| `get_payment(order_id)` | GET `/receipt/{id}` | authoritative. `amount` = `request_amount` |
| `get_receipt(order_id) -> dict` | same | raw receipt |
| `refund_payment(order_id, *, amount=None, idempotency_key=None) -> Refund` | POST `/payment/refund/{id}` | `PENDING` (async). `id` = `action_id` |
| `capture_payment(order_id, *, amount=None, description=None, idempotency_key=None)` | POST `/payment/authorization/approve/{id}` | `PENDING` |
| `reject_preauthorization(order_id, *, description=None, idempotency_key=None)` | POST `/payment/authorization/cancel/{id}` | `PENDING`. Only for pre-auth holds |
| `save_card_for_recurring(order_id, *, idempotency_key=None) -> None` | PUT `/orders/{id}/cards` | call after create, **before** redirect |
| `save_card_for_subscription(order_id, ...) -> None` | PUT `/orders/{id}/subscriptions` | requires customer consent |
| `pay_with_saved_card(parent_order_id, *, amount, callback_url, basket=None, external_order_id=None, idempotency_key=None)` | POST `/ecommerce/orders/{parent}` | new order, no redirect, `PENDING` |
| `charge_subscription(parent_order_id, *, callback_url=None, external_order_id=None, idempotency_key=None)` | POST `/ecommerce/orders/{parent}/subscribe` | amount taken from the parent |
| `delete_saved_card(order_id, ...)` | DELETE `/charges/card/{id}` | |
| `create_installment(*, amount, callback_url, months, loan_type="standard", bnpl=False, basket=None, redirect_urls=None, external_order_id=None, ttl=None, language=None, buyer=None, idempotency_key=None) -> Installment` | POST `/ecommerce/orders` | method `bog_loan`, or `bnpl` if `bnpl=True`. `config={"loan": {"type", "month"}}`. **GEL only** |
| `get_installment(order_id) -> Installment` | GET `/receipt/{id}` | mapped with `reject_reason` |
| `parse_callback(body, headers=None)` / `handle_callback(body, headers=None, *, store=None, verify_with_api=True, expected_amount=None, expected_currency=None) -> Payment` | - | see below |

There is **no `cancel_payment`**: for captured payments use `refund_payment`.

### Validation (`builders.validate_order_options` / `normalize_basket`)

* `currency` is one of GEL, USD, EUR, GBP. `callback_url` and `redirect_urls`
  values must be https. The redirect keys may only be `success` and `fail`.
* **A basket or an `external_order_id` is required.** Without a basket, a
  single line `{product_id: external_order_id, quantity: 1, unit_price: amount}`
  is built. Each item needs `product_id`, an int `quantity` >= 1 and
  `unit_price`. Money fields must be >= 0. Extra keys pass through.
* `validate_basket_total=True` (opt-in) checks amount == sum(unit_price x qty)
  + delivery, and rejects discounts.
* `payment_methods` must be unique and in `card, google_pay, apple_pay,
  bog_p2p, bog_loyalty, bnpl, bog_loan, gift_card`. If omitted, every method
  enabled for the merchant is offered. `pre_auth` works only with card,
  google_pay, apple_pay.
* `ttl` is 2..1440 minutes; `language` is `ka`/`en` (lower case); `theme` is
  `light`/`dark`; `save_card` is `recurrent`/`subscription`;
  `application_type` is `web`/`mobile`.
* `config` passes provider options through untouched (`split`, `account`,
  `campaign`, `google_pay`/`apple_pay`, ...). Their shape is not validated
  by the SDK, so consult BOG docs.

## Installments / BNPL

`months` and `loan_type` (the calculator discount code, e.g. `standard` for
installments, `zero` for BNPL, per the docstring) **must come from your
agreement with BOG**. There is no REST calculator: the plan list is exposed
only by BOG's JS SDK (`BOG.Calculator.open`). The installment status map is:
created->CREATED, processing->PENDING, completed->CONFIRMED,
refund_requested->PENDING, refunded->CANCELLED,
refunded_partially->CONFIRMED, rejected->EXPIRED if
`reject_reason == "expiration"` else REJECTED.

Callbacks for installment orders use the same endpoint and signature, and
`handle_callback` returns a **`Payment`** (payment status map). For the
installment status, call `get_installment(order_id)`.

## Payment status map

created->CREATED, processing->PENDING, completed->SUCCEEDED,
rejected->FAILED, refund_requested->PENDING, refunded->REFUNDED,
refunded_partially->PARTIALLY_REFUNDED, auth_requested->PENDING,
blocked->AUTHORIZED, partial_completed->SUCCEEDED (a pre-auth partially
captured; compare `raw["purchase_units"]["transfer_amount"]`).

## Callbacks

* Header `Callback-Signature` = base64 SHA256withRSA over the **raw body
  bytes**. BOG's public key is embedded
  (`signature.BOG_CALLBACK_PUBLIC_KEY`). Header lookup is case-insensitive.
* Verification happens before JSON parsing. Re-serialised JSON or changed
  whitespace fails.
* Payload: `{"body": {"order_id", "order_status": {"key"}, "actions": [...]}, ...}`.
  `event_id = "bog:{order_id}:{status_key}:{last action_id}"`, so a refund
  after a payment is a distinct event.
* `handle_callback` steps: verify, then `get_payment` (default) or
  `payment_from_callback` (`verify_with_api=False`), then
  `check_paid_amount` (only when SUCCEEDED; compares **`transfer_amount`** and
  `currency_code`; a missing transfer amount counts as a mismatch), then
  `ensure_new(store, event_id)`. A mismatch or failed fetch records nothing.
* Client-free functions: `bog_callbacks.parse_callback(body, headers, public_key=None)`,
  `payment_from_callback(event)`, `check_paid_amount(payment, amount, currency)`.

Testing signed callbacks: you cannot sign with BOG's private key. Generate
your own RSA key pair in the test, sign the body with it, and pass the public
PEM as `BOGPaymentsConfig(callback_public_key=...)` (or `public_key=`). The
repo's own tests do this (`tests/bog/test_payments.py`).

## Unverified / limits

* `save_card` behaviour changes on 15 Dec 2026 (the docstring says
  `save_card_for_recurring` is mandatory from then).
* The `expires_in` example in BOG's docs looks like a timestamp, so the SDK
  caches for 300 s unless the value is sane (<= 86400).
