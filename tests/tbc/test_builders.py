"""Pure TBC builders / mappers / callbacks: no HTTP, no client."""

from decimal import Decimal

import pytest

from geopayment.core.exceptions import APIError, ValidationError
from geopayment.core.status import InstallmentStatus, PaymentStatus
from geopayment.providers.tbc import builders as b
from geopayment.providers.tbc import callbacks
from geopayment.providers.tbc.constants import TBCPaymentMethod
from geopayment.providers.tbc.schemas import TBCInstallmentProduct
from geopayment.providers.tbc.status import (
    map_installment_status,
    map_payment_status,
)

SID = "a767a276-cddd-43ec-9db3-9f9b39eee02d"


def pay(**kw):
    args = dict(total=Decimal("10.00"), currency="GEL", return_url="https://x.example")
    return b.build_payment_body(**{**args, **kw})


# -- payments ---------------------------------------------------------------


def test_minimal_payment_body():
    assert pay() == {
        "amount": {"currency": "GEL", "total": 10.0},
        "returnurl": "https://x.example",
        "preAuth": False,
    }


def test_full_payment_body():
    body = pay(
        callback_url="https://x.example/cb",
        description="d",
        methods=[5, 7],
        pre_auth=True,
        save_card=True,
        save_card_to_date="1230",
        language="ka",
        merchant_payment_id="m1",
        expiration_minutes=10,
        skip_info_message=True,
        extra="e",
        extra2="e2",
    )
    assert body["language"] == "KA"
    assert body["methods"] == [5, 7]
    assert body["saveCard"] is True and body["saveCardToDate"] == "1230"
    assert body["preAuth"] is True
    assert body["skipInfoMessage"] is True


def test_zero_total_is_allowed_for_card_registration():
    assert pay(total=Decimal("0"), save_card=True)["amount"]["total"] == 0.0


@pytest.mark.parametrize(
    "kw",
    [
        {"currency": "XXX"},
        {"return_url": "http://insecure.example"},
        {"extra": "é"},
        {"extra": "x" * 26},
        {"extra2": "x" * 53},
        {"description": "x" * 31},
        {"methods": [5, 5]},
        {"methods": [99]},
        {"methods": [TBCPaymentMethod.INSTALLMENT], "currency": "USD"},
        {"save_card": True, "methods": [TBCPaymentMethod.APPLE_PAY]},
        {"save_card_to_date": "1330"},
        {"language": "ru"},
    ],
)
def test_payment_validation(kw):
    with pytest.raises(ValidationError):
        pay(**kw)


def test_saved_card_body():
    body = b.build_saved_card_payment_body(
        rec_id="r1",
        amount="5.50",
        currency="GEL",
        merchant_initiated=True,
        merchant_payment_id="m",
        extra="e",
    )
    assert body == {
        "money": {"amount": 5.5, "currency": "GEL"},
        "recId": "r1",
        "preAuth": False,
        "initiator": "merchant",
        "merchantPaymentId": "m",
        "extra": "e",
    }
    with pytest.raises(ValidationError):
        b.build_saved_card_payment_body(rec_id="r", amount=0, currency="GEL")


def test_amount_body():
    assert b.build_amount_body(None) == {}
    assert b.build_amount_body("1.25") == {"amount": 1.25}


def test_payment_from_response():
    p = b.payment_from_response(
        {
            "payId": "p1",
            "status": "Succeeded",
            "amount": 5,
            "currency": "GEL",
            "links": [
                {"rel": "self", "uri": "https://no"},
                {"rel": "approval_url", "uri": "https://pay.example"},
            ],
        }
    )
    assert (p.id, p.status, p.checkout_url) == (
        "p1",
        PaymentStatus.SUCCEEDED,
        "https://pay.example",
    )
    single = b.payment_from_response(
        {"links": {"rel": "approval_url", "uri": "https://one"}}
    )
    assert single.checkout_url == "https://one"
    with pytest.raises(APIError):
        b.payment_from_response([])


# -- installments -----------------------------------------------------------


def test_installment_body_sums_prices_and_accepts_dicts():
    body, total = b.build_installment_body(
        merchant_key="mk",
        products=[
            TBCInstallmentProduct(price="10.00", quantity=2, name="a"),
            {"price": "5.50"},
        ],
        campaign_id="c",
        invoice_id="inv",
    )
    assert total == Decimal("15.50")
    assert body == {
        "merchantKey": "mk",
        "priceTotal": 15.5,
        "products": [
            {"price": 10.0, "quantity": 2, "name": "a"},
            {"price": 5.5, "quantity": 1},
        ],
        "campaignId": "c",
        "invoiceId": "inv",
    }
    _, explicit = b.build_installment_body(
        merchant_key="mk", products=[{"price": "5"}], price_total="20"
    )
    assert explicit == Decimal("20.00")


