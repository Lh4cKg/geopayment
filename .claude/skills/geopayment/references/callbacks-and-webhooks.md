# Callbacks and webhooks

## Per-provider facts

| | TBC Checkout | BOG | Flitt | TBC Installments / Credo |
|---|---|---|---|---|
| Delivered to | `callback_url` | `callback_url` | `callback_url` (`server_callback_url`) | **no callbacks**, poll |
| Authenticity | **none** (unsigned) | RSA SHA256, `Callback-Signature` header, raw body | SHA-1 `signature` inside the payload + `merchant_id` check | - |
| Body | JSON `{"PaymentId"}` | JSON, `body.order_id`, `body.order_status.key`, `body.actions[]` | JSON or form-encoded | - |
| `handle_callback` kwargs | `store` | `store`, `verify_with_api`, `expected_amount`, `expected_currency` | same as BOG | - |
| Event key in store | `tbc:{id}:{fetched status}` (only if final) | `bog:{order}:{status}:{last action}` | `flitt:{order}:{status}:{tran_type}:{reversal}:{payment_id}` | - |
| Client-free | `tbc.callbacks.parse_callback(body)` | `bog.callbacks.parse_callback(body, headers, public_key=None)` | `flitt.callbacks.parse_callback(body, secret_key=, merchant_id=)` | - |

The Credo widget documents no callback. The flows that redirect the
customer back (BOG `redirect_urls`, Flitt `response_url`, TBC `return_url`)
are **navigation only**.

## What `handle_callback` does (BOG/Flitt; TBC is similar without the amount check)

```text
parse_callback(body, headers)            # verify signature -> SignatureVerificationError
                                         # malformed -> ValidationError
payment = get_payment(resource_id)       # default verify_with_api=True (authoritative)
          or payment_from_callback(...)  # verify_with_api=False: payload only
check_paid_amount(payment, expected...)  # only if SUCCEEDED -> AmountMismatchError
ensure_new(store, event_id)              # already seen -> DuplicateCallbackError
return payment
```

Consequences:

* If the fetch fails (`TransportError`/`APIError`), nothing is recorded, so
  the provider's retry is processed normally. Answer non-2xx so the provider
  retries.
* An `AmountMismatchError` is raised before recording, so the event stays
  "new".
* **The store records the event before your code runs.** If your DB update
  then fails or the process dies, a retry of the callback raises
  `DuplicateCallbackError` and the update is lost. Mitigations, best first:
  1. Make the `CallbackStore` write part of **the same DB transaction** as the
     order update (`add_if_new` inside `transaction.atomic()`), so a rollback
     un-records it. See `examples/django-integration.md`.
  2. Or pass `store=None` and make the order update itself idempotent (a
     state-machine transition guarded by a row lock). The re-fetched
     provider state is authoritative, so reprocessing is harmless.
  3. Run a reconciliation job (`get_payment` for stale pending attempts) as a
     safety net in any case.
* `InMemoryCallbackStore` is process-local (24 h TTL). Use it only for tests or
  a single worker.

## `CallbackStore` protocol

```python
class CallbackStore(Protocol):
    def add_if_new(self, key: str) -> bool: ...   # atomic; False if already seen
```

Implement it with a unique DB constraint or Redis `SET key 1 NX EX <ttl>`.

## Mandatory application steps

1. **Raw body.** Pass `request.body` (bytes) unchanged. Never pass
   `json.dumps(request.json)`: BOG's signature covers the exact bytes.
2. **Verify** with the SDK. Never hand-roll the signature check.
3. **Locate your record** by the provider id you stored at creation
   (`event.resource_id`). If it is unknown, log it (without the body) and answer
   200 or 404 according to the provider's retry semantics. Do not create orders
   from callbacks.
4. **Validate amount, currency and ownership** against your DB record, never
   against values from the callback:
   * BOG/Flitt: `handle_callback(..., expected_amount=order.amount, expected_currency=order.currency)`.
   * TBC: `from geopayment.core.security import check_expected; check_expected(payment.amount, payment.currency, order.amount, order.currency)`.
   * Also check that `payment.id` equals the stored provider id, and for Flitt
     that it equals your `order_id`.
5. **Idempotent update** inside a transaction with a row lock. Apply only
   allowed transitions (for example PENDING->SUCCEEDED; never
   SUCCEEDED->PENDING). Fulfil once.
6. **Respond**: 200 on success and on `DuplicateCallbackError`. 400 on
   signature or validation failure (no retry benefit). 5xx on transient
   failures, so the provider retries. On `AmountMismatchError`, flag the order
   for manual review, do **not** fulfil, and answer 200 to stop retries.
7. **Log minimally**: provider, resource id, outcome. Never the body,
   headers, signature or personal numbers.

To get your record before calling `handle_callback` (so you can pass
`expected_amount`), call `client.parse_callback(body, headers)` first. It
verifies the signature, and the second verification inside `handle_callback`
is cheap.

## Success/return URL handling

The customer's return proves nothing. On the return page you may:

* show "processing...", and/or
* call `client.get_payment(provider_id)` (authoritative) and apply the
  **same idempotent update function** as the webhook. This is useful when
  callbacks are delayed.

Never mark an order as paid from query parameters on the return URL.

## Polling providers (no callbacks)

* TBC Installments: a periodic job runs `list_status_changes()`, persists each
  `Installment` idempotently, then calls `sync_status_changes(sync_id)` **after**
  the DB commit. On status 5, decide and call `confirm_installment` or
  `cancel_installment`.
* Credo Open API: poll `get_installment(order_code)` and store
  `provider_status`. The meanings are undocumented, so get them from Credo.
