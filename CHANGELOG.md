# Changelog

## 0.7.0 - Unreleased
### Removed (breaking)
* All legacy provider classes: `TBCProvider`, `TBCInstallmentProvider`,
  `BogProvider`, `IPayProvider`, `CredoProvider`, plus their request/response
  models, `providers.request`, `providers.utils`, `geopayment.utils.*`,
  `geopayment.enums`, `geopayment.crypto`, the Django helpers and `docs/old`.
  The ecomm/mutual-TLS API is not supported (no REST equivalent). Dependencies
  `pydantic`, `multidict`, `pyOpenSSL` dropped. See docs/migration.md.
### Added
* Uniform naming: `{Provider}{Product}Client`/`Config`, module per product.
* `geopayment.core`: models, status enums, `Decimal` money, `Secret`,
  hardened `HTTPClient`, token cache, callback duplicate protection,
  capability protocols.
* `TBCPaymentsClient`, `TBCInstallmentsClient`, `BOGPaymentsClient` (signed
  callbacks), `CredoInstallmentsClient`, `FlittPaymentsClient`.
* Tests (mocked HTTP), docs: provider matrix, security, migration.
* `split_amount`, `deterministic_key`, `is_safe_redirect_url`,
  `check_expected` / `AmountMismatchError`; `expected_amount` on BOG and
  Flitt `handle_callback`; BOG `validate_basket_total`; Flitt installment
  minimum (50 GEL) and `merchant_data`; `CredoWidgetClient`.
### Changed
* Shared helpers replace per-provider copies: `parse_decimal`,
  `core.validation`, `TokenCache.call`, `basic_auth_header`,
  `read_access_token`, `ensure_new`, `read_env`; module-level `_helpers` made
  public. Dead `HTTPClient(cert=...)` removed.
* Python >= 3.10; packaging moved to `pyproject.toml`; runtime dependencies
  are `cryptography` and `requests` only.
