import json
from decimal import Decimal

import pytest

from geopayment.core import (
    HTTPClient,
    InMemoryCallbackStore,
    InstallmentStatus,
    PaymentStatus,
    Secret,
)
from geopayment.core.exceptions import (
    APIError,
    ConfigurationError,
    DuplicateCallbackError,
    SignatureVerificationError,
    ValidationError,
)
from geopayment.core.interfaces import (
    SupportsCallbacks,
    SupportsCancellation,
    SupportsInstallments,
    SupportsPreAuthorization,
    SupportsRefunds,
)
from geopayment.providers.flitt import (
    FlittPaymentsClient,
    FlittPaymentsConfig,
    sign,
    verify,
)
from geopayment.providers.flitt.signature import signature_string
from tests.fakes import make_response as R

KEY = "test"
MID = 1549901


@pytest.fixture
def client(session):
    return FlittPaymentsClient(
        FlittPaymentsConfig.test_mode(),
        http=HTTPClient("https://pay.flitt.com", session=session),
    )


def wrap(data):
    return R(200, {"response": data})


def signed(data):
    data = dict(data)
    data["signature"] = sign(KEY, data)
    return data


# -- signature -------------------------------------------------------------


def test_signature_documented_vector():
    # Flitt installments example: https://docs.flitt.com/api/installments/
    params = {
        "server_callback_url": "https://testapi.com/api/callback/",
        "order_id": "test_installment_1",
        "currency": "GEL",
        "merchant_id": 1549901,
        "payment_systems": "installments",
        "payment_method": "x",
        "order_desc": "Test installment payment",
        "amount": 10000,
        "response_url": "https://example.com",
    }
    assert sign("test", params) == "1570574166888217a8d5fb78227ff17c1488be72"


def test_signature_string_rules():
    s = signature_string(
        "k",
        {
            "b": 2,
            "a": 0,
            "c": "",
            "d": None,
            "signature": "x",
            "response_signature_string": "y",
        },
    )
    assert s == "k|0|2"  # sorted, zero kept, empties/excluded dropped


@pytest.mark.parametrize("bad", [True, {"a": 1}, [1]])
def test_signature_rejects_non_scalars(bad):
    with pytest.raises(ValidationError):
        sign("k", {"a": bad})


def test_verify():
    good = signed({"order_id": "x", "amount": 5})
    verify(KEY, good)
    for bad in (
        {**good, "amount": 6},
        {k: v for k, v in good.items() if k != "signature"},
        {**good, "extra": {"n": 1}},
    ):
        with pytest.raises(SignatureVerificationError):
            verify(KEY, bad)


def test_config():
    assert "test" not in repr(FlittPaymentsConfig.test_mode())
    with pytest.raises(ConfigurationError):
        FlittPaymentsConfig(merchant_id="1", secret_key=Secret("k"))
    with pytest.raises(ConfigurationError):
        FlittPaymentsConfig(merchant_id=1, secret_key=Secret("k"), base_url="http://x")


def test_capabilities(client):
    for p in (
        SupportsRefunds,
        SupportsPreAuthorization,
        SupportsInstallments,
        SupportsCallbacks,
    ):
        assert isinstance(client, p)
    assert not isinstance(client, SupportsCancellation)


# -- payments ----------------------------------------------------------------


def test_create_payment_signed_minor_units(client, session):
    session.add(
        "POST",
        "/api/checkout/url",
        wrap(
            {
                "checkout_url": "https://pay.flitt.com/c",
                "payment_id": 805230052,
                "response_status": "success",
            }
        ),
    )
    p = client.create_payment(
        amount=Decimal("100.25"),
        order_id="o1",
        order_desc="d",
        callback_url="https://m/cb",
        pre_auth=True,
        save_card=True,
    )
    assert p.checkout_url == "https://pay.flitt.com/c"
    assert p.status is PaymentStatus.CREATED
    ((_, _, kw),) = session.calls_to("POST", "/api/checkout/url")
    body = kw["json"]["request"]
    assert body["amount"] == 10025 and body["merchant_id"] == MID
    assert body["preauth"] == "Y" and body["required_rectoken"] == "Y"
    sent = dict(body)
    assert sent["signature"] == sign(
        KEY, {k: v for k, v in sent.items() if k != "signature"}
    )
    assert KEY not in json.dumps(kw["json"])  # secret never transmitted


