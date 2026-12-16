from decimal import Decimal

import pytest

from geopayment.core import HTTPClient, InstallmentStatus
from geopayment.core.exceptions import (
    APIError,
    ConfigurationError,
    ValidationError,
)
from geopayment.providers.credo import CredoInstallmentsClient, CredoInstallmentsConfig
from tests.fakes import make_response as R

OID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
P = "/open-api-installment/api/v1/installments"


@pytest.fixture
def client(session):
    http = HTTPClient("https://openapigatewaysandbox.credo.ge", session=session)
    return CredoInstallmentsClient(CredoInstallmentsConfig(shop_id=7), http=http)


def ok(data=None, **kw):
    return R(
        200,
        {
            "message": None,
            "externalState": 0,
            "state": 0,
            "errorCode": kw.get("errorCode"),
            "data": data,
        },
    )


def create(client):
    return client.create_installment(
        order_code="A1",
        personal_number="01001000000",
        products_name="Phone",
        total_price="1500.50",
    )


def test_config_validation():
    with pytest.raises(ConfigurationError):
        CredoInstallmentsConfig(shop_id="7")
    with pytest.raises(ConfigurationError):
        CredoInstallmentsConfig(shop_id=7, base_url="http://x")
    assert "sandbox" in CredoInstallmentsConfig(shop_id=7).base_url


def test_create(client, session):
    session.add(
        "POST",
        f"{P}/order",
        ok({"orderId": OID, "termSelection": True, "installmentConditions": []}),
    )
    inst = create(client)
    assert inst.id == OID and inst.status is InstallmentStatus.CREATED
    assert inst.amount == Decimal("1500.50")
    ((_, _, kw),) = session.calls_to("POST", f"{P}/order")
    assert kw["json"]["shopId"] == 7 and kw["json"]["totalPrice"] == 1500.5
    assert "Authorization" not in kw["headers"]


def test_create_without_order_id_raises_without_pii(client, session):
    session.add("POST", f"{P}/order", ok(None, errorCode="KYC"))
    with pytest.raises(APIError) as e:
        create(client)
    assert "01001000000" not in str(e.value) + repr(e.value.body)


def test_create_not_retried_on_error(client, session):
    session.add("POST", f"{P}/order", R(500, {}))
    with pytest.raises(APIError):
        create(client)
    assert len(session.calls_to("POST", f"{P}/order")) == 1


@pytest.mark.parametrize(
    "kw",
    [
        dict(total_price="0"),
        dict(total_price="1.005"),
        dict(order_code=""),
        dict(personal_number=""),
    ],
)
def test_create_validation(client, kw):
    args = dict(
        order_code="A1", personal_number="1", products_name="x", total_price="10"
    )
    args.update(kw)
    with pytest.raises(ValidationError):
        client.create_installment(**args)


def test_schedule(client, session):
    session.add(
        "GET", f"{P}/schedule", ok({"standardPayments": [], "consentText": "c"})
    )
    out = client.get_schedule(OID, 12)
    assert out["consentText"] == "c"
    ((_, _, kw),) = session.calls_to("GET", f"{P}/schedule")
    assert kw["params"] == {"OrderId": OID, "InstallmentPeriod": 12, "Lang": "en"}
    with pytest.raises(ValidationError):
        client.get_schedule("nope", 12)
    with pytest.raises(ValidationError):
        client.get_schedule(OID, 0)


def test_otp_flow(client, session):
    session.add("POST", f"{P}/otp-send", ok({"status": "s", "redirectUrl": "u"}))
    session.add("POST", f"{P}/otp-confirm", ok({"status": "x"}))
    assert client.send_otp(OID)["redirectUrl"] == "u"
    client.confirm_otp(OID, "004321")
    ((_, _, kw),) = session.calls_to("POST", f"{P}/otp-confirm")
    assert kw["json"] == {"orderId": OID, "otpCode": 4321, "lang": "en"}
    for bad in ("12a", "", "1" * 10):
        with pytest.raises(ValidationError):
            client.confirm_otp(OID, bad)


def test_status_is_unknown_with_provider_status(client, session):
    session.add(
        "GET",
        f"{P}/order-status",
        ok(
            {
                "applicationStatus": 3,
                "customer": {"personalNumber": "x"},
                "application": {
                    "orderCode": "A1",
                    "installmentAmount": 100.5,
                    "merchantId": 7,
                },
            }
        ),
    )
    inst = client.get_installment("A1")
    assert inst.status is InstallmentStatus.UNKNOWN
    assert inst.provider_status == "3" and inst.amount == Decimal("100.5")
    ((_, _, kw),) = session.calls_to("GET", f"{P}/order-status")
    assert kw["params"] == {"OrderCode": "A1", "Lang": "en", "ShopId": 7}


def test_non_object_response(client, session):
    session.add("GET", f"{P}/order-status", R(200, ["x"]))
    with pytest.raises(APIError):
        client.get_installment("A1")
