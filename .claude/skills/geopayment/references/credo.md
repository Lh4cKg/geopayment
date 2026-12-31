# Credo Bank

Source: `geopayment/providers/credo/`. Credo offers **installments only**.
There is no card-payment client, deliberately: no public Credo acquiring API
exists, and `openapi.credo.ge` is business internet banking, not payment
acceptance.

```python
from geopayment.providers.credo import (
    CredoInstallmentsClient, CredoInstallmentsConfig,
    CredoWidgetClient, CredoWidgetConfig, CredoWidgetProduct,
    CredoWidgetOrder, CredoSignedOrder,          # CredoSignedOrder: >= 0.8.0
)
```

## 1. Installment Open API (`CredoInstallmentsClient`)

Docs: https://4developers.credo.ge/apidoc/docs-site/6000023. The base path is
`/open-api-installment/api/v1/installments`.

```text
CredoInstallmentsConfig(
    shop_id: int,                                   # from Credo
    base_url="https://openapigatewaysandbox.credo.ge",  # SANDBOX default; production URL comes from Credo
    sub_merchant_id: int | None = None,
    merchant_branch_id: str | None = None,
    lang="en", timeout=(3.05, 15), verbose=False,
)
```

There are no credentials (documented with `security: []`), no callbacks and no
signatures. Treat the endpoint URL as merchant configuration.

Flow: **create -> (schedule preview) -> send OTP -> confirm OTP -> poll**.

| Method | HTTP | Returns |
|---|---|---|
| `create_installment(*, order_code, personal_number, products_name, total_price, merchant_qr_code=None, lang=None) -> Installment` | POST `/order` | `id` = Credo `orderId` (UUID, needed for OTP), `status=CREATED`. `raw["data"]["installmentConditions"]` lists the allowed periods. A 200 without `orderId` raises `APIError(code=errorCode)` |
| `get_schedule(order_id, installment_period, *, lang=None) -> dict` | GET `/schedule` | the `data` dict (`standardPayments`, `consentText`, ...) + `"raw"` |
| `send_otp(order_id, *, lang=None) -> dict` | POST `/otp-send` | if the customer has no mobile on file: `redirectUrl`/`redirectText` (registration at ganvadeba.credo.ge) to show to the customer |
| `confirm_otp(order_id, otp_code, *, lang=None) -> dict` | POST `/otp-confirm` | per the docs, success **completes, approves and disburses**. Call once, only with a code the customer typed. The code is numeric, up to 9 digits |
| `get_installment(order_code, *, lang=None) -> Installment` | GET `/order-status` | by **your** `order_code`. `status` is always `UNKNOWN`; read `provider_status` (`applicationStatus`) and `raw` |

`personal_number` is personal data. The SDK sends it but never logs it or
puts it in exceptions; your app must do the same.

Status meanings (`state`, `externalState`, `applicationStatus`) are
**undocumented by Credo**, so the SDK never maps them. If you need business
logic on them, get the value list from Credo in writing and map it in your
adapter, with a test per value. Do not guess.

## 2. Widget API (`CredoWidgetClient`)

**Provenance:** this API is not in Credo's public portal. It was taken from a
downstream production integration written against Credo's "Online
Installment Widget API" manual, which the SDK authors have not seen. Verify it
with Credo and their sandbox before relying on it.

```text
CredoWidgetConfig(
    merchant_id: str, password: Secret,
    url="https://ganvadeba.credo.ge/widget_api/order.php",
    browser_url="https://ganvadeba.credo.ge/widget/index.php",   # >= 0.8.0
    timeout=(3.05, 15), verbose=False,
)
CredoWidgetProduct(id: str, title: str, amount: int, price: int, type: int = 0)
#   amount = quantity, price = UNIT price in TETRI (int)
CredoWidgetProduct.from_line(product_id, title, quantity, line_total)
#   line_total in GEL (Decimal/str). If it does not split into whole-tetri
#   unit prices, the line becomes one item "title xN" so the sum stays exact.
```

`check = MD5(concat(id + title + amount + price + type for each product) + password)`.
MD5 is Credo's scheme, not a choice the SDK made.

| Method | What it does |
|---|---|
| `create_order(products, *, order_code=None) -> CredoWidgetOrder(url, order_code, status, message)` | server POST. The redirect URL comes from `data.URL` and is accepted **only** if it is https under `credo.ge` (`is_safe_redirect_url`); anything else, or a non-200, raises `APIError`. Never retried |
| `sign_order(products, *, order_code=None, installment_length=1, client_full_name="", mobile="", email="", fact_address="") -> CredoSignedOrder(url, field, value, order_code)` | **offline**, 0.8.0+. Render `<form action=url method=post><input type=hidden name=field value=value>` (`field` = `"credoinstallment"`). `value` is JSON with personal data, so HTML-escape it (template autoescape) and never log it. Sign again whenever the cart changes |
| `check(products) -> str` | the MD5 check alone |

`order_code` defaults to the current unix time. **Always pass your own unique
order number**, because the unix time collides under concurrency.

No status endpoint, callback or refund API is documented for the widget.
Your order stays "awaiting Credo" until it is reconciled out of band (the
merchant portal or Credo's reports). Do not mark it paid on the customer's
return.
