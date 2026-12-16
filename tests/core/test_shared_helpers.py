"""Helpers every provider relies on; each is implemented exactly once."""

import uuid
from decimal import Decimal

import pytest

from geopayment.core import (
    InMemoryCallbackStore,
    Secret,
    from_minor_units,
    parse_decimal,
    validation,
)
from geopayment.core.auth import TokenCache, basic_auth_header, read_access_token
from geopayment.core.callbacks import ensure_new
from geopayment.core.exceptions import (
    APIError,
    AuthenticationError,
    ConfigurationError,
    DuplicateCallbackError,
    ValidationError,
)
from geopayment.core.http import HTTPResponse, build_url, error_from_response
from geopayment.core.secrets import read_env
from tests.fakes import make_response


@pytest.mark.parametrize(
    "value,expected",
    [
        ("12.30", Decimal("12.30")),
        (5, Decimal("5")),
        (0, Decimal("0")),  # unlike to_decimal, zero/negatives are legal data
        ("-1", Decimal("-1")),
        (None, None),
        ("", None),
        ("abc", None),
        (True, None),
        ("NaN", None),
        ("Infinity", None),
    ],
)
def test_parse_decimal_is_tolerant(value, expected):
    assert parse_decimal(value) == expected


@pytest.mark.parametrize("minor", [1234, "1234", Decimal("1234")])
def test_from_minor_units_accepts_provider_strings(minor):
    assert from_minor_units(minor) == Decimal("12.34")


def test_parse_uuid():
    value = str(uuid.uuid4())
    assert validation.parse_uuid(value.upper(), "x") == value
    with pytest.raises(ValidationError, match="x must be a UUID"):
        validation.parse_uuid("nope", "x")


def test_require_https_error_type_is_selectable():
    assert validation.require_https("https://a", "u") == "https://a"
    with pytest.raises(ConfigurationError, match="u must be an https URL"):
        validation.require_https("http://a", "u")
    with pytest.raises(ValidationError):
        validation.require_https(None, "u", error=ValidationError)


def test_identifier_text_currency():
    assert validation.identifier("ab-1.x_Z") == "ab-1.x_Z"
    for bad in ("", "a/b", "a b", None, "x" * 129):
        with pytest.raises(ValidationError):
            validation.identifier(bad)
    assert validation.text("ok", "n", 5) == "ok"
    for bad in ("", "toolong", None, 3):
        with pytest.raises(ValidationError):
            validation.text(bad, "n", 5)
    assert validation.currency("gel", {"GEL", "USD"}) == "GEL"
    assert validation.currency("eur") == "EUR"  # any ISO-shaped code
    for bad, allowed in (("GBP", {"GEL"}), ("EU", None), (None, None), (1, {"GEL"})):
        with pytest.raises(ValidationError):
            validation.currency(bad, allowed)


def test_basic_auth_header_and_token_extraction():
    assert basic_auth_header("id", Secret("pw")) == "Basic aWQ6cHc="
    token, body = read_access_token(make_response(200, {"access_token": "t", "x": 1}))
    assert (token, body["x"]) == ("t", 1)
    for bad in ({}, {"access_token": ""}, ["t"]):
        with pytest.raises(APIError):
            read_access_token(make_response(200, bad))


def test_token_cache_call_retries_once_on_401_only():
    tokens = iter(["old", "new", "newer"])
    cache = TokenCache(lambda: (next(tokens), 3600))
    seen = []

    def send(token):
        seen.append(token)
        if token == "old":
            raise AuthenticationError("x", status_code=401)
        return token

    assert cache.call(send) == "new" and seen == ["old", "new"]

    def always_401(token):
        raise AuthenticationError("x", status_code=401)

    with pytest.raises(AuthenticationError):  # second 401 is not retried again
        cache.call(always_401)

    def forbidden(token):
        raise AuthenticationError("x", status_code=403)

    calls = []
    with pytest.raises(AuthenticationError):
        cache.call(lambda t: calls.append(t) or forbidden(t))
    assert len(calls) == 1  # 403 is never retried


def test_ensure_new():
    store = InMemoryCallbackStore()
    ensure_new(store, "a")
    with pytest.raises(DuplicateCallbackError):
        ensure_new(store, "a")
    ensure_new(None, "a")  # no store -> no protection, no error


def test_read_env(monkeypatch):
    monkeypatch.setenv("P_CLIENT_ID", "id")
    monkeypatch.setenv("P_CLIENT_SECRET", "s3cret")
    assert read_env("P_", "client_id", "client_secret") == {
        "client_id": "id",
        "client_secret": "s3cret",
    }
    monkeypatch.delenv("P_CLIENT_SECRET")
    with pytest.raises(ConfigurationError, match="P_CLIENT_SECRET") as error:
        read_env("P_", "client_id", "client_secret")
    assert "id" not in str(error.value).replace("CLIENT_ID", "")


def test_build_url():
    assert build_url("https://a", "/b/c") == "https://a/b/c"
    assert build_url("https://a", "b") == "https://a/b"
    assert build_url("https://a", "https://other/x") == "https://other/x"


def test_error_from_response_redacts_and_classifies():
    def make(status, body):
        raw = make_response(status, body)
        return HTTPResponse(status_code=status, text=raw.text, headers={}, raw=raw)

    error = error_from_response(make(400, {"resultCode": "E1", "client_secret": "x"}))
    assert isinstance(error, APIError) and error.code == "E1"
    assert error.body["client_secret"] == "***"
    assert isinstance(error_from_response(make(401, {})), AuthenticationError)


def test_to_api_amount_is_a_json_number():
    from decimal import Decimal

    from geopayment.core import to_api_amount
    from geopayment.core.money import to_api_amount as direct

    assert to_api_amount is direct  # exported like the other money helpers
    assert to_api_amount(Decimal("12.30")) == 12.3
    assert isinstance(to_api_amount(Decimal("1.00")), float)
