# Provider usage

All clients are constructed from a config object, return common models
(`Payment`, `Refund`, `Installment`, with the provider payload in `raw`) and
raise `geopayment.core.exceptions.*`.

```python
from decimal import Decimal
from geopayment.core import Secret, InMemoryCallbackStore
```

Each provider package keeps its client in `payments.py` / `installments.py` /
`widget.py` and its pure logic in `constants.py`, `status.py`, `schemas.py`,
`builders.py`, `transport.py` and `callbacks.py` (see the layout table in the
[top-level README](../../README.md#package-layout)). You normally only import
the clients from `geopayment.providers.<name>`; the other modules are public
and useful for typing (`BasketItem`, `Language`, ...), status mapping
(`map_payment_status`) and callbacks.

Input types such as `BasketItem`, `Buyer`, `RedirectUrls` (BOG) and
`InstallmentProductDict` (TBC) are `TypedDict`s for editor/type-checker help;
plain `dict`s are still accepted and validated at runtime. All keys are
optional in the type (Python 3.10 has no `NotRequired`); required keys are
enforced at runtime with `ValidationError`.

## TBC Checkout
```python
from geopayment.providers.tbc import TBCPaymentsConfig, TBCPaymentsClient
tbc = TBCPaymentsClient(TBCPaymentsConfig(api_key=Secret(...), client_id=..., client_secret=Secret(...)))
p = tbc.create_payment(amount=Decimal('10.00'), currency='GEL', ...)
# redirect to p.checkout_url; on callback (only PaymentId, unsigned):
payment = tbc.handle_callback(body, headers, store=store)  # re-fetches state
```
See the class docstrings for pre-auth (`capture_payment`), saved cards,
`refund_payment`. TBC installments: `TBCInstallmentsClient` (poll
`list_status_changes`, then `sync_status_changes`).

## BOG Payment Manager
```python
from geopayment.providers.bog import BOGPaymentsConfig, BOGPaymentsClient
bog = BOGPaymentsClient(BOGPaymentsConfig.sandbox(client_id='...', client_secret=Secret('...')))
p = bog.create_payment(amount=Decimal('10'), callback_url='https://m/cb', redirect_urls={...})
payment = bog.handle_callback(raw_body, headers, store=store)
bog.create_installment(months=12, ...)   # plan comes from your BOG agreement
```
Refund/capture/reject are asynchronous (`PENDING`). No `cancel_payment`.
`pay_with_saved_card` validates its basket exactly like `create_payment`
(`ValidationError` for a bad `product_id`, `quantity` or negative amount).

## Credo Installments
```python
from geopayment.providers.credo import CredoInstallmentsConfig, CredoInstallmentsClient
credo = CredoInstallmentsClient(CredoInstallmentsConfig(shop_id=1))
inst = credo.create_installment(order_code='A1', personal_number='...', products_name='Phone', total_price='500')
credo.get_schedule(inst.id, 12); credo.send_otp(inst.id); credo.confirm_otp(inst.id, 123456)
credo.get_installment('A1').provider_status   # status meanings undocumented
```
Sandbox host by default; production URL comes from Credo.

## Credo browser post ("Credo განვადება")
Same merchant as the Widget API, but no server call: sign, and the customer's browser posts.
```python
credo = CredoWidgetClient(CredoWidgetConfig(merchant_id='...', password=Secret(...)))
o = credo.sign_order([CredoWidgetProduct.from_line(7, 'Phone', 1, '500.00')], order_code='A1')
# <form action="{{ o.url }}" method="post">
#   <input type="hidden" name="{{ o.field }}" value="{{ o.value }}">   (autoescaped)
```
Sign again whenever products or quantities change. No status endpoint or callback is documented.

## Flitt
```python
from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig
flitt = FlittPaymentsClient(FlittPaymentsConfig(merchant_id=..., secret_key=Secret(...)))
p = flitt.create_payment(amount=Decimal('10.00'), order_id='o1', order_desc='Order', callback_url='https://m/cb')
flitt.create_installment(amount='100', order_id='i1', order_desc='x')   # TBC only
payment = flitt.handle_callback(body, headers, store=store)
```
`FlittPaymentsConfig.test_mode()` uses Flitt's public shared test merchant.

## Callbacks without a client

The callback functions need no client, HTTP session or API credentials beyond
what verification itself requires, so a webhook handler can verify and read an
event on its own (the `verify_with_api=False` path of `handle_callback`):

```python
from geopayment.providers.bog.callbacks import parse_callback, payment_from_callback
event = parse_callback(raw_body, headers)          # verifies BOG's RSA signature
payment = payment_from_callback(event)             # from the payload only

from geopayment.providers.flitt.callbacks import parse_callback as flitt_parse
event = flitt_parse(body, secret_key='...', merchant_id=1549901)   # SHA-1 + merchant check

from geopayment.providers.tbc.callbacks import parse_callback as tbc_parse
event = tbc_parse(body)    # unsigned: gives you the PaymentId; fetch the state with get_payment
```

A callback payload alone is not proof of payment: unless you have a reason
not to, use the client's `handle_callback`, which re-fetches the order from the
provider by default. Both BOG and Flitt also offer `check_paid_amount(...)`
to compare the transferred amount with your order.

## Pure builders

`builders.py` in each provider validates input and builds the request without
sending anything, which is handy in tests:

```python
from decimal import Decimal
from geopayment.providers.bog.builders import build_order_body
body = build_order_body(amount=Decimal('10.00'), currency='GEL',
                        callback_url='https://m/cb', external_order_id='o1',
                        basket=None, redirect_urls=None, payment_methods=None,
                        pre_auth=False, ttl=None, language=None, theme=None,
                        buyer=None, config=None, save_card=None,
                        application_type=None, discount=None, delivery=None)
```

Amounts sent as JSON numbers go through `geopayment.core.to_api_amount`
(`Decimal` -> `float`, after validation with `to_decimal`); Flitt uses minor
units (`to_minor_units`).
