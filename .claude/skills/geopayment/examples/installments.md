# Installments (განვადება)

Which bank and route fits is covered in `../references/providers.md`, section
"Installment options".
All amounts are `Decimal`.

## TBC: Online Installments API (no callbacks, poll)

```python
import os
from decimal import Decimal
from geopayment.core import InstallmentStatus, Secret
from geopayment.providers.tbc import (
    TBCInstallmentsClient, TBCInstallmentsConfig, TBCInstallmentProduct,
)
from geopayment.providers.tbc.constants import PRODUCTION_BASE_URL, TEST_BASE_URL

tbc_inst = TBCInstallmentsClient(TBCInstallmentsConfig(
    api_key=Secret(os.environ["TBC_INST_API_KEY"]),
    api_secret=Secret(os.environ["TBC_INST_API_SECRET"]),
    merchant_key=os.environ["TBC_INST_MERCHANT_KEY"],
    campaign_id=os.environ.get("TBC_INST_CAMPAIGN_ID"),
    base_url=PRODUCTION_BASE_URL if os.environ.get("ENV") == "prod" else TEST_BASE_URL,
))

inst = tbc_inst.create_installment(
    products=[TBCInstallmentProduct(price=Decimal("1200.00"), quantity=1, name="Laptop")],
    invoice_id=str(order.id),
    # price_total=...  pass explicitly if prices are per unit and quantity > 1
)
db.save_installment(order, provider="tbc", provider_id=inst.id)   # sessionId (UUID)
redirect(inst.checkout_url)                                       # Location header from TBC


# Periodic job (cron/Celery beat). TBC has NO callbacks.
def poll_tbc_installments():
    result = tbc_inst.list_status_changes(take=100)
    with db.transaction():
        for change in result["changes"]:                 # Installment objects
            db.apply_installment_status(provider="tbc", provider_id=change.id,
                                        status=change.status, provider_status=change.provider_status)
    # Acknowledge only AFTER the changes are committed.
    if result["synchronization_request_id"]:
        tbc_inst.sync_status_changes(result["synchronization_request_id"])


# Merchant decision when the bank approved (statusId 5 -> InstallmentStatus.APPROVED):
def on_tbc_approved(installment_row):
    if stock_available(installment_row.order):
        tbc_inst.confirm_installment(installment_row.provider_id)   # -> disbursal
    else:
        tbc_inst.cancel_installment(installment_row.provider_id)
# Ship only at InstallmentStatus.CONFIRMED (statusId 8). Status 9 stays PENDING.
```

Alternative: TBC Checkout with `methods=[TBCPaymentMethod.INSTALLMENT]` (GEL;
needs merchant activation and campaign). It produces a normal Checkout
payment. The SDK does not document how it interacts with the Installments
API, so verify that in the sandbox.

## BOG: `bog_loan` installments and `bnpl`

```python
from geopayment.providers.bog import BOGPaymentsClient, BOGPaymentsConfig

bog = BOGPaymentsClient(BOGPaymentsConfig.from_env())

inst = bog.create_installment(
    amount=order.total,                       # GEL only
    callback_url="https://shop.example.ge/payments/bog/callback",
    months=12,                                # from YOUR agreement with BOG; no REST calculator
    loan_type="standard",                     # discount code from the agreement
    bnpl=False,                               # True -> payment method "bnpl"
    external_order_id=str(order.id),
    redirect_urls={"success": "https://shop.example.ge/r", "fail": "https://shop.example.ge/r"},
    idempotency_key=attempt.idempotency_key,
)
redirect(inst.checkout_url)

# Callback: same endpoint and verification as card payments.
payment = bog.handle_callback(raw_body, headers, store=store,
                              expected_amount=attempt.amount, expected_currency="GEL")
# handle_callback returns a Payment. For installment semantics:
installment = bog.get_installment(payment.id)
# completed -> CONFIRMED, rejected (+reject_reason "expiration") -> EXPIRED, else REJECTED
```

Plan selection UI: BOG exposes plans only through its JS SDK
(`BOG.Calculator.open`), not through this Python SDK.

## Flitt: TBC installments via Flitt checkout

