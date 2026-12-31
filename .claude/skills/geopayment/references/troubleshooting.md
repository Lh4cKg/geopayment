# Troubleshooting

## Version mismatch

| Symptom | Cause / fix |
|---|---|
| `ImportError: cannot import name 'BOGPaymentsClient'` | 0.6.x is installed (PyPI's latest is 0.6.3). Install a git tag `v0.7.0`/`v0.8.0` |
| `AttributeError: geopayment.TBCProvider was removed in 0.7.0; use ...` | legacy code on 0.7+. Migrate using `docs/migration.md` (the table maps every old class) |
| `ImportError: CredoSignedOrder` / `sign_order` missing / `browser_url` TypeError | 0.7.0 is installed; these were added in 0.8.0 |
| An app on 0.6.x needs a fix | do not port 0.7 examples. The legacy API (`TBCProvider`, `BogProvider`, `IPayProvider`, `CredoProvider`, pydantic models) is entirely different. Read the installed source in site-packages. The repo has tag `v0.6.2` but **no `v0.6.3` tag**, although `docs/migration.md` mentions one |

Legacy-to-current map (from `docs/migration.md`): `TBCProvider` (ecomm/mTLS)
has **no equivalent**, so use `TBCPaymentsClient` (Checkout REST, which TBC
must enable). `TBCInstallmentProvider` -> `TBCInstallmentsClient`.
`BogProvider`/`IPayProvider`/`IPayInstallmentProvider` -> `BOGPaymentsClient`
(no REST calculator replacement). `CredoProvider` -> `CredoInstallmentsClient`
or `CredoWidgetClient`. Errors are now raised, not returned. Results are
common models. There are no deprecation shims. Note: `docs/migration.md`
mentions `core.currency.numeric_code`, which **does not exist** in the source.

## Configuration

| Symptom | Cause |
|---|---|
| `ConfigurationError: base_url must be an https URL` | an `http://` URL was used, for example a local mock server. Inject `http=HTTPClient(...)` instead |
| `ConfigurationError: merchant_id must be an integer` (Flitt) | env vars are strings, so use `int(os.environ[...])` |
| `ConfigurationError: shop_id must be an integer` (Credo) | same |
| `ConfigurationError: missing environment variable BOG_CLIENT_ID` | `from_env` prefix/name. `from_env` always uses **production** URLs |
| Real money hit in "testing" | BOG and TBC Checkout default to production. Use `BOGPaymentsConfig.sandbox(...)` or set `base_url` explicitly |
| Calls go to a sandbox in production | TBC Installments and Credo Open API default to sandbox, so pass the production `base_url` |

## Requests

| Symptom | Cause |
|---|---|
| `ValidationError: provide a basket, or external_order_id ...` (BOG) | BOG needs a basket or an `external_order_id` |
| `ValidationError: amount supports at most 2 decimal places` | quantize **before** calling, deliberately (do not silently round customer money) |
| `ValidationError: amount must be greater than zero` | zero amounts are rejected. For TBC card saving, use `create_card_registration` |
| `ValidationError: installment (8) supports GEL only` / `save_card is not allowed with ...` (TBC) | method constraints, see `tbc.md` |
| `ValidationError: description must be at most 30 characters` (TBC) | TBC limit; `extra` <= 25 and `extra2` <= 52, ASCII |
| `ValidationError: Flitt installments need at least 50 GEL` | check `FlittPaymentsClient.is_installment_available` first |
| `ValidationError: parameter 'x' cannot be signed` (Flitt) | booleans and nested values in `extra`. Serialise them to a string |
| `ValidationError: idempotency_key must be a UUID` (BOG) | use `uuid.uuid4()` or `core.security.deterministic_key(...)` |
| `ValidationError: session_id must be a UUID` (TBC inst.) / `order_id must be a UUID` (Credo OTP) | the wrong id was passed. Credo OTP uses `Installment.id` (Credo `orderId`), while `get_installment` uses **your** `order_code` |
| `ValidationError: invalid identifier` | the id has characters outside `[A-Za-z0-9_.-]` or is longer than 128 |
| `APIError` on HTTP 200 | TBC `httpStatusCode` / Flitt `response_status` / Credo missing `orderId`. Read `e.code` |
| `AuthenticationError(status_code=400)` (TBC) | wrong `client_id`/`client_secret` |
| Repeated `AuthenticationError` 401 | the token was refreshed once and is still rejected: credentials or product not activated (TBC installments: may mean "no active installment") |
| GETs fail on transient errors | the default `max_retries=0`. Inject `HTTPClient(base_url, max_retries=2)` (GETs only) |

## Callbacks

| Symptom | Cause |
|---|---|
| BOG `SignatureVerificationError: invalid callback signature` on genuine callbacks | the body was re-serialised or decoded/re-encoded, or the framework consumed the stream. Pass the raw `request.body` bytes. Check whether a proxy rewrites bodies |
| BOG `Callback-Signature header missing` | the header was stripped by a proxy/WAF, or the request is not from BOG |
| Flitt `callback merchant_id mismatch` | a test-merchant callback hit the production config, or the reverse |
| `DuplicateCallbackError` on the first delivery after a crash | the store recorded the event and then your update failed. Use a transactional store (see `callbacks-and-webhooks.md`) |
| TBC same callback processed twice | TBC events are recorded only for **final** statuses. Make the update idempotent |
| `AmountMismatchError` with a correct BOG order | BOG compares `transfer_amount`, and the receipt had none (it counts as a mismatch) or the amount was a partial capture. Inspect `get_receipt` |
| `handle_callback` returns `Payment` for a BOG installment | by design. Use `get_installment(order_id)` for `InstallmentStatus` |
| Order stuck "pending" | the callback was never delivered (URL not https/public, firewall). Run a reconciliation job using `get_payment` |

## Statuses

* `UNKNOWN` means an unmapped provider value; read `provider_status`. It is
  never success.
* Credo is **always** `UNKNOWN` after creation, by design.
* BOG `partial_completed` -> `SUCCEEDED`: check `raw["purchase_units"]["transfer_amount"]`.
* Flitt `approved` with `reversal_amount > 0` -> `PARTIALLY_REFUNDED`.
* TBC installment 9 (pending disbursement) is `PENDING`, not `CONFIRMED`.

## Where documentation is thin (verify with the provider)

* The Credo Widget API and browser post come from a downstream integration;
  the manual was not seen by the SDK authors.
* Credo status values and the production URL are undocumented in public.
* TBC installments `priceTotal` semantics with quantity > 1, and whether
  Checkout uses `TEST_BASE_URL` for sandbox.
* BOG `config` passthrough shapes (`split`, `campaign`, ...) and BNPL
  `loan_type` codes.
* README says "0.7.0 is a breaking release" while `__version__` is `0.8.0`, and
  CHANGELOG marks 0.8.0 "Unreleased" although a `v0.8.0` tag exists.
