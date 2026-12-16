# Provider usage

All clients are constructed from a config object, return common models
(`Payment`, `Refund`, `Installment`, with the provider payload in `raw`) and
raise `geopayment.core.exceptions.*`.

```python
from decimal import Decimal
from geopayment.core import Secret, InMemoryCallbackStore
```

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

## Credo Installments
```python
from geopayment.providers.credo import CredoInstallmentsConfig, CredoInstallmentsClient
credo = CredoInstallmentsClient(CredoInstallmentsConfig(shop_id=1))
inst = credo.create_installment(order_code='A1', personal_number='...', products_name='Phone', total_price='500')
credo.get_schedule(inst.id, 12); credo.send_otp(inst.id); credo.confirm_otp(inst.id, 123456)
credo.get_installment('A1').provider_status   # status meanings undocumented
```
Sandbox host by default; production URL comes from Credo.

## Flitt
```python
from geopayment.providers.flitt import FlittPaymentsClient, FlittPaymentsConfig
flitt = FlittPaymentsClient(FlittPaymentsConfig(merchant_id=..., secret_key=Secret(...)))
p = flitt.create_payment(amount=Decimal('10.00'), order_id='o1', order_desc='Order', callback_url='https://m/cb')
flitt.create_installment(amount='100', order_id='i1', order_desc='x')   # TBC only
payment = flitt.handle_callback(body, headers, store=store)
```
`FlittPaymentsConfig.test_mode()` uses Flitt's public shared test merchant.
