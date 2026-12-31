---
name: geopayment
description: Build, modify, debug or review payment integrations that use the GeoPayment Python SDK (package `geopayment`, repo Lh4cKg/geopayment) for Georgian providers - TBC Bank (Checkout, Online Installments), Bank of Georgia / BOG Payment Manager (cards, installments, BNPL), Credo Bank (installment Open API, widget) and Flitt. Use whenever code imports `geopayment`, or the task mentions TBC/BOG/Credo/Flitt payments, განვადება / installments, payment callbacks/webhooks, refunds, pre-authorization or saved cards in a Python/Django app.
---

# GeoPayment

Python SDK (>= 3.10; deps `requests`, `cryptography`) for Georgian payment
providers. Every client follows one pattern:

`*Config` (credentials as `Secret`, https-only URLs) -> `*Client(config, *, http=None)`
-> provider REST API via `geopayment.core.HTTPClient` -> common models
(`Payment` / `Refund` / `Installment`, provider payload in `.raw`)
-> typed exceptions (`geopayment.core.exceptions`) -> verified callback
(`handle_callback`) that **re-fetches** the authoritative state.

Facts in this skill were verified against the repository source at `v0.8.0`
(HEAD `79d41ed`). The source is the authority, then tests, then the repo's
docs, then provider docs.

## Rule zero: check the installed version first

**PyPI's newest release is `0.6.3`, the removed legacy API** (`TBCProvider`,
`BogProvider`, ...). The API described here exists only in git tags
`v0.7.0`/`v0.8.0`. A bare `pip install geopayment` gives you the wrong API.

```bash
python -c "import geopayment; print(geopayment.__version__, geopayment.__file__)"
# current API:  pip install "git+https://github.com/Lh4cKg/geopayment@v0.8.0"
```

* `< 0.7`: legacy API. Do not mix it with these examples; read
  `references/troubleshooting.md#version-mismatch` and `docs/migration.md`.
* `0.7.0`: everything here **except** Credo `sign_order`, `CredoSignedOrder`
  and `CredoWidgetConfig.browser_url` (added in 0.8.0).
* Before you use a signature, check it against the installed copy:
  `python -c "import inspect, geopayment.providers.bog as m; print(inspect.signature(m.BOGPaymentsClient.create_payment))"`.

## Development rules (apply to every payment task)

1. Read the relevant reference below **before** you write code.
2. Inspect the installed version and its public API (see above). If it
   differs from this skill, investigate the difference before you propose code.
3. Check whether the SDK already does it (builders, `core.money`,
   `core.security`, `core.validation`, `CallbackStore`). Reuse it. Do not
   re-implement signing, amount conversion, status mapping or validation.
4. Never invent class names, methods, config fields, endpoints or provider
   parameters. If something is not in the source, say it is unsupported.
5. Respect provider differences: refund semantics, callback signing,
   minor vs major units, and status vocabularies all differ (see `providers.md`).
6. Keep provider code in an adapter/gateway module. Business logic (orders,
   fulfilment) talks to your own interface, never to raw provider payloads.
7. Money is `Decimal` (or `str`) end-to-end. Never `float`.
8. Callbacks: verify, re-fetch, check amount/currency/order, process
   idempotently, then answer 200.
9. Never auto-retry payment creation. Retry only with the provider's
   idempotency mechanism (BOG `idempotency_key`, Flitt `reverse_id` /
   unique `order_id`), and reconcile with `get_*` after timeouts.
10. Add or update tests with mocked HTTP (`HTTPClient(session=fake)`). Mocked
    tests do **not** prove sandbox or production behaviour, so say so.
11. Preserve existing behaviour and API contracts unless asked otherwise.
12. Do not modify the installed `geopayment` package to make an app work.

## Providers at a glance

