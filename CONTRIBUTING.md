# Contributing

* Work on `development`; do not force-push.
* `pip install -e .[dev]`, then `pytest`, `ruff check .`, `mypy`.
* Reuse `geopayment.core` before writing a helper: money (`to_decimal`,
  `to_api_amount`, `parse_decimal`, `to_minor_units`, `from_minor_units`), validators (`core.validation`), OAuth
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

## Module layout inside a provider package

Keep I/O and pure logic apart. Add a module only when the provider has
something to put in it (no empty placeholders):

* `payments.py` / `installments.py` / `widget.py` - the `XConfig` and `XClient`
  classes, **defined there** (`tests/test_public_api.py` checks that each
  class's module is named after its product), plus re-exports of names that
  used to live there. Orchestration only.
* `constants.py` - endpoints, `Literal` aliases, and runtime validation sets
  derived from them with `typing.get_args` so types and checks cannot drift.
* `status.py` - provider status -> `core.status` maps and `map_*_status()`.
* `schemas.py` - `TypedDict` / dataclass inputs. `total=False` (Python 3.10
  has no `NotRequired`); validate required keys at runtime, keep accepting
  plain `dict`s.
* `builders.py` - pure validation, request-body builders and response mappers.
  No HTTP, no clock/randomness except idempotency keys; unit-test them
  directly.
* `transport.py` - tokens, signing, headers and the single HTTP call wrapper.
* `callbacks.py` - verification and parsing that does not need the client.
  Raise `ValidationError`/`SignatureVerificationError`; never use `assert` for
  runtime validation, and keep imports at module top level.
* `signature.py` - signature primitives, if the provider has them.

Amounts: validate with `to_decimal`, then convert once with `to_api_amount`
(JSON numbers) or `to_minor_units` (integer minor units). Do not scatter
`float(...)` / `int(...)` conversions. Never remove a name that was importable
from `geopayment.providers.<name>[.<module>]`; re-export it instead.

* New providers implement only the `geopayment.core.interfaces` protocols
  they truly support - no stubs that raise at call time.
* Keep secrets out of logs/exceptions; creation calls are never auto-retried.
