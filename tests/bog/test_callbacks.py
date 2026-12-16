"""Callback parsing needs no client and no HTTP."""

import json
from decimal import Decimal

import pytest

from geopayment.core.exceptions import SignatureVerificationError, ValidationError
from geopayment.core.status import PaymentStatus
from geopayment.providers.bog import callbacks


@pytest.fixture(autouse=True)
def signature_ok(monkeypatch):
    monkeypatch.setattr(callbacks, "verify_callback_signature", lambda *a: None)


def raw(body):
    return json.dumps({"event": "order_payment", "body": body}).encode()


def test_parse_callback():
    event = callbacks.parse_callback(
        raw(
            {
                "order_id": "o1",
                "order_status": {"key": "completed"},
                "actions": [{"action_id": "a1"}, {"action_id": "a2"}],
            }
        )
    )
    assert event.provider == "bog"
    assert event.resource_id == "o1"
    assert event.event_id == "bog:o1:completed:a2"


def test_missing_actions_and_status_still_parse():
    event = callbacks.parse_callback(raw({"order_id": "o1"}))
    assert event.event_id == "bog:o1:None:None"


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b"[]",
        json.dumps({"body": None}).encode(),
        json.dumps({"body": "text"}).encode(),  # was an assert
        json.dumps({"body": {}}).encode(),
        json.dumps({"body": {"order_id": 5}}).encode(),
    ],
)
def test_bad_payload_raises_validation_error_not_assertion(payload):
    with pytest.raises(ValidationError):
        callbacks.parse_callback(payload)


def test_signature_is_checked_first(monkeypatch):
    def reject(*a):
        raise SignatureVerificationError("bad")

    monkeypatch.setattr(callbacks, "verify_callback_signature", reject)
    with pytest.raises(SignatureVerificationError):
        callbacks.parse_callback(b"not even json")


def test_public_key_override_is_forwarded(monkeypatch):
    seen = []
    monkeypatch.setattr(
        callbacks, "verify_callback_signature", lambda *a: seen.append(a)
    )
    callbacks.parse_callback(raw({"order_id": "o1"}), public_key="KEY")
    assert seen[0][2] == "KEY"


def test_payment_from_callback_and_amount_check():
    event = callbacks.parse_callback(
        raw(
            {
                "order_id": "o1",
                "order_status": {"key": "completed"},
                "purchase_units": {"transfer_amount": "10.00", "currency_code": "GEL"},
            }
        )
    )
    payment = callbacks.payment_from_callback(event)
    assert payment.status is PaymentStatus.SUCCEEDED
    callbacks.check_paid_amount(payment, Decimal("10.00"), "GEL")
    callbacks.check_paid_amount(payment, None, None)  # nothing expected
    with pytest.raises(Exception):
        callbacks.check_paid_amount(payment, Decimal("99.00"), "GEL")
