# Integrating GeoPayment into an existing application

Worked code is in `../examples/`. This page covers the structure and testing
patterns shared by all of them.

## Before you write code

1. `python -c "import geopayment; print(geopayment.__version__)"` must print
   0.7.0 or later (see SKILL.md, rule zero). Pin the dependency to a git tag,
   for example
   `geopayment @ git+https://github.com/Lh4cKg/geopayment@v0.8.0`, until a
   0.7+ release is on PyPI.
2. Look for an existing payment layer in the app (models, gateway classes,
   webhook views). Extend it; do not create a parallel one.
3. List the operations the business needs and check each one against
   `providers.md`. Report anything unsupported instead of building it.

## Layering

```text
views / API handlers           HTTP only: parse request, call service, map result to response
        │
payments/services.py           business: create attempt, apply status transitions, fulfil order
        │   uses your own interface (PaymentGateway), your own enums
payments/gateways/<prov>.py    the ONLY place that imports geopayment.providers.*
        │   builds configs, calls client, maps Payment/Installment -> GatewayResult,
        │   maps SDK exceptions -> your domain exceptions
geopayment                     config -> client -> HTTP -> models
```

Rules:

* Build configs and clients **once** (at startup or lazily as singletons).
  Clients cache OAuth tokens (`TokenCache` is thread-safe) and hold a
  `requests.Session`.
* Store, per attempt: the provider name, the provider id (`Payment.id`), your
  order reference, the amount (`DecimalField`), the currency, the idempotency
  key / `reverse_id`, `status`, `provider_status`, and timestamps. Do not
  store `raw` blindly, because it may contain personal data.
* Map `PaymentStatus` to your order states in one function, with a
  transition table. Treat `UNKNOWN` as "needs reconciliation", never as success.
* Business code never sees `raw`, provider status strings or SDK exceptions.

## Minimal gateway interface (application-side, illustrative)

```python
from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping, Protocol

@dataclass(frozen=True)
class Checkout:
    provider_id: str
    redirect_url: str

@dataclass(frozen=True)
class GatewayResult:
    provider_id: str
    status: str            # your vocabulary: "paid", "failed", "pending", "refunded", ...
    amount: Decimal | None
    currency: str | None
    provider_status: str | None

class PaymentGateway(Protocol):
    name: str
    def start(self, *, order_ref: str, amount: Decimal, currency: str,
              idempotency_key: str) -> Checkout: ...
    def fetch(self, provider_id: str) -> GatewayResult: ...
    def verify_callback(self, body: bytes, headers: Mapping[str, str],
                        *, expected_amount: Decimal, expected_currency: str) -> GatewayResult: ...
```

This is **your** code, not part of GeoPayment. Keep the provider-specific
keyword arguments inside each adapter, because the SDK signatures differ
(see `architecture.md`, capability protocols).

## Testing

* Inject a fake session:
  `Client(config, http=HTTPClient(config.base_url, session=FakeSession()))`.
  The repo's `tests/fakes.py` (not shipped in the package) shows a ~40-line
  `FakeSession` that routes `(method, path)` to `requests.Response` objects.
  Copy the pattern into your tests.
* OAuth providers make a token call first. Route the token endpoint too:
  TBC Checkout `POST /v1/tpay/access-token`, TBC Installments
  `POST /oauth/token`, BOG `POST <auth_url path>`.
* Unit-test request bodies without HTTP using the pure `builders` functions
  (for example `geopayment.providers.bog.builders.build_order_body`).
* Signed callbacks: for Flitt, sign with `geopayment.providers.flitt.sign`.
  For BOG, generate an RSA key with `cryptography`, sign the bytes with
  PKCS1v15/SHA256, and set `BOGPaymentsConfig(callback_public_key=pem)`.
* Test the idempotency paths: a duplicate callback, a callback for an unknown
  order, an amount mismatch, a failed re-fetch, and a timeout on create.
* **Mocked tests prove only your wiring.** Before going live, run the flow
  against each provider's sandbox (BOG `sandbox()`, Flitt `test_mode()`,
  the TBC/Credo test hosts) and record the result. The SDK itself is not
  sandbox-verified (except the Flitt create/status smoke test).

## Example index

* `../examples/basic-payment.md`: the end-to-end flow for one payment (BOG,
  with Flitt and TBC variants).
* `../examples/installments.md`: TBC, BOG, Flitt and Credo installment flows.
* `../examples/django-integration.md`: models, services, gateways, views,
  transactional callback store.
* `../examples/webhook-integration.md`: framework-neutral webhook handler,
  plus FastAPI and Flask variants.