| Client (`geopayment.providers.<p>`) | Pay | Refund | Cancel | Pre-auth | Saved card | Installments | Callback |
|---|---|---|---|---|---|---|---|
| `tbc.TBCPaymentsClient` | yes | via cancel | yes | yes | yes | Checkout method 8 (needs activation) | unsigned, id only |
| `tbc.TBCInstallmentsClient` | - | - | `cancel_installment` | - | - | yes | none (poll) |
| `bog.BOGPaymentsClient` | yes | yes (async) | pre-auth reject only | yes | yes (+subscriptions) | `bog_loan` / `bnpl` | RSA-signed |
| `credo.CredoInstallmentsClient` | - | - | - | - | - | yes (OTP flow) | none |
| `credo.CredoWidgetClient` | - | - | - | - | - | yes (redirect / browser post) | none documented |
| `flitt.FlittPaymentsClient` | yes | yes (reversal) | - | yes | yes | TBC only, >= 50 GEL | SHA-1-signed |

Nothing is sandbox-verified or production-proven (repo statement), apart
from one opt-in Flitt test-merchant test.

## Minimal flow

```python
from decimal import Decimal
from geopayment.core import Secret
from geopayment.providers.bog import BOGPaymentsClient, BOGPaymentsConfig

bog = BOGPaymentsClient(BOGPaymentsConfig.from_env())          # BOG_CLIENT_ID / BOG_CLIENT_SECRET
pay = bog.create_payment(amount=Decimal("25.00"), callback_url="https://shop.ge/pay/bog/cb",
                         external_order_id="order-42",
                         redirect_urls={"success": "https://shop.ge/r/ok", "fail": "https://shop.ge/r/fail"},
                         idempotency_key=attempt.idempotency_key)  # persisted UUID
redirect(pay.checkout_url)                                     # store pay.id first
# webhook: raw bytes, not re-serialised JSON
payment = bog.handle_callback(request.body, request.headers, store=store,
                              expected_amount=order.amount, expected_currency="GEL")
if payment.status is PaymentStatus.SUCCEEDED: ...              # idempotent update
```

The success redirect is **never** proof of payment. Only `get_payment` /
`handle_callback` results are.

## Which reference to read

| Task | Read |
|---|---|
| Understand layers, models, statuses, money, HTTP, auth | `references/architecture.md` |
| Choose a provider / compare capabilities | `references/providers.md` |
| Any TBC work (Checkout or Online Installments) | `references/tbc.md` |
| Any BOG work (payments, installments, BNPL, saved cards) | `references/bog.md` |
| Any Credo work (Open API OTP flow, widget, browser post) | `references/credo.md` |
| Any Flitt work | `references/flitt.md` |
| Webhook endpoints, signature checks, duplicates | `references/callbacks-and-webhooks.md` |
| Credentials, logging, threat model, SDK vs app duties | `references/security.md` |
| Catching / mapping exceptions, timeouts, retries | `references/error-handling.md` |
| Structuring an app integration, testing with fakes | `references/integration-examples.md` |
| Something fails or behaves unexpectedly; version issues | `references/troubleshooting.md` |
| Worked code | `examples/basic-payment.md`, `examples/installments.md`, `examples/django-integration.md`, `examples/webhook-integration.md` |

## Security checklist (details in `references/security.md`)

* Credentials come from env or a secret manager, wrapped in `Secret`. Never
  hardcode them, never send them to the frontend, never log them.
* Verify the callback before trusting it. Pass raw body bytes. TBC callbacks
  are unsigned, so trust only the re-fetched state.
* Compare amount, currency and order identity with **your** DB record.
  `expected_amount` exists only on BOG and Flitt `handle_callback`. For TBC,
  use `geopayment.core.security.check_expected`.
* Callback processing must be idempotent across workers. Use a shared,
  transactional `CallbackStore`, not `InMemoryCallbackStore`, in production.
* Callback/return URLs are HTTPS. BOG and TBC `return_url` are enforced by the
  SDK. Flitt and TBC `callback_url` are **not**, so enforce them yourself.