@pytest.mark.parametrize(
    "kw",
    [
        dict(amount="0"),
        dict(amount="1.001"),
        dict(order_id=""),
        dict(order_desc=""),
        dict(currency="GE"),
        dict(extra={"merchant_id": 1}),
        dict(extra={"signature": "x"}),
    ],
)
def test_create_validation(client, kw):
    args = dict(amount="10", order_id="o", order_desc="d")
    args.update(kw)
    with pytest.raises(ValidationError):
        client.create_payment(**args)


def test_failure_body_on_http_200_raises_and_no_retry(client, session):
    session.add(
        "POST",
        "/api/checkout/url",
        wrap(
            {
                "response_status": "failure",
                "error_code": 1008,
                "error_message": "Parameter `amount` is mandatory",
                "request_id": "r",
            }
        ),
    )
    with pytest.raises(APIError) as e:
        client.create_payment(amount="10", order_id="o", order_desc="d")
    assert e.value.code == "1008"
    assert len(session.calls) == 1


def test_get_payment_statuses_and_response_signature(client, session):
    base = {
        "order_id": "o1",
        "amount": "1000",
        "currency": "GEL",
        "response_status": "success",
        "merchant_id": MID,
    }
    cases = {
        "approved": PaymentStatus.SUCCEEDED,
        "declined": PaymentStatus.FAILED,
        "expired": PaymentStatus.EXPIRED,
        "reversed": PaymentStatus.REFUNDED,
        "created": PaymentStatus.PENDING,
        "processing": PaymentStatus.PENDING,
        "weird": PaymentStatus.UNKNOWN,
    }
    for st, want in cases.items():
        session.add(
            "POST", "/api/status/order_id", wrap(signed({**base, "order_status": st}))
        )
        p = client.get_payment("o1")
        assert p.status is want and p.amount == Decimal("10.00")


def test_partial_reversal_status(client, session):
    session.add(
        "POST",
        "/api/status/order_id",
        wrap(
            signed(
                {
                    "order_id": "o",
                    "order_status": "approved",
                    "amount": "1000",
                    "reversal_amount": "300",
                    "response_status": "success",
                }
            )
        ),
    )
    assert client.get_payment("o").status is PaymentStatus.PARTIALLY_REFUNDED


def test_tampered_response_rejected(client, session):
    d = signed(
        {"order_id": "o", "order_status": "approved", "response_status": "success"}
    )
    d["order_status"] = "declined"
    session.add("POST", "/api/status/order_id", wrap(d))
    with pytest.raises(SignatureVerificationError):
        client.get_payment("o")


def test_refund_idempotency_key(client, session):
    session.add(
        "POST",
        "/api/reverse/order_id",
        wrap(
            {
                "reverse_status": "approved",
                "order_id": "o",
                "reversal_amount": "100",
                "response_status": "success",
            }
        ),
    )
    r = client.refund_payment("o", amount="1.00")
    ((_, _, kw),) = session.calls_to("POST", "/api/reverse/order_id")
    assert kw["json"]["request"]["reverse_id"] == r.id
    assert kw["json"]["request"]["amount"] == 100
    assert r.status is PaymentStatus.REFUNDED and r.amount == Decimal("1.00")
    client.refund_payment("o", amount="1.00", reverse_id="fixed")
    assert session.calls[-1][2]["json"]["request"]["reverse_id"] == "fixed"


def test_refund_not_retried(client, session):
    import requests

    session.add(
        "POST", "/api/reverse/order_id", requests.exceptions.ConnectionError("x")
    )
    with pytest.raises(Exception):
        client.refund_payment("o", amount="1")
    assert len(session.calls) == 1


def test_capture(client, session):
    session.add(
        "POST",
        "/api/capture/order_id",
        wrap(
            {
                "capture_status": "captured",
                "order_id": "o",
                "response_status": "success",
            }
        ),
    )
    p = client.capture_payment("o", amount="1.00")
    assert p.status is PaymentStatus.SUCCEEDED
    assert session.calls[-1][2]["json"]["request"]["amount"] == 100


def test_saved_card(client, session):
    session.add(
        "POST",
        "/api/recurring/",
        wrap(
            signed(
                {
                    "order_id": "r1",
                    "order_status": "approved",
                    "amount": "4600",
                    "response_status": "success",
                }
            )
        ),
    )
    p = client.pay_with_saved_card(
        rectoken="tok", amount="46", order_id="r1", order_desc="d"
    )
    assert p.status is PaymentStatus.SUCCEEDED
    with pytest.raises(ValidationError):
        client.pay_with_saved_card(
            rectoken="", amount="1", order_id="r", order_desc="d"
        )


