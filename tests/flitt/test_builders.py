"""Pure Flitt builders / status / transport helpers / callbacks: no HTTP."""

import json
from decimal import Decimal

import pytest

from geopayment.core.exceptions import (
    APIError,
    SignatureVerificationError,
    ValidationError,
)
from geopayment.core.status import InstallmentStatus, PaymentStatus
from geopayment.providers.flitt import builders as b
from geopayment.providers.flitt import callbacks
from geopayment.providers.flitt import signature as sig
from geopayment.providers.flitt.status import (
    map_installment_status,
    map_payment_status,
    map_reverse_status,
)
from geopayment.providers.flitt.transport import build_signed_body, unwrap_response

SECRET = "s3cret"


def checkout(**kw):
    args = dict(amount="10.00", currency="GEL", order_id="o1", order_desc="d")
    return b.build_checkout_params(**{**args, **kw})


# -- builders ---------------------------------------------------------------


def test_checkout_params_use_minor_units_and_flags():
    p = checkout(pre_auth=True, save_card=True, callback_url="https://x.example")
    assert p["amount"] == 1000
    assert p["preauth"] == "Y" and p["required_rectoken"] == "Y"
    assert p["server_callback_url"] == "https://x.example"
    plain = checkout()
    assert plain["preauth"] is None and plain["required_rectoken"] is None


def test_checkout_extra_cannot_override_reserved_or_set_params():
    assert checkout(extra={"custom": 1})["custom"] == 1
    for key in ("signature", "merchant_id", "version", "rectoken", "amount"):
        with pytest.raises(ValidationError, match="extra cannot set"):
            checkout(extra={key: "x"})


@pytest.mark.parametrize(
    "kw",
    [
        {"order_desc": ""},
        {"order_id": ""},
        {"order_id": "x" * 1025},
        {"amount": "0"},
        {"amount": "1.234"},
        {"currency": "XX"},
    ],
)
def test_checkout_validation(kw):
    with pytest.raises(ValidationError):
        checkout(**kw)


def test_other_params():
    assert b.build_status_params("o1") == {"order_id": "o1"}
    assert b.build_capture_params("o1", "GEL", "2.50") == {
        "order_id": "o1",
        "currency": "GEL",
        "amount": 250,
    }
    assert b.build_reverse_params("o1", "r1", "GEL", Decimal("1.00"))["amount"] == 100
    rec = b.build_recurring_params(
        rectoken="tok", amount="3", order_id="o2", order_desc="d"
    )
    assert rec["rectoken"] == "tok" and rec["amount"] == 300
    for bad in ("", None, 5):
        with pytest.raises(ValidationError):
            b.build_recurring_params(
                rectoken=bad, amount="3", order_id="o2", order_desc="d"
            )


def test_reverse_id_is_generated_or_kept():
    assert b.resolve_reverse_id("mine") == "mine"
    assert b.resolve_reverse_id(None) != b.resolve_reverse_id(None)


def test_installment_rules():
    assert b.is_installment_available("50") is True
    assert b.is_installment_available("49.99") is False
    assert b.is_installment_available("500", "usd") is False
    b.check_installment_request("tbc", "50")
    b.check_installment_request("x", "50")
    with pytest.raises(ValidationError, match="bank"):
        b.check_installment_request("bog", "100")
    with pytest.raises(ValidationError, match="at least"):
        b.check_installment_request("tbc", "10")


# -- mappers ----------------------------------------------------------------


def test_minor_to_decimal():
    assert b.minor_to_decimal("1000") == Decimal("10.00")
    assert b.minor_to_decimal(None) is None
    assert b.minor_to_decimal("junk") is None


def test_payment_from_response():
    p = b.payment_from_response(
        {"order_status": "approved", "amount": "1000", "currency": "GEL"}, "o1"
    )
    assert (p.id, p.status, p.amount) == ("o1", PaymentStatus.SUCCEEDED, Decimal("10"))
    partial = b.payment_from_response(
        {"order_status": "approved", "reversal_amount": "100"}, "o1"
    )
    assert partial.status is PaymentStatus.PARTIALLY_REFUNDED


def test_payment_from_checkout():
    p = b.payment_from_checkout(
        {"checkout_url": "https://pay.example", "payment_id": 77},
        order_id="o1",
        amount="10",
        currency="GEL",
    )
    assert p.status is PaymentStatus.CREATED
    assert p.raw["payment_id"] == "77"
    with pytest.raises(APIError):
        b.payment_from_checkout({}, order_id="o1", amount="10", currency="GEL")


def test_capture_and_refund_mappers():
    cap = b.payment_from_capture(
        {"capture_status": "captured"}, order_id="o1", amount="5", currency="gel"
    )
    assert cap.status is PaymentStatus.SUCCEEDED and cap.currency == "GEL"
    unknown = b.payment_from_capture({}, order_id="o1", amount="5", currency="GEL")
    assert unknown.status is PaymentStatus.UNKNOWN
    r = b.refund_from_reverse(
        {"reverse_status": "approved", "reversal_amount": "250"},
        order_id="o1",
        reverse_id="r1",
        amount=Decimal("9"),
    )
    assert (r.id, r.status, r.amount) == ("r1", PaymentStatus.REFUNDED, Decimal("2.50"))
    r2 = b.refund_from_reverse(
        {"reverse_id": "theirs"}, order_id="o1", reverse_id="r1", amount=Decimal("9")
    )
    assert (r2.id, r2.amount) == ("theirs", Decimal("9"))


