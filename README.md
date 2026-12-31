# GeoPayment [![CI](https://github.com/Lh4cKg/geopayment/actions/workflows/ci.yml/badge.svg)](https://github.com/Lh4cKg/geopayment/actions/workflows/ci.yml)

Python SDK for Georgian payment providers: **TBC**, **Bank of Georgia (BOG)**, **Credo** and **Flitt**. Small (two
runtime dependencies), `Decimal` money,
typed exceptions, verified callbacks, no automatic retries of payment
creation.

> **0.7.0 is a breaking release.** The legacy provider classes were removed;
> see [docs/migration.md](docs/migration.md).

## Install

```bash
pip install geopayment        # Python >= 3.10, requires: cryptography, requests
```

## What is implemented

| Provider | Client                    | API                                                                                |
|----------|---------------------------|------------------------------------------------------------------------------------|
| TBC      | `TBCPaymentsClient`       | Checkout (REST, OAuth)                                                             |
| TBC      | `TBCInstallmentsClient`   | Online installments (REST, OAuth)                                                  |
| BOG      | `BOGPaymentsClient`       | Payment Manager `/payments/v1` (REST, OAuth) incl. installments/BNPL               |
| Credo    | `CredoInstallmentsClient` | Installment Open API (REST)                                                        |
| Credo    | `CredoWidgetClient`       | Widget API (server-to-server JSON; from a downstream integration, manual not seen) |
| Flitt    | `FlittPaymentsClient`     | Flitt API (REST, SHA-1 signature) incl. TBC installments                           |

**Status: implemented and unit-tested with mocked HTTP. None of it is
sandbox-verified or production-proven yet.** See the
[support matrix](docs/providers.md) for operations, unsupported features and
merchant-activation requirements, [usage](docs/providers/README.md), and the
[security model](docs/security.md) (what the SDK does vs. what your app must do).

```python
from decimal import Decimal
from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig

flitt = FlittPaymentsClient(FlittPaymentsConfig.test_mode())  # public shared test merchant
pay = flitt.create_payment(amount=Decimal('10.00'), order_id='o-1',
                           order_desc='Order 1', callback_url='https://shop/cb')
# redirect the customer to pay.checkout_url; never treat the redirect as payment.
payment = flitt.handle_callback(request_body, headers, store=my_store)
```

Every client follows the same standard (config object -> client -> common
`Payment`/`Refund`/`Installment` models -> typed exceptions); see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Package layout

Each provider is a package. The `*Client`/`*Config` classes stay in the
product module (`payments.py`, `installments.py`, `widget.py`) and are
re-exported from the package, so `from geopayment.providers.tbc import
TBCPaymentsClient` and the module paths keep working. Everything that does not
need the network lives in small modules next to them:

| Module                                          | Contents                                                          | bog | tbc | flitt | credo |
|-------------------------------------------------|-------------------------------------------------------------------|:---:|:---:|:-----:|:-----:|
| `payments.py` / `installments.py` / `widget.py` | `*Config` + `*Client` (public entry points)                       | yes | yes |  yes  |  yes  |
| `constants.py`                                  | endpoints, `Literal` types and the runtime sets derived from them | yes | yes |  yes  |  yes  |
| `builders.py`                                   | pure validation, request bodies and response mapping (no HTTP)    | yes | yes |  yes  |  yes  |
| `status.py`                                     | provider status -> core status maps                               | yes | yes |  yes  |   -   |
| `schemas.py`                                    | `TypedDict` / dataclass input shapes                              | yes | yes |   -   |  yes  |
| `transport.py`                                  | tokens, signing, headers and the HTTP call wrapper                | yes | yes |  yes  |   -   |
| `callbacks.py`                                  | callback verification and parsing; needs no client                | yes | yes |  yes  |   -   |
| `signature.py`                                  | signature primitives                                              | yes |  -  |  yes  |   -   |

Credo has no auth, callbacks or status mapping to separate (its status values
are undocumented, so they stay `UNKNOWN`). Shared helpers (`Decimal` money,
`to_api_amount`, validation, token cache) are in `geopayment.core`.

Callbacks can be verified without building a client or credentials-bearing
config; see [docs/providers/README.md](docs/providers/README.md#callbacks-without-a-client).

## Development

```bash
pip install -e .[dev]
pytest && ruff check . && mypy
```

`pytest` skips the sandbox tests unless `RUN_SANDBOX_TESTS=1` is set (they
need provider credentials). Pure modules (`builders`, `status`, `callbacks`,
`transport` helpers) are unit-tested directly, without mocking HTTP.

## License

Copyright (c) 2017 Lasha Gogua. MIT licensed.