```python
from geopayment.providers.flitt import FlittPaymentsClient

if FlittPaymentsClient.is_installment_available(order.total, "GEL"):   # >= 50 GEL
    inst = flitt.create_installment(
        amount=order.total, order_id=attempt.reference, order_desc=f"Order {order.id}",
        callback_url="https://shop.example.ge/payments/flitt/callback",
        response_url=f"https://shop.example.ge/orders/{order.id}/return",
        bank="tbc",                 # only "tbc" ("x" = demo bank in test mode)
    )
    redirect(inst.checkout_url)     # customer picks the period on the TBC page

payment = flitt.handle_callback(raw_body, headers, store=store,
                                expected_amount=attempt.amount, expected_currency="GEL")
installment = flitt.get_installment(attempt.reference)   # approved -> CONFIRMED
```

BOG and Credo installments are **not** available through Flitt.

## Credo: Installment Open API (OTP flow on your site)

```python
from geopayment.providers.credo import CredoInstallmentsClient, CredoInstallmentsConfig

credo = CredoInstallmentsClient(CredoInstallmentsConfig(
    shop_id=int(os.environ["CREDO_SHOP_ID"]),
    base_url=os.environ.get("CREDO_BASE_URL", "https://openapigatewaysandbox.credo.ge"),
    # production base_url is supplied by Credo during onboarding
))

inst = credo.create_installment(
    order_code=str(order.id),                 # your reference
    personal_number=form.personal_number,     # PII: never log
    products_name="Laptop",
    total_price=order.total,
)
credo_order_id = inst.id                      # Credo orderId (UUID) for the next steps
periods = inst.raw["data"].get("installmentConditions")   # allowed terms

schedule = credo.get_schedule(credo_order_id, 12)          # show standardPayments + consentText
otp = credo.send_otp(credo_order_id)
if otp.get("redirectUrl"):                                 # no mobile on file at Credo
    show_link(otp["redirectUrl"], otp.get("redirectText"))
# ...customer types the SMS code...
result = credo.confirm_otp(credo_order_id, form.otp_code)  # completes + disburses; call once

status = credo.get_installment(str(order.id))             # by YOUR order_code
status.status            # always InstallmentStatus.UNKNOWN (undocumented values)
status.provider_status   # raw applicationStatus: map only with values confirmed by Credo
```

## Credo: Widget (redirect or browser post)

Its provenance is a downstream integration, so verify it with Credo first.

```python
from geopayment.core import Secret
from geopayment.providers.credo import CredoWidgetClient, CredoWidgetConfig, CredoWidgetProduct

widget = CredoWidgetClient(CredoWidgetConfig(
    merchant_id=os.environ["CREDO_WIDGET_MERCHANT_ID"],
    password=Secret(os.environ["CREDO_WIDGET_PASSWORD"]),
))
products = [CredoWidgetProduct.from_line(line.sku, line.title, line.qty, line.total)
            for line in order.lines]          # line.total in GEL; converted to tetri

# a) server-to-server: get a redirect URL (https under credo.ge only)
credo_order = widget.create_order(products, order_code=str(order.id))
redirect(credo_order.url)

# b) browser post (>= 0.8.0): no server call
signed = widget.sign_order(products, order_code=str(order.id), installment_length=12)
# template (autoescaped):
# <form action="{{ signed.url }}" method="post">
#   <input type="hidden" name="{{ signed.field }}" value="{{ signed.value }}">
#   <button>Credo განვადება</button>
# </form>
```

The widget has no status endpoint and no callback. Keep the order in
"awaiting Credo" until it is reconciled out of band.

## Differences summary

| | TBC (direct) | BOG | Flitt | Credo Open API | Credo Widget |
|---|---|---|---|---|---|
| Term chosen by | customer @ TBC | merchant (`months`) | customer @ TBC | customer in your UI | Credo page / pre-fill |
| Status | poll + sync | signed callback + receipt | signed callback + status | poll (unmapped) | none |
| Merchant confirm step | yes (`confirm_installment`) | no | no | OTP confirm disburses | no |
| Min/limits in SDK | GEL | GEL, months >= 1 | GEL, >= 50 | OTP <= 9 digits | tetri ints |
