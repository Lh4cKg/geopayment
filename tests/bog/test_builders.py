"""Pure builders: no HTTP, no client."""

from decimal import Decimal

import pytest

from geopayment.core.exceptions import APIError, ValidationError
from geopayment.providers.bog import builders as b

OID = "a767a276-cddd-43ec-9db3-9f9b39eee02d"
BASE = dict(
    amount=Decimal("10.00"),
    currency="GEL",
    callback_url="https://shop.example/cb",
    basket=None,
    redirect_urls=None,
    external_order_id="ord-1",
    payment_methods=None,
    pre_auth=False,
    ttl=None,
    language=None,
    theme=None,
    buyer=None,
    config=None,
    save_card=None,
    application_type=None,
    discount=None,
    delivery=None,
)


def body(**kw):
    return b.build_order_body(**{**BASE, **kw})


def test_to_api_amount_is_a_json_number():
    assert b.to_api_amount(Decimal("12.30")) == 12.3
    assert isinstance(b.to_api_amount(Decimal("1.00")), float)


def test_resolve_key_generates_or_validates():
    assert b.resolve_key(None)
    assert b.resolve_key(OID) == OID
    with pytest.raises(ValidationError):
        b.resolve_key("not-a-uuid")


def test_normalize_basket_builds_single_line_from_default():
    lines = b.normalize_basket(None, amount=Decimal("5.00"), default_product_id="p-1")
    assert lines == [{"product_id": "p-1", "quantity": 1, "unit_price": 5.0}]


def test_normalize_basket_needs_a_default():
    with pytest.raises(ValidationError, match="provide a basket"):
        b.normalize_basket(None, amount=Decimal("5"), default_product_id=None)


@pytest.mark.parametrize(
    "item,msg",
    [
        ({"quantity": 1, "unit_price": 1}, "product_id"),
        ({"product_id": "x", "quantity": 0, "unit_price": 1}, "quantity"),
        ({"product_id": "x", "quantity": True, "unit_price": 1}, "quantity"),
        ({"product_id": "x", "quantity": 1}, "unit_price"),
        ({"product_id": "x", "quantity": 1, "unit_price": -1}, ">= 0"),
    ],
)
def test_normalize_basket_rejects_bad_items(item, msg):
    with pytest.raises(ValidationError, match=msg):
        b.normalize_basket([item], amount=Decimal("1"), default_product_id="x")


def test_normalize_basket_converts_money_and_keeps_extra_keys():
    (line,) = b.normalize_basket(
        [{"product_id": "x", "quantity": 2, "unit_price": "1.50", "sku": "S"}],
        amount=Decimal("3.00"),
        default_product_id=None,
    )
    assert line == {"product_id": "x", "quantity": 2, "unit_price": 1.5, "sku": "S"}


def test_basket_total_guard():
    item = {"product_id": "x", "quantity": 2, "unit_price": "1.50"}
    b.normalize_basket(
        [item], amount=Decimal("3.00"), default_product_id=None, validate_total=True
    )
    with pytest.raises(ValidationError, match="basket total"):
        b.normalize_basket(
            [item],
            amount=Decimal("9.00"),
            default_product_id=None,
            validate_total=True,
        )
    with pytest.raises(ValidationError, match="discounts"):
        b.normalize_basket(
            [item],
            amount=Decimal("3.00"),
            default_product_id=None,
            validate_total=True,
            discount=Decimal("1"),
        )


def test_order_body_minimal_and_full():
    assert body() == {
        "callback_url": "https://shop.example/cb",
        "external_order_id": "ord-1",
        "purchase_units": {
            "currency": "GEL",
            "total_amount": 10.0,
            "basket": [{"product_id": "ord-1", "quantity": 1, "unit_price": 10.0}],
        },
    }
    full = body(
        pre_auth=True,
        payment_methods=["card"],
        ttl=30,
        buyer={"full_name": "A B"},
        redirect_urls={"success": "https://s.example", "fail": "https://f.example"},
        discount=Decimal("1.00"),
        delivery=Decimal("2.00"),
        save_card="recurrent",
        application_type="web",
        config={"x": 1},
    )
    assert full["capture"] == "manual"
    assert full["payment_method"] == ["card"]
    assert full["purchase_units"]["total_discount_amount"] == 1.0
    assert full["purchase_units"]["delivery"] == {"amount": 2.0}
    assert full["save_card"] == "recurrent"