# -- installments --------------------------------------------------------------


def test_installments(client, session):
    session.add(
        "POST",
        "/api/checkout/url",
        wrap(
            {
                "checkout_url": "https://pay.flitt.com/i",
                "payment_id": 1,
                "response_status": "success",
            }
        ),
    )
    inst = client.create_installment(
        amount="100", order_id="i1", order_desc="d", bank="x"
    )
    body = session.calls[-1][2]["json"]["request"]
    assert body["payment_systems"] == "installments"
    assert body["payment_method"] == "x"
    assert inst.checkout_url == "https://pay.flitt.com/i"
    for bank in ("bog", "credo"):
        with pytest.raises(ValidationError):
            client.create_installment(
                amount="100", order_id="i", order_desc="d", bank=bank
            )
    session.add(
        "POST",
        "/api/status/order_id",
        wrap(
            signed(
                {
                    "order_id": "i1",
                    "order_status": "approved",
                    "amount": "10000",
                    "response_status": "success",
                }
            )
        ),
    )
    assert client.get_installment("i1").status is InstallmentStatus.CONFIRMED


# -- callbacks -----------------------------------------------------------------


def cb(**kw):
    d = {
        "order_id": "o1",
        "order_status": "approved",
        "merchant_id": MID,
        "amount": "1000",
        "currency": "GEL",
        "payment_id": 9,
        "response_status": "success",
    }
    d.update(kw)
    return json.dumps(signed(d))


def test_callback_verified_and_refetched(client, session):
    session.add(
        "POST",
        "/api/status/order_id",
        wrap(
            signed(
                {
                    "order_id": "o1",
                    "order_status": "declined",
                    "response_status": "success",
                }
            )
        ),
    )
    # signed "approved" callback must not override the API state
    p = client.handle_callback(cb())
    assert p.status is PaymentStatus.FAILED


def test_callback_without_api(client):
    p = client.handle_callback(cb(), verify_with_api=False)
    assert p.status is PaymentStatus.SUCCEEDED


def test_callback_rejects_bad_signature_before_any_call(client, session):
    body = json.loads(cb())
    body["amount"] = "1"
    with pytest.raises(SignatureVerificationError):
        client.handle_callback(json.dumps(body))
    assert session.calls == []
    unsigned = {k: v for k, v in json.loads(cb()).items() if k != "signature"}
    with pytest.raises(SignatureVerificationError):
        client.parse_callback(json.dumps(unsigned))


def test_callback_wrong_merchant(client):
    with pytest.raises(SignatureVerificationError):
        client.parse_callback(cb(merchant_id=1))


def test_callback_garbage(client):
    with pytest.raises(ValidationError):
        client.parse_callback("not json")


def test_callback_duplicates(client):
    store = InMemoryCallbackStore()
    client.handle_callback(cb(), store=store, verify_with_api=False)
    with pytest.raises(DuplicateCallbackError):
        client.handle_callback(cb(), store=store, verify_with_api=False)
    # a reversal callback is a different event
    client.handle_callback(
        cb(order_status="reversed"), store=store, verify_with_api=False
    )


def test_form_encoded_callback(client):
    from urllib.parse import urlencode

    d = signed({"order_id": "o1", "order_status": "approved", "merchant_id": MID})
    ev = client.parse_callback(urlencode(d))
    assert ev.resource_id == "o1"


def test_installment_minimum_and_merchant_data(client, session):
    assert client.is_installment_available("50") is True
    assert client.is_installment_available("49.99") is False
    assert client.is_installment_available("100", "USD") is False
    with pytest.raises(ValidationError):
        client.create_installment(amount="49.99", order_id="i", order_desc="d")
    assert session.calls == []
    session.add(
        "POST",
        "/api/checkout/url",
        wrap(
            {
                "checkout_url": "https://pay.flitt.com/i",
                "payment_id": 1,
                "response_status": "success",
            }
        ),
    )
    client.create_installment(
        amount="50", order_id="i", order_desc="d", merchant_data="flitt-pay-later"
    )
    assert session.calls[-1][2]["json"]["request"]["merchant_data"] == "flitt-pay-later"


def test_callback_expected_amount(client):
    from geopayment.core.exceptions import AmountMismatchError

    client.handle_callback(
        cb(), verify_with_api=False, expected_amount="10.00", expected_currency="GEL"
    )
    with pytest.raises(AmountMismatchError):
        client.handle_callback(cb(), verify_with_api=False, expected_amount="9.00")
