# Contributing

* Work on `development`; do not force-push.
* `pip install -e .[dev]`, then `pytest`, `ruff check .`, `mypy`.
* Reuse `geopayment.core` before writing a helper: money (`to_decimal`,
  `parse_decimal`, `from_minor_units`), validators (`core.validation`), OAuth
  (`TokenCache.call`, `basic_auth_header`, `read_access_token`), callbacks
  (`ensure_new`, `check_expected`), env (`read_env`). A provider module only
  contains provider-specific logic. Use `_` only for genuine internals
  (transport/auth plumbing); everything else is public or in `__all__`.
* Only RESTful/documented provider APIs belong here; there are no legacy
  shims.
* Tests must use mocked HTTP (see `tests/tbc/conftest.py` `FakeSession`);
  never real credentials or real transactions.
* Implement only what the provider documents; do not guess endpoints,
  parameters or signature rules. Cite the doc URL in the module docstring and
  list unverified assumptions.
## The provider standard (every gateway/bank follows this)

1. `XConfig` dataclass: `Secret` credentials, https-only URLs, timeouts,
   `sandbox()` / `from_env()` where the provider has a sandbox.
2. `XClient` taking `(config, *, http=None)`; all I/O through
   `geopayment.core.HTTPClient`; auth via `TokenCache` when tokens are used.
3. Returns `core.models` (`Payment`/`Refund`/`Installment`) with the payload
   in `raw`; status mapped to the core enums, unknown -> `UNKNOWN`.
4. Raises `core.exceptions`; never returns error objects; no secrets or
   request bodies in messages.
5. Implements only the `core.interfaces` protocols it truly supports.
6. Callbacks: verify first, re-fetch state, duplicate store, expected-amount.
7. Mocked-HTTP tests, docs page, doc URLs + unverified assumptions listed.

* New providers implement only the `geopayment.core.interfaces` protocols
  they truly support - no stubs that raise at call time.
* Keep secrets out of logs/exceptions; creation calls are never auto-retried.
