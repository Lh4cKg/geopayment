# Webhooks and callbacks: framework-neutral handler

The rules are in `../references/callbacks-and-webhooks.md`. This page shows
them as code that works with any framework. The Django version with a
transactional store is in `django-integration.md`.

## How callbacks work per provider

* **BOG**: POSTs JSON to `callback_url` with a `Callback-Signature` header (RSA
  over the raw bytes). It is sent for payment, refund and pre-auth changes.
* **Flitt**: POSTs to `server_callback_url` (`callback_url=` in the SDK), as JSON
  or form-encoded, with the `signature` inside. Answering anything other than
  200 triggers retries after 2 s, 1 m, 5 m, 10 m, 1 h and 24 h.
* **TBC Checkout**: POSTs `{"PaymentId": "..."}` with **no signature**. The only
  safe action is to fetch the payment by id.
* **TBC Installments, Credo**: there are no callbacks. Poll instead
  (`installments.md`).

## Shared handler

```python
import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable, Mapping

from geopayment.core import Payment, PaymentStatus
from geopayment.core.exceptions import (
    APIError, AmountMismatchError, DuplicateCallbackError,
    SignatureVerificationError, TransportError, ValidationError,
)
from geopayment.core.security import check_expected

log = logging.getLogger("payments.webhooks")


@dataclass
class Expected:
    amount: Decimal
    currency: str


def handle_webhook(
    provider: str,
    client,                                     # BOGPaymentsClient | FlittPaymentsClient | TBCPaymentsClient
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    store,                                      # shared CallbackStore (Redis/DB)
    lookup: Callable[[str], Expected | None],   # provider id -> YOUR stored amount/currency
    apply: Callable[[Payment], None],           # idempotent status update (row lock + transitions)
) -> int:
    # 1. Authenticity (BOG RSA / Flitt SHA-1). TBC: id only.
    try:
        event = client.parse_callback(raw_body, headers)
    except (SignatureVerificationError, ValidationError):
        log.warning("rejected %s callback", provider)          # never log body/headers
        return 400

    # 2. The order identifier must be one we created.
    expected = lookup(event.resource_id)
    if expected is None:
        log.warning("%s callback for unknown id %s", provider, event.resource_id)
        return 404

    # 3. Re-fetch the authoritative state, check amount/currency, reject duplicates.
    try:
        if provider == "tbc":                                # TBC has no expected_amount
            payment = client.handle_callback(raw_body, headers, store=None)
            if payment.status is PaymentStatus.SUCCEEDED:
                check_expected(payment.amount, payment.currency, expected.amount, expected.currency)
        else:
            payment = client.handle_callback(
                raw_body, headers, store=store,
                expected_amount=expected.amount, expected_currency=expected.currency,
            )
    except DuplicateCallbackError:
        return 200
    except AmountMismatchError:
        log.error("%s amount mismatch for %s: not fulfilling", provider, event.resource_id)
        # flag for manual review in your DB here
        return 200
    except (TransportError, APIError):
        return 503                                           # nothing recorded; provider retries

    # 4. Identity check: the fetched payment is the one we expect.
    if payment.id != event.resource_id:
        log.error("%s id mismatch", provider)
        return 400

    # 5. Idempotent update. It must tolerate being called twice (TBC records only
    #    final statuses, and the store may have recorded the event before a crash).
    apply(payment)
    return 200
```

Why TBC uses `store=None` here: `handle_callback` records TBC events only for
final statuses, and its key includes the status. The idempotent `apply` is
what actually protects you. Using a store with TBC is fine as well.

## A Redis `CallbackStore`

```python
import redis

class RedisCallbackStore:
    """Shared across workers. Not transactional with your DB: if apply() fails
    after add_if_new succeeded, the retry is seen as a duplicate. Keep apply()
    simple and back it with a reconciliation job, or use a DB store in the same
    transaction (see django-integration.md)."""

    def __init__(self, client: redis.Redis, ttl_seconds: int = 7 * 86400):
        self.r, self.ttl = client, ttl_seconds

    def add_if_new(self, key: str) -> bool:
        return bool(self.r.set(f"geopayment:cb:{key}", "1", nx=True, ex=self.ttl))
```

## FastAPI

```python
from fastapi import FastAPI, Request, Response

app = FastAPI()

@app.post("/payments/{provider}/callback")
async def callback(provider: str, request: Request):
    client = CLIENTS.get(provider)              # built once at startup from env
    if client is None:
        return Response(status_code=404)
    raw = await request.body()                  # raw bytes: do NOT use await request.json()
    # The SDK is synchronous (requests). Run it off the event loop:
    from starlette.concurrency import run_in_threadpool
    status = await run_in_threadpool(handle_webhook, provider, client, raw, request.headers,
                                     store=STORE, lookup=lookup_expected, apply=apply_payment)
    return Response(status_code=status)
```

## Flask

```python
from flask import Flask, request

app = Flask(__name__)

@app.post("/payments/<provider>/callback")
def callback(provider):
    client = CLIENTS.get(provider)
    if client is None:
        return "", 404
    raw = request.get_data(cache=True, as_text=False)   # exact bytes
    status = handle_webhook(provider, client, raw, request.headers,
                            store=STORE, lookup=lookup_expected, apply=apply_payment)
    return "", status
```

## Handling invalid callbacks

| Case | Response | Action |
|---|---|---|
| Bad or missing signature, malformed body | 400 | warn, no body in logs. Repeated cases may be an attack: alert |
| Valid signature, unknown order id | 404 (or 200 to stop retries) | investigate: a wrong environment or a merchant mix-up (Flitt `merchant_id` is already checked) |
| Amount or currency mismatch | 200 | do not fulfil; flag; humans reconcile with the provider |
| Re-fetch failed | 503 | the provider retries; nothing recorded |
| Duplicate | 200 | nothing |

## Safe status updates (`apply`)

* Lock the payment row (`SELECT ... FOR UPDATE`) inside a transaction.
* Allow only forward transitions (pending -> paid/failed; paid -> refunded).
  Ignore regressions, because callbacks can arrive out of order.
* Fulfil only on the transition **into** paid, and run side effects after
  commit.
* Treat `UNKNOWN` as "needs reconciliation".
* Record `provider_status` for audit, not `raw` wholesale (it may contain PII).