def test_installment_mappers():
    pay = b.payment_from_response({"order_status": "approved"}, "o1")
    assert b.installment_from_payment(pay).status is InstallmentStatus.CONFIRMED
    created = b.payment_from_checkout(
        {"checkout_url": "https://x.example"},
        order_id="o1",
        amount="60",
        currency="GEL",
    )
    inst = b.installment_from_checkout(created)
    assert inst.status is InstallmentStatus.CREATED
    assert inst.checkout_url == "https://x.example"


# -- status -----------------------------------------------------------------


def test_status_maps():
    assert map_payment_status("DECLINED") is PaymentStatus.FAILED
    assert map_payment_status(None) is PaymentStatus.UNKNOWN
    assert map_installment_status("reversed") is InstallmentStatus.CANCELLED
    assert map_installment_status("zzz") is InstallmentStatus.UNKNOWN
    assert map_reverse_status("processing") is PaymentStatus.PENDING
    assert map_reverse_status(None) is PaymentStatus.UNKNOWN


# -- transport helpers --------------------------------------------------------


def test_build_signed_body_drops_none_and_signs_the_result():
    body = build_signed_body(SECRET, 42, {"order_id": "o1", "x": None, "amount": 100})
    assert "x" not in body
    assert body["merchant_id"] == 42 and body["version"]
    sig.verify(SECRET, body)  # raises if the signature does not match


def test_unwrap_response():
    ok = {"response_status": "success", "order_id": "o1"}
    ok["signature"] = sig.sign(SECRET, ok)
    assert unwrap_response({"response": ok}, 200, secret_key=SECRET, verify=True) == ok

    bad_sig = {**ok, "signature": "0" * 40}
    with pytest.raises(SignatureVerificationError):
        unwrap_response({"response": bad_sig}, 200, secret_key=SECRET, verify=True)
    # verification can be switched off
    unwrap_response({"response": bad_sig}, 200, secret_key=SECRET, verify=False)

    failure = {"response_status": "failure", "error_code": 1018, "error_message": "m"}
    with pytest.raises(APIError) as e:
        unwrap_response({"response": failure}, 200, secret_key=SECRET, verify=True)
    assert e.value.code == "1018"

    for payload in (None, [], {}, {"response": "x"}):
        with pytest.raises(APIError):
            unwrap_response(payload, 200, secret_key=SECRET, verify=True)


# -- callbacks --------------------------------------------------------------


def signed(**kw):
    data = {
        "merchant_id": 42,
        "order_id": "o1",
        "order_status": "approved",
        "amount": "1000",
        "currency": "GEL",
        **kw,
    }
    data["signature"] = sig.sign(SECRET, data)
    return data


def parse(body):
    return callbacks.parse_callback(body, secret_key=SECRET, merchant_id=42)


def test_parse_callback_needs_no_client():
    event = parse(json.dumps(signed()))
    assert event.provider == "flitt"
    assert event.resource_id == "o1"
    assert event.event_id.startswith("flitt:o1:approved:")


def test_wrapped_and_form_encoded_callbacks():
    assert parse(json.dumps({"response": signed()})).resource_id == "o1"
    from urllib.parse import urlencode

    assert parse(urlencode(signed()).encode()).resource_id == "o1"


@pytest.mark.parametrize("body", ["not json", "[]", "5"])
def test_garbage_callback_bodies(body):
    with pytest.raises(ValidationError):
        callbacks.decode_callback_body(body)


def test_callback_rejections():
    tampered = signed()
    tampered["amount"] = "1"
    with pytest.raises(SignatureVerificationError):
        parse(json.dumps(tampered))
    with pytest.raises(SignatureVerificationError, match="merchant_id"):
        callbacks.parse_callback(
            json.dumps(signed()), secret_key=SECRET, merchant_id=999
        )
    with pytest.raises(ValidationError, match="order_id"):
        parse(json.dumps(signed(order_id="")))


def test_payment_from_callback_and_amount_check():
    event = parse(json.dumps(signed()))
    payment = callbacks.payment_from_callback(event)
    assert payment.status is PaymentStatus.SUCCEEDED
    callbacks.check_paid_amount(payment, "10.00", "GEL")
    callbacks.check_paid_amount(payment, None, None)
    with pytest.raises(Exception):
        callbacks.check_paid_amount(payment, "99.00", "GEL")


def test_old_import_paths_still_work():
    from geopayment.providers import flitt
    from geopayment.providers.flitt import payments

    for name in (
        "FlittPaymentsClient",
        "FlittPaymentsConfig",
        "map_payment_status",
        "map_installment_status",
        "BASE_URL",
        "VERSION",
        "ORDER_ID_MAX",
        "INSTALLMENT_BANKS",
        "INSTALLMENT_MIN_AMOUNT",
        "PAYMENT_STATUS",
        "INSTALLMENT_STATUS",
        "minor_to_decimal",
        "payment_from_response",
    ):
        assert hasattr(payments, name), name
    assert flitt.sign is sig.sign and flitt.verify is sig.verify
