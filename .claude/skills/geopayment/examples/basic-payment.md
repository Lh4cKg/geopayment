# Basic payment: end to end

Framework-neutral. `db` stands for your persistence layer. Every SDK call
below matches the `v0.8.0` signatures.

## BOG (signed callbacks, idempotency keys)

```python
import uuid
from decimal import Decimal

from geopayment.core import PaymentStatus, InMemoryCallbackStore
from geopayment.core.exceptions import (
    APIError, AmountMismatchError, DuplicateCallbackError,
    SignatureVerificationError, TransportError, ValidationError,
)
from geopayment.providers.bog import BOGPaymentsClient, BOGPaymentsConfig

# 1. Configure (once, at startup). Env: BOG_CLIENT_ID, BOG_CLIENT_SECRET.
config = BOGPaymentsConfig.from_env()            # production URLs
# config = BOGPaymentsConfig.sandbox(client_id=..., client_secret=...)  # sandbox: cards only

# 2. Initialise the client (reuse it; it caches the OAuth token).
bog = BOGPaymentsClient(config)


# 3. Create the payment.
def start_payment(order):
    attempt = db.create_attempt(                # persist BEFORE calling the provider
        order_id=order.id, provider="bog",
        amount=order.total, currency="GEL",
        idempotency_key=str(uuid.uuid4()),
    )
    try:
        pay = bog.create_payment(
            amount=order.total,                  # Decimal from your DB, never from the browser
            currency="GEL",
            callback_url="https://shop.example.ge/payments/bog/callback",
            external_order_id=str(order.id),
            basket=[{"product_id": str(line.sku), "quantity": line.qty,
                     "unit_price": line.unit_price} for line in order.lines],
            redirect_urls={"success": f"https://shop.example.ge/orders/{order.id}/return",
                           "fail": f"https://shop.example.ge/orders/{order.id}/return"},
            language="ka",
            idempotency_key=attempt.idempotency_key,
        )
    except ValidationError:
        db.mark_attempt(attempt, "failed"); raise
    except TransportError:                       # includes TimeoutError_: outcome unknown
        db.mark_attempt(attempt, "unknown")      # retrying with the SAME key is safe on BOG
        raise
    except APIError as e:
        db.mark_attempt(attempt, "failed", error_code=e.code); raise

    # 4. Retrieve the checkout URL and store the provider id.
    db.update_attempt(attempt, provider_id=pay.id, status="pending")
    return pay.checkout_url                      # 5. redirect the customer (HTTP 302)


# 6. Process the callback (webhook view). `raw_body` = exact bytes received.
store = InMemoryCallbackStore()   # single process only; use a DB/Redis store in production

def bog_callback(raw_body: bytes, headers) -> int:
    try:
        event = bog.parse_callback(raw_body, headers)        # verifies the RSA signature
    except (SignatureVerificationError, ValidationError):
        return 400
    attempt = db.find_attempt(provider="bog", provider_id=event.resource_id)
    if attempt is None:
        return 404
    try:
        # 7. Verify the payment: re-fetch authoritative state + amount/currency check.
        payment = bog.handle_callback(
            raw_body, headers, store=store,
            expected_amount=attempt.amount, expected_currency=attempt.currency,
        )
    except DuplicateCallbackError:
        return 200
    except AmountMismatchError:
        db.flag_for_review(attempt, "amount mismatch")       # never fulfil
        return 200
    except (TransportError, APIError):
        return 503                                           # nothing recorded; BOG retries
    # 8. Update the order (idempotent transition).
    apply_status(attempt, payment.status, payment.provider_status)
    return 200


def apply_status(attempt, status: PaymentStatus, provider_status):
    with db.transaction():
        attempt = db.lock_attempt(attempt.id)                # SELECT ... FOR UPDATE
        if attempt.status == "paid" and status is PaymentStatus.SUCCEEDED:
            return                                           # already applied
        if status is PaymentStatus.SUCCEEDED:
            db.mark_attempt(attempt, "paid", provider_status=provider_status)
            db.fulfil_order(attempt.order_id)                # exactly once, inside the lock
        elif status in (PaymentStatus.FAILED, PaymentStatus.EXPIRED, PaymentStatus.CANCELLED):
            db.mark_attempt(attempt, "failed", provider_status=provider_status)
        elif status in (PaymentStatus.REFUNDED, PaymentStatus.PARTIALLY_REFUNDED):
            db.mark_attempt(attempt, status.value, provider_status=provider_status)
        # CREATED / PENDING / AUTHORIZED / UNKNOWN: record provider_status only


# Return page: NOT proof of payment. Optionally ask BOG directly.
def return_page(order_id):
    attempt = db.latest_attempt(order_id)
    payment = bog.get_payment(attempt.provider_id)           # authoritative, safe GET
    apply_status(attempt, payment.status, payment.provider_status)
    return "paid" if payment.status is PaymentStatus.SUCCEEDED else "processing"
```

`apply_status` above does not compare amounts on the return-page path. Before
you fulfil there too, add:

```python
from geopayment.providers.bog.callbacks import check_paid_amount
check_paid_amount(payment, attempt.amount, attempt.currency)   # AmountMismatchError
```

## Flitt variant

```python
import os
from geopayment.core import Secret
from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig

flitt = FlittPaymentsClient(FlittPaymentsConfig(
    merchant_id=int(os.environ["FLITT_MERCHANT_ID"]),
    secret_key=Secret(os.environ["FLITT_SECRET_KEY"]),
))   # tests: FlittPaymentsConfig.test_mode()

pay = flitt.create_payment(
    amount=order.total, currency="GEL",
    order_id=attempt.reference,          # YOUR unique id; becomes Payment.id
    order_desc=f"Order {order.id}",
    callback_url="https://shop.example.ge/payments/flitt/callback",   # SDK does not enforce https
    response_url=f"https://shop.example.ge/orders/{order.id}/return",
)
# On TransportError: flitt.get_payment(attempt.reference) before any new attempt.

payment = flitt.handle_callback(raw_body, headers, store=store,
                                expected_amount=attempt.amount, expected_currency="GEL")
```

## TBC Checkout variant

```python
from geopayment.core.security import check_expected
from geopayment.providers.tbc import TBCPaymentsClient, TBCPaymentsConfig

tbc = TBCPaymentsClient(TBCPaymentsConfig.from_env())   # TBC_API_KEY / TBC_CLIENT_ID / TBC_CLIENT_SECRET

pay = tbc.create_payment(
    amount=order.total, currency="GEL",                  # currency is required
    return_url=f"https://shop.example.ge/orders/{order.id}/return",
    callback_url="https://shop.example.ge/payments/tbc/callback",
    merchant_payment_id=attempt.reference,               # for TBC-side reconciliation
    description=f"Order {order.id}"[:30],
    language="KA",
)
# On TransportError: do NOT create another payment automatically. The SDK cannot
# look a payment up by merchant_payment_id; mark the attempt 'unknown'.

event = tbc.parse_callback(raw_body)                     # UNSIGNED: only an id
attempt = db.find_attempt(provider="tbc", provider_id=event.resource_id)
payment = tbc.handle_callback(raw_body, store=store)     # re-fetches; no expected_amount
check_expected(payment.amount, payment.currency, attempt.amount, attempt.currency)
```
