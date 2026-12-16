# Security model

## What the SDK does

* Money is `Decimal` (max 2 places, > 0); floats are accepted only via `str`.
* Secrets are wrapped in `Secret` (hidden in `repr`, not picklable). Logs and
  error bodies are redacted; exceptions carry status/code, never request
  data, credentials, card data or personal numbers.
* Every request has a timeout. HTTPS is required for provider URLs.
  **POST/creation calls are never retried automatically.** BOG calls carry
  an `Idempotency-Key`, Flitt reversals a `reverse_id`, so *you* can retry
  those safely with the same key.
* Callbacks are verified before parsing where the provider signs them (BOG:
  RSA over the raw body; Flitt: SHA-1 payload signature, merchant id check)
  and, by default, the order is **re-fetched from the provider** so the
  callback is only a hint. TBC callbacks are unsigned: the SDK only ever
  uses their id and fetches the real state.
* `CallbackStore.add_if_new` gives duplicate-callback protection.
  `InMemoryCallbackStore` is process-local.

* `is_safe_redirect_url(url, domains)` guards redirects to provider-returned
  URLs (https only, host allow-list, rejects userinfo/backslash tricks);
  `CredoWidgetClient` uses it. `check_expected`/`expected_amount=` on
  `handle_callback` (BOG, Flitt) raise `AmountMismatchError` when the money
  actually transferred differs from your order. `deterministic_key(...)`
  builds stable idempotency keys so a double click reuses one order.

## What your application must do

* Never treat the customer's browser redirect (`response_url` etc.) as
  proof of payment; fulfil only after `get_payment` / a verified callback.
* Pass the **raw** callback body (BOG signs bytes; re-serialised JSON fails).
* Provide a shared `CallbackStore` (DB/Redis `SET NX`) when running more than
  one worker, and answer HTTP 200 for duplicates.
* Make your own `order_id` / idempotency keys unique and persist them before
  calling the provider; reconcile with `get_*` after timeouts.
* Keep credentials in a secret manager, never in the repo or logs; use sandbox
  credentials and mocks in tests; restrict callback endpoints (provider IP
  allow-lists where documented, e.g. Flitt).
* Apply amount/ownership checks: compare callback/status amount and currency
  with your order.
* PCI scope and your webhook endpoint's TLS are yours.
* Flitt SHA-1 and TBC unsigned callbacks are provider limitations the SDK
  cannot fix.
