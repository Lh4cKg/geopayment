# Migration guide (0.6 -> 0.7)

**0.7.0 removes every legacy provider class.** Only the RESTful clients for
TBC, BOG, Credo and Flitt remain. The old classes are in git history (tag
`v0.6.3`/the `main` branch) if you need to pin: `pip install geopayment==0.6.3`.

| Removed | Use instead |
|---|---|
| `TBCProvider` (ecomm `MerchantHandler`, mutual TLS) | **no equivalent**: not a REST API, so not supported. Use `TBCPaymentsClient` (TBC Checkout REST API) - TBC must enable it for your merchant |
| `TBCInstallmentProvider` | `TBCInstallmentsClient` |
| `BogProvider` | `geopayment.providers.bog.BOGPaymentsClient` |
| `IPayProvider` / `IPayInstallmentProvider` (iPay + old installment API) | `BOGPaymentsClient` (`create_installment`); there is **no replacement for the REST installment calculator** (BOG does not offer one in the current API) |
| `CredoProvider` (widget form + MD5) | `CredoInstallmentsClient` (Open API) or `CredoWidgetClient` |
| `geopayment.providers.request.Request/Header`, `providers.utils`, `geopayment.utils.*`, `geopayment.enums.*` | `geopayment.core` (`HTTPClient`, `to_decimal`, `core.currency.numeric_code`, ...) |
| `geopayment.crypto.p12_to_pem` (only needed for the removed mTLS API) | none |
| Django helpers `utils.django.get_client_ip/get_signature` | none (framework specific); BOG callback verification is `BOGPaymentsClient.parse_callback`, or `geopayment.providers.bog.callbacks.parse_callback` when you have no client (see [providers/README.md](providers/README.md#callbacks-without-a-client)) |

Importing a removed name (`from geopayment import TBCProvider`) raises an
`AttributeError` that names the replacement.

## Behaviour differences you must handle

* Errors are **raised** (`geopayment.core.exceptions.*`), not returned as
  `ErrorResponse` objects.
* Results are common models (`Payment`, `Refund`, `Installment`); the provider
  payload is in `.raw`. Statuses map to `PaymentStatus` / `InstallmentStatus`;
  unknown provider values are `UNKNOWN`, never "success".
* Clients take a config object instead of subclass properties:
  `BOGPaymentsClient(BOGPaymentsConfig(client_id=..., client_secret=Secret(...)))`.
* Payment-creating POSTs are never retried by the SDK; use the provider's
  idempotency key (BOG `idempotency_key`, Flitt `reverse_id`) to retry safely.
* Callbacks: verify first, then trust the re-fetched state
  (`handle_callback`), reject duplicates with a `CallbackStore`, and pass
  `expected_amount`.
* Dependencies: only `cryptography` and `requests` remain.
* Naming is uniform: `{Provider}{Product}Client` + `{Provider}{Product}Config`
  (`TBCPaymentsClient`, `TBCInstallmentsClient`, `BOGPaymentsClient`,
  `CredoInstallmentsClient`, `CredoWidgetClient`, `FlittPaymentsClient`), each
  in `geopayment.providers.<provider>.<product>` and also importable straight
  from `geopayment.providers.<provider>`. Provider packages additionally
  contain pure helper modules (`builders`, `status`, `callbacks`, ...); see the
  [package layout](../README.md#package-layout).
* Python >= 3.10.

Silence nothing: there are no deprecation shims. Migrate call sites, then
upgrade.
