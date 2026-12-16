"""Opt-in sandbox test: RUN_SANDBOX_TESTS=1 pytest tests/sandbox

Uses only Flitt's publicly documented shared test merchant; creates an order
but never charges anything (no card is submitted)."""

import os

import pytest

from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_SANDBOX_TESTS") != "1",
    reason="set RUN_SANDBOX_TESTS=1 to hit provider sandboxes",
)


def test_create_and_fetch_order():
    import uuid

    client = FlittPaymentsClient(FlittPaymentsConfig.test_mode())
    order_id = f"sdk-sandbox-{uuid.uuid4()}"
    pay = client.create_payment(
        amount="1.00", order_id=order_id, order_desc="sdk sandbox test"
    )
    assert pay.checkout_url
    assert client.get_payment(order_id).provider_status in ("created", "processing")