@pytest.mark.parametrize(
    "products",
    [[], [{"price": "5", "quantity": 0}], [{"price": "5", "quantity": True}]],
)
def test_installment_products_validation(products):
    with pytest.raises(ValidationError):
        b.normalize_products(products)


def test_installment_helper_bodies():
    assert b.merchant_body("mk") == {"merchantKey": "mk"}
    assert b.build_status_changes_body("mk", 5) == {"merchantKey": "mk", "take": 5}
    assert b.build_sync_body("mk") == {"merchantKey": "mk"}
    assert b.build_sync_body("mk", "s1")["synchronizationRequestId"] == "s1"
    for bad in (0, -1, "3"):
        with pytest.raises(ValidationError):
            b.build_status_changes_body("mk", bad)


def test_installment_mappers():
    created = b.installment_from_created(
        {"sessionId": SID}, "https://pay.example", Decimal("5")
    )
    assert created.status is InstallmentStatus.CREATED
    assert created.checkout_url == "https://pay.example"
    with pytest.raises(APIError):
        b.installment_from_created({"sessionId": SID}, None, Decimal("5"))
    with pytest.raises(APIError):
        b.installment_from_created({}, "https://x", Decimal("5"), 200)

    st = b.installment_from_status({"statusId": 8, "amount": "7.00"}, SID)
    assert (st.id, st.status, st.provider_status) == (
        SID,
        InstallmentStatus.CONFIRMED,
        "8",
    )
    assert b.installment_from_status({}).provider_status is None

    parsed = b.parse_status_changes(
        {
            "synchronizationRequestId": "s",
            "totalCount": 1,
            "statusChanges": [{"sessionId": SID, "statusId": 5}],
        }
    )
    assert parsed["changes"][0].status is InstallmentStatus.APPROVED
    assert parsed["synchronization_request_id"] == "s"
    assert b.parse_status_changes({})["changes"] == []


# -- status -----------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        ("Succeeded", PaymentStatus.SUCCEEDED),
        ("WaitingConfirm", PaymentStatus.AUTHORIZED),
        ("PartialReturned", PaymentStatus.PARTIALLY_REFUNDED),
        ("weird", PaymentStatus.UNKNOWN),
        (None, PaymentStatus.UNKNOWN),
    ],
)
def test_payment_status(value, expected):
    assert map_payment_status(value) is expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (8, InstallmentStatus.CONFIRMED),
        ("5", InstallmentStatus.APPROVED),
        (9, InstallmentStatus.PENDING),  # deliberately not CONFIRMED
        (99, InstallmentStatus.UNKNOWN),
        ("x", InstallmentStatus.UNKNOWN),
        (None, InstallmentStatus.UNKNOWN),
    ],
)
def test_installment_status(value, expected):
    assert map_installment_status(value) is expected


# -- callbacks --------------------------------------------------------------


def test_parse_callback_needs_no_client():
    event = callbacks.parse_callback(b'{"PaymentId": "p1"}')
    assert (event.provider, event.event_id, event.resource_id) == (
        "tbc",
        "tbc:p1",
        "p1",
    )


@pytest.mark.parametrize(
    "body", [b"nope", b"[]", b"{}", b'{"PaymentId": 5}', b'{"PaymentId": ""}']
)
def test_parse_callback_rejects_bad_bodies(body):
    with pytest.raises(ValidationError):
        callbacks.parse_callback(body)


def test_old_import_paths_still_work():
    from geopayment.providers.tbc import installments, payments

    for name in (
        "TBCPaymentsClient",
        "TBCPaymentsConfig",
        "TBCPaymentMethod",
        "map_payment_status",
        "STATUS_MAP",
        "CURRENCIES",
        "MMYY_PATTERN",
        "check_ascii",
    ):
        assert hasattr(payments, name), name
    for name in (
        "TBCInstallmentsClient",
        "TBCInstallmentsConfig",
        "TBCInstallmentProduct",
        "map_installment_status",
        "STATUS_MAP",
        "TEST_BASE_URL",
        "PRODUCTION_BASE_URL",
    ):
        assert hasattr(installments, name), name
