# Security

## What GeoPayment does (verified in source)

| Mechanism | Where |
|---|---|
| `Secret` wrapper: hidden in `repr`/`str`, not picklable, `.reveal()` only at use | `core/secrets.py`. All configs wrap credentials in `__post_init__` |
| HTTPS required for provider base/auth URLs (`ConfigurationError`) | each `*Config.__post_init__` |
| HTTPS required for BOG `callback_url`/`redirect_urls` and TBC `return_url` (`ValidationError`) | builders |
| Timeouts on every request (default 3.05 s connect / 15 s read) | `HTTPClient` |
| POST/creation calls are never retried | `HTTPClient` (`SAFE_METHODS`) |
| One token refresh + retry on 401 only | `TokenCache.call` |
| Error bodies redacted (keys containing authorization, token, secret, password, signature, api-key, key, cookie, card, cvv, pan) | `core/http.py` |
| `verbose` logging: method, URL, redacted headers, never bodies | `HTTPClient` |
| Exceptions carry status/code, not request data or PII | `core/exceptions.py` |
| BOG callback RSA verification over raw bytes, before parsing | `bog/signature.py` |
| Flitt callback/response SHA-1 verification (constant-time) + `merchant_id` check | `flitt/signature.py`, `flitt/callbacks.py` |
| Callback is only a hint: `handle_callback` re-fetches by default | all `handle_callback` |
| Duplicate protection hook | `CallbackStore`, `ensure_new` |
| Amount/currency guard | `check_expected`, `expected_amount=` (BOG, Flitt) |
| Idempotency keys | BOG `Idempotency-Key` (UUID), Flitt `reverse_id`, `deterministic_key()` |
| Redirect allow-list (`https`, host allow-list, no userinfo/backslash tricks) | `core.security.is_safe_redirect_url`. Used by the Credo widget |
| Path-injection guard on ids (`[\w.-]{1,128}`) | `core.validation.identifier` |
| `Decimal` money, <= 2 places, > 0 | `core.money.to_decimal` |

## What the SDK cannot fix (provider limitations)

* TBC Checkout callbacks are **unsigned**: anyone can POST a `PaymentId`. The
  SDK only uses the id and re-fetches. Add an IP allow-list.
* Flitt uses SHA-1 and Credo widget uses MD5, both mandated by the provider.
* The Credo Open API is unauthenticated, as documented.
* Flitt and TBC `callback_url` are not checked for https.

## What your application must do

* **Credentials**: env vars or a secret manager. Wrap them in `Secret`
  immediately. Use `TBCPaymentsConfig.from_env` / `BOGPaymentsConfig.from_env`
  or `geopayment.core.secrets.read_env(prefix, *names)` (its error message
  names the variable, never the value). Never commit them, never render them
  into templates or JS, never put them in exception messages, never call
  `.reveal()` in logging.
* **Separate sandbox and production** configs. Note that the defaults differ:
  TBC Checkout and BOG default to **production**, while TBC Installments and
  Credo Open API default to **sandbox**. Set `base_url` explicitly per
  environment.
* **Callbacks**: verify, re-fetch, validate amount/currency/order, process
  idempotently. Use a shared transactional store (see
  `callbacks-and-webhooks.md`). Use HTTPS endpoints. Apply provider IP
  allow-lists where they are published (TBC, Flitt). Mark callback views
  `csrf_exempt` but keep them doing nothing until verified.
* **Never trust the frontend**: amount, currency and order come from your DB,
  never from the browser. A return/success URL is not payment proof.
* **Retries**: persist the attempt and its idempotency key *before* calling
  the provider. On timeout, reconcile (BOG: retry with the same key; Flitt:
  `get_payment(order_id)`; TBC: no lookup is possible, so do not re-create
  automatically).
* **Logging**: never log credentials, tokens, `Callback-Signature`, Flitt
  `signature`, `rectoken`/`recId`, card data, `personal_number`, the Credo
  `CredoSignedOrder.value`, or raw callback bodies. Log provider, ids, status
  and outcome.
* **Saved cards**: treat `rectoken` (Flitt) and `recId` (TBC) as secrets
  (encrypt them at rest, scope them to the customer). Get explicit customer
  consent (BOG subscriptions require it).
* **Redirects**: redirect only to `checkout_url` returned by the SDK. If you
  handle any other provider-returned URL, guard it with `is_safe_redirect_url`.
* **HTML**: render `CredoSignedOrder.value` with autoescaping on.
* **PCI scope and the TLS of your own endpoints are your responsibility.**
* Use **sandbox credentials or mocks in tests**, never real transactions.
