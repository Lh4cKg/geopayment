import hashlib

import pytest

from geopayment.core import HTTPClient, Secret
from geopayment.core.exceptions import APIError, ValidationError
from geopayment.providers.credo import (
    CredoWidgetClient,
    CredoWidgetConfig,
    CredoWidgetProduct,
)
from tests.fakes import make_response as R

URL = "https://ganvadeba.credo.ge/widget_api/order.php"


@pytest.fixture
def client(session):
    return CredoWidgetClient(
        CredoWidgetConfig("1", Secret("pw")), http=HTTPClient(URL, session=session)
    )


def test_check_matches_documented_scheme(client):
    p = [CredoWidgetProduct("1", "T", 2, 1000), CredoWidgetProduct("2", "U", 1, 500)]
    assert (
        client.check(p)
        == hashlib.md5(b"1T2" b"1000" b"0" b"2U1" b"500" b"0" b"pw").hexdigest()
    )


def test_from_line_exact_totals():
    assert CredoWidgetProduct.from_line(7, "X", 2, "20.00") == CredoWidgetProduct(
        "7", "X", 2, 1000
    )
    odd = CredoWidgetProduct.from_line(7, "X", 3, "10.00")  # 1000 % 3 != 0
    assert (odd.amount, odd.price, odd.title) == (1, 1000, "X x3")
    for bad in ((7, "X", 0, "1"), (7, "X", 1, "0"), (7, "X", True, "1")):
        with pytest.raises(ValidationError):
            CredoWidgetProduct.from_line(*bad)


def test_create_order(client, session):
    session.add(
        "POST",
        "/widget_api/order.php",
        R(
            200,
            {
                "status": 0,
                "message": "ok",
                "data": {"URL": "https://ganvadeba.credo.ge/pay/abc"},
            },
        ),
    )
    o = client.create_order([CredoWidgetProduct("1", "T", 1, 100)], order_code="ORD1")
    assert o.url.endswith("/pay/abc") and o.order_code == "ORD1"
    body = session.calls[-1][2]["json"]
    assert body["merchantId"] == "1" and "pw" not in str(body)
    assert body["products"][0]["price"] == 100


@pytest.mark.parametrize(
    "resp",
    [
        R(200, {"data": {"URL": "https://evil.example/pay"}}),
        R(200, {"data": {"URL": "http://ganvadeba.credo.ge/pay"}}),
        R(200, {"data": None}),
        R(200, ["x"]),
        R(400, {"message": "bad check"}),
    ],
)
def test_unsafe_or_rejected_orders(client, session, resp):
    session.add("POST", "/widget_api/order.php", resp)
    with pytest.raises(APIError):
        client.create_order([CredoWidgetProduct("1", "T", 1, 100)])
    assert len(session.calls) == 1  # never retried


def test_sign_order_is_offline_and_signed(client):
    import json

    p = [CredoWidgetProduct("1", "ტელეფონი", 2, 1000)]
    o = client.sign_order(p, order_code="A1", mobile="555123")
    assert (o.url, o.field) == (
        "https://ganvadeba.credo.ge/widget/index.php",
        "credoinstallment",
    )
    d = json.loads(o.value)
    assert d["check"] == client.check(p)
    assert (d["merchantId"], d["orderCode"], d["installmentLength"]) == ("1", "A1", 1)
    assert d["products"] == [
        {"id": "1", "title": "ტელეფონი", "amount": 2, "price": 1000, "type": 0}
    ]
    assert "555123" not in repr(o)


def test_sign_order_validation(client):
    p = [CredoWidgetProduct("1", "T", 1, 100)]
    with pytest.raises(ValidationError):
        client.sign_order([])
    for bad in (0, True, "1"):
        with pytest.raises(ValidationError):
            client.sign_order(p, installment_length=bad)
