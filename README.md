# GeoPayment

Python SDK for Georgian payment providers: **TBC**, **Bank of Georgia (BOG)**,
**Credo** and **Flitt**. Small (two runtime dependencies), `Decimal` money,
typed exceptions, verified callbacks, no automatic retries of payment
creation.

> **0.7.0 is a breaking release.** The legacy provider classes were removed;
> see [docs/migration.md](docs/migration.md).

## Install

```bash
pip install geopayment        # Python >= 3.10, requires: cryptography, requests
```

## What is implemented

| Provider | Client | API |
|---|---|---|
| TBC | `TBCPaymentsClient` | Checkout (REST, OAuth) |
| TBC | `TBCInstallmentsClient` | Online installments (REST, OAuth) |
| BOG | `BOGPaymentsClient` | Payment Manager `/payments/v1` (REST, OAuth) incl. installments/BNPL |
| Credo | `CredoInstallmentsClient` | Installment Open API (REST) |
| Credo | `CredoWidgetClient` | Widget API (server-to-server JSON; from a downstream integration, manual not seen) |
| Flitt | `FlittPaymentsClient` | Flitt API (REST, SHA-1 signature) incl. TBC installments |

**Status: implemented and unit-tested with mocked HTTP. None of it is
sandbox-verified or production-proven yet.** See the
[support matrix](docs/providers.md) for operations, unsupported features and
merchant-activation requirements, [usage](docs/providers/README.md), and the
[security model](docs/security.md) (what the SDK does vs. what your app must do).

```python
from decimal import Decimal
from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig

flitt = FlittPaymentsClient(FlittPaymentsConfig.test_mode())          # public shared test merchant
pay = flitt.create_payment(amount=Decimal('10.00'), order_id='o-1',
                           order_desc='Order 1', callback_url='https://shop/cb')
# redirect the customer to pay.checkout_url; never treat the redirect as payment.
payment = flitt.handle_callback(request_body, headers, store=my_store)
```

Every client follows the same standard (config object -> client -> common
`Payment`/`Refund`/`Installment` models -> typed exceptions); see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Development

```bash
pip install -e .[dev]
pytest && ruff check . && mypy
```

## License

Copyright (c) 2017 Lasha Gogua. MIT licensed.
