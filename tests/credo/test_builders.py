"""Pure Credo builders and parsers: no HTTP, no client."""

import hashlib
from decimal import Decimal

import pytest

from geopayment.core.exceptions import APIError, ValidationError
from geopayment.core.status import InstallmentStatus
from geopayment.providers.credo import builders as b
from geopayment.providers.credo.schemas import CredoWidgetOrder, CredoWidgetProduct

OID = "a767a276-cddd-43ec-9db3-9f9b39eee02d"


def order_body(**kw):
    args = dict(
        shop_id=7,
        order_code="o1",
        personal_number="01001",
        products_name="Phone",
        total_price="100.50",
        lang="en",
    )
    return b.build_order_body(**{**args, **kw})


# -- installment API --------------------------------------------------------


def test_order_body_minimal_and_optional_fields():
    body, price = order_body()
    assert price == Decimal("100.50")
    assert body == {
        "shopId": 7,
        "orderCode": "o1",
        "personalNumber": "01001",
        "productsName": "Phone",
        "totalPrice": 100.5,
        "lang": "en",
    }
    full, _ = order_body(
        sub_merchant_id=3, merchant_branch_id="br", merchant_qr_code="qr"
    )
    assert (full["subMerchantId"], full["merchantBranchId"]) == (3, "br")
    assert full["merchantQrCode"] == "qr"


@pytest.mark.parametrize(
    "kw",
    [
        {"order_code": ""},
        {"personal_number": ""},
        {"products_name": ""},
        {"total_price": "0"},
        {"total_price": "1.234"},
    ],
)
def test_order_body_validation(kw):
    with pytest.raises(ValidationError):
        order_body(**kw)


def test_unwrap_body():
    assert b.unwrap_body({"data": {"a": 1}}, 200) == ({"data": {"a": 1}}, {"a": 1})
    assert b.unwrap_body({"data": None}, 200)[1] == {}
    for bad in (None, [], "x"):
        with pytest.raises(APIError):
            b.unwrap_body(bad, 200)


def test_installment_from_order():
    inst = b.installment_from_order(
        {"data": {"orderId": 5}}, {"orderId": 5}, Decimal("10")
    )
    assert (inst.id, inst.status) == ("5", InstallmentStatus.CREATED)
    with pytest.raises(APIError) as e:
        b.installment_from_order(
            {"errorCode": "E1", "message": "no"}, {}, Decimal("10"), 200
        )
    assert e.value.code == "E1" and "E1" in str(e.value)
    with pytest.raises(APIError):
        b.installment_from_order({}, {}, Decimal("10"))


def test_schedule_otp_and_status_params():
    assert b.build_schedule_params(OID, 12, "ka") == {
        "OrderId": OID,
        "InstallmentPeriod": 12,
        "Lang": "ka",
    }
    for bad in (0, -1, "12"):
        with pytest.raises(ValidationError):
            b.build_schedule_params(OID, bad, "en")
    with pytest.raises(ValidationError):
        b.build_schedule_params("not-a-uuid", 12, "en")

    assert b.build_otp_send_body(OID, "en") == {"orderId": OID, "lang": "en"}
    assert b.build_otp_confirm_body(OID, "012345", "en")["otpCode"] == 12345
    for bad in ("12a", "", "1234567890", -5):
        with pytest.raises(ValidationError):
            b.build_otp_confirm_body(OID, bad, "en")

    assert b.build_order_status_params("o1", "en", 7) == {
        "OrderCode": "o1",
        "Lang": "en",
        "ShopId": 7,
    }
    with pytest.raises(ValidationError):
        b.build_order_status_params("", "en", 7)


def test_installment_from_status_is_never_mapped():
    inst = b.installment_from_status(
        "o1",
        {"data": {}},
        {"applicationStatus": 3, "application": {"installmentAmount": "42.5"}},
    )
    assert inst.status is InstallmentStatus.UNKNOWN
    assert (inst.id, inst.provider_status, inst.amount) == (
        "o1",
        "3",
        Decimal("42.5"),
    )
    empty = b.installment_from_status("o1", {}, {})
    assert empty.provider_status is None and empty.amount is None


# -- widget API -------------------------------------------------------------

PRODUCTS = [CredoWidgetProduct("1", "Phone", 2, 5000)]


def test_check_is_md5_of_products_and_password():
    expected = hashlib.md5(b"1Phone250000pw").hexdigest()
    assert b.compute_check(PRODUCTS, "pw") == expected


def test_widget_payload():
    payload = b.build_widget_payload(
        merchant_id="m", password="pw", products=PRODUCTS, order_code="c1"
    )
    assert payload["products"] == [
        {"id": "1", "title": "Phone", "amount": 2, "price": 5000, "type": 0}
    ]
    assert payload["check"] == b.compute_check(PRODUCTS, "pw")
    with pytest.raises(ValidationError):
        b.build_widget_payload(
            merchant_id="m", password="pw", products=[], order_code="c1"
        )


def test_order_code_defaults_to_unix_time():
    assert b.resolve_order_code("mine") == "mine"
    assert b.resolve_order_code(None).isdigit()


def test_widget_response_parsing():
    ok = {"status": 0, "message": "ok", "data": {"URL": "https://ganvadeba.credo.ge/p"}}
    order = b.order_from_widget_response(ok, 200, "c1")
    assert isinstance(order, CredoWidgetOrder)
    assert (order.url, order.order_code, order.status) == (
        "https://ganvadeba.credo.ge/p",
        "c1",
        0,
    )


@pytest.mark.parametrize(
    "body,status",
    [
        ({"data": {"URL": "http://ganvadeba.credo.ge/p"}}, 200),  # not https
        ({"data": {"URL": "https://evil.example/p"}}, 200),  # foreign host
        ({"data": {"URL": "https://credo.ge.evil.example/p"}}, 200),  # lookalike
        ({"data": {"URL": 5}}, 200),
        ({"data": {}}, 200),
        ({"data": {"URL": "https://ganvadeba.credo.ge/p"}}, 500),
        (None, 200),
        ([], 200),
    ],
)
def test_widget_response_rejections(body, status):
    with pytest.raises(APIError):
        b.order_from_widget_response(body, status, "c1")


def test_widget_error_detail_is_included_only_when_a_string():
    with pytest.raises(APIError, match="bad shop"):
        b.order_from_widget_response({"message": "bad shop"}, 400, "c1")


def test_old_import_paths_still_work():
    from geopayment.providers.credo import installments, widget

    for name in (
        "CredoInstallmentsClient",
        "CredoInstallmentsConfig",
        "SANDBOX_BASE_URL",
        "unwrap",
    ):
        assert hasattr(installments, name), name
    for name in (
        "CredoWidgetClient",
        "CredoWidgetConfig",
        "CredoWidgetProduct",
        "CredoWidgetOrder",
        "DEFAULT_URL",
        "ALLOWED_REDIRECT_DOMAINS",
    ):
        assert hasattr(widget, name), name
