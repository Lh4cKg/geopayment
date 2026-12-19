# Changelog

## 0.8.0 - Unreleased
### Added
* `CredoWidgetClient.sign_order` and `CredoSignedOrder`: sign an order for the
  customer's browser to post to Credo's browser form ("Credo განვადება",
  `ganvadeba.credo.ge/widget/index.php`). Offline, same merchant ID and
  password as `create_order`. `CredoWidgetConfig` gains `browser_url`.
  Provenance matches the Widget API (downstream integration; manual not seen).

## 0.7.0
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
* Provider packages split by responsibility: `constants`, `status`, `schemas`,
  `builders`, `transport`, `callbacks` next to the client modules (see the
  README's package layout). Every previously importable name is still
  available from `geopayment.providers.<name>` and its old module.
  Callback verification/parsing (`bog`, `flitt`, `tbc`) no longer needs a
  client. `Literal` types and runtime validation sets are derived from one
  definition. Input `TypedDict`s (`BasketItem`, `Buyer`, `RedirectUrls`,
  `InstallmentProductDict`) accept plain dicts.
* `core.money.to_api_amount` (exported from `geopayment.core`) is the single
  `Decimal` -> JSON number conversion.
* BOG `pay_with_saved_card` validates its basket like `create_payment`
  (`ValidationError` instead of `KeyError`/unchecked input); BOG callback
  parsing raises `ValidationError`, not `AssertionError`, for a malformed
  `body`; a non-object order response raises `APIError`.
* TBC `create_card_registration` takes explicit keyword arguments; unknown
  keywords now raise `TypeError` instead of being ignored.
* Shared helpers replace per-provider copies: `parse_decimal`,
  `core.validation`, `TokenCache.call`, `basic_auth_header`,
  `read_access_token`, `ensure_new`, `read_env`; module-level `_helpers` made
  public. Dead `HTTPClient(cert=...)` removed.
* Python >= 3.10; packaging moved to `pyproject.toml`; runtime dependencies
  are `cryptography` and `requests` only.
