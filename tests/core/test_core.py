import logging
import pickle
from decimal import Decimal
from unittest import mock

import pytest
import requests

from geopayment.core import (
    HTTPClient,
    InMemoryCallbackStore,
    InstallmentStatus,
    PaymentStatus,
    Secret,
    constant_time_equals,
    from_minor_units,
    to_decimal,
    to_minor_units,
)
from geopayment.core.exceptions import (
    APIError,
    AuthenticationError,
    GeoPaymentError,
    TimeoutError_,
    TransportError,
    ValidationError,
)
from geopayment.core.http import redact_headers, redact_mapping
from geopayment.core.interfaces import SupportsRefunds

# --- money -----------------------------------------------------------------


@pytest.mark.parametrize(
    "value,minor",
    [
        ("12.34", 1234),
        (Decimal("0.01"), 1),
        (5, 500),
        (19.99, 1999),
    ],
)
def test_minor_units(value, minor):
    assert to_minor_units(value) == minor
    assert from_minor_units(minor) == Decimal(str(value)).quantize(Decimal("0.01"))


@pytest.mark.parametrize(
    "bad", [0, -1, "0", "abc", None, True, Decimal("NaN"), Decimal("Infinity"), "1.005"]
)
def test_invalid_amounts(bad):
    with pytest.raises(ValidationError):
        to_decimal(bad)


# --- secrets ---------------------------------------------------------------


def test_secret_never_leaks():
    s = Secret("hunter2")
    assert "hunter2" not in repr(s) and "hunter2" not in str(s)
    assert "hunter2" not in f"{s!r} {s}"
    assert s.reveal() == "hunter2"
    with pytest.raises(TypeError):
        pickle.dumps(s)


# --- status ---------------------------------------------------------------


def test_status_finality():
    assert PaymentStatus.SUCCEEDED.is_final
    assert not PaymentStatus.PENDING.is_final
    assert not PaymentStatus.UNKNOWN.is_final
    assert InstallmentStatus.CONFIRMED.is_final
    assert not InstallmentStatus.APPROVED.is_final


# --- callbacks -------------------------------------------------------------


def test_duplicate_callback_detected():
    store = InMemoryCallbackStore()
    assert store.add_if_new("evt-1") is True
    assert store.add_if_new("evt-1") is False
    assert store.add_if_new("evt-2") is True


def test_callback_store_expiry():
    store = InMemoryCallbackStore(ttl=-1)
    assert store.add_if_new("a") and store.add_if_new("a")


def test_constant_time_equals():
    assert constant_time_equals("abc", "abc")
    assert not constant_time_equals("abc", "abd")


# --- interfaces ------------------------------------------------------------


def test_capability_protocols_are_structural():
    class OnlyCards:
        def create_payment(self, **kw): ...
        def get_payment(self, i, **kw): ...

    assert not isinstance(OnlyCards(), SupportsRefunds)


# --- redaction -------------------------------------------------------------


def test_redaction():
    assert redact_headers({"Authorization": "Bearer x", "Accept": "a"}) == {
        "Authorization": "***",
        "Accept": "a",
    }
    out = redact_mapping({"client_secret": "x", "n": [{"card_number": "4"}], "ok": 1})
    assert out == {"client_secret": "***", "n": [{"card_number": "***"}], "ok": 1}


# --- HTTP client -----------------------------------------------------------


def _resp(status=200, body='{"a": 1}'):
    r = requests.Response()
    r.status_code = status
    r._content = body.encode()
    return r


def _client(**kw):
    session = mock.Mock(spec=requests.Session)
    return HTTPClient("https://api.example/", session=session, **kw), session


def test_success_and_timeout_always_sent():
    c, s = _client()
    s.request.return_value = _resp()
    res = c.request("POST", "/pay", json={"x": 1})
    assert res.json() == {"a": 1} and res.ok
    kwargs = s.request.call_args.kwargs
    assert s.request.call_args.args[1] == "https://api.example/pay"
    assert kwargs["timeout"] is not None and kwargs["allow_redirects"] is False


def test_http_error_is_redacted_apierror():
    c, s = _client()
    s.request.return_value = _resp(400, '{"error": "bad", "token": "abc"}')
    with pytest.raises(APIError) as ei:
        c.request("POST", "x")
    assert ei.value.status_code == 400
    assert ei.value.body == {"error": "bad", "token": "***"}


@pytest.mark.parametrize("code", [401, 403])
def test_auth_error(code):
    c, s = _client()
    s.request.return_value = _resp(code, "{}")
    with pytest.raises(AuthenticationError):
        c.request("GET", "x")


def test_timeout_and_network_errors():
    c, s = _client()
    s.request.side_effect = requests.exceptions.ReadTimeout()
    with pytest.raises(TimeoutError_):
        c.request("POST", "x")
    s.request.side_effect = requests.exceptions.ConnectionError("boom pw=1")
    with pytest.raises(TransportError) as ei:
        c.request("POST", "x")
    assert "pw=1" not in str(ei.value)
    assert isinstance(ei.value, GeoPaymentError)


def test_post_is_never_retried_but_get_is():
    c, s = _client(max_retries=2)
    s.request.side_effect = requests.exceptions.ConnectionError()
    with pytest.raises(TransportError):
        c.request("POST", "x")
    assert s.request.call_count == 1
    s.request.reset_mock()
    with pytest.raises(TransportError):
        c.request("GET", "x")
    assert s.request.call_count == 3


def test_verbose_logging_hides_credentials(caplog):
    c, s = _client(verbose=True)
    s.request.return_value = _resp()
    with caplog.at_level(logging.INFO, logger="geopayment.http"):
        c.request("GET", "x", headers={"Authorization": "Bearer topsecret"})
    assert "topsecret" not in caplog.text