@pytest.mark.parametrize(
    "kw,msg",
    [
        ({"currency": "XXX"}, None),
        ({"callback_url": "http://insecure.example"}, None),
        ({"redirect_urls": {"nope": "https://x.example"}}, "success"),
        ({"payment_methods": ["card", "card"]}, "unique"),
        ({"payment_methods": ["bogus"]}, "unknown"),
        ({"pre_auth": True, "payment_methods": ["bnpl"]}, "pre-authorization"),
        ({"ttl": 1}, "ttl"),
        ({"ttl": 1441}, "ttl"),
        ({"language": "xx"}, "language"),
        ({"theme": "blue"}, "theme"),
        ({"save_card": "always"}, "save_card"),
        ({"external_order_id": ""}, "external_order_id"),
        ({"external_order_id": None}, "provide a basket"),
    ],
)
def test_order_validation(kw, msg):
    with pytest.raises(ValidationError, match=msg):
        body(**kw)


def test_order_headers():
    assert b.build_order_headers() == {}
    assert b.build_order_headers("ka", "dark") == {
        "Accept-Language": "ka",
        "Theme": "dark",
    }


def test_saved_card_body_shares_the_basket_path():
    out = b.build_saved_card_order_body(
        total=Decimal("4.00"),
        callback_url="https://shop.example/cb",
        basket=None,
        external_order_id=None,
        parent_order_id="parent-1",
    )
    assert out["purchase_units"]["basket"][0]["product_id"] == "parent-1"
    assert "external_order_id" not in out
    with pytest.raises(ValidationError, match="quantity"):
        b.build_saved_card_order_body(
            total=Decimal("4.00"),
            callback_url="https://shop.example/cb",
            basket=[{"product_id": "x", "quantity": 0, "unit_price": 4}],
            external_order_id=None,
            parent_order_id="parent-1",
        )


def test_small_bodies():
    assert b.build_subscription_body(None, None) == {}
    assert b.build_subscription_body("https://x.example/cb", "e1") == {
        "callback_url": "https://x.example/cb",
        "external_order_id": "e1",
    }
    assert b.build_refund_body(None) == {}
    assert b.build_refund_body(Decimal("1.25")) == {"amount": 1.25}
    assert b.build_capture_body(None, None) == {}
    assert b.build_capture_body("2.50", "ok") == {"amount": 2.5, "description": "ok"}
    assert b.build_reject_body(None) == {}
    assert b.build_reject_body("no") == {"description": "no"}


def test_parse_created_order():
    data = {"id": "1", "_links": {"redirect": {"href": "https://pay.example"}}}
    assert b.parse_created_order(data, 200)["_checkout_url"] == "https://pay.example"
    assert b.parse_created_order({"id": "1"}, 200)["_checkout_url"] is None
    for bad in (None, [], {}, {"id": ""}):
        with pytest.raises(APIError):
            b.parse_created_order(bad, 200)


def test_old_import_paths_still_work():
    from geopayment.providers.bog import payments as old

    for name in (
        "BOGPaymentsClient",
        "BOGPaymentsConfig",
        "map_payment_status",
        "map_installment_status",
        "PAYMENT_METHODS",
        "PAYMENT_STATUS",
        "CURRENCIES",
        "MANUAL_CAPTURE_METHODS",
        "PRODUCTION_API",
        "PRODUCTION_AUTH",
        "SANDBOX_API",
        "SANDBOX_AUTH",
        "resolve_key",
        "check_basket_total",
    ):
        assert hasattr(old, name), name
