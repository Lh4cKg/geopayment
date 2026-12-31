# Provider overview and selection

Detailed pages: `tbc.md`, `bog.md`, `credo.md`, `flitt.md`. This page covers
only the comparison.

## Capability matrix (from source)

| Capability | TBC Checkout | TBC Installments | BOG | Credo Open API | Credo Widget | Flitt |
|---|---|---|---|---|---|---|
| Hosted card payment | `create_payment` | - | `create_payment` | - | - | `create_payment` |
| Status | `get_payment(pay_id)` | `get_installment(session_id)` | `get_payment(order_id)` / `get_receipt` | `get_installment(order_code)` | **none** | `get_payment(order_id)` |
| Refund | `refund_payment` = cancel (+amount) | - | `refund_payment` (async) | - | - | `refund_payment` (amount **required**) |
| Cancel | `cancel_payment` | `cancel_installment` | `reject_preauthorization` only | - | - | - |
| Pre-auth | `pre_auth=True` + `capture_payment` | - | `pre_auth=True` + `capture_payment` / `reject_preauthorization` | - | - | `pre_auth=True` + `capture_payment` (amount required) |
| Saved card | `save_card`, `create_card_registration`, `pay_with_saved_card`, `delete_saved_card` | - | `save_card`, `save_card_for_recurring`/`_subscription`, `pay_with_saved_card`, `charge_subscription`, `delete_saved_card` | - | - | `save_card` (rectoken in callback), `pay_with_saved_card` |
| Installments | `methods=[TBCPaymentMethod.INSTALLMENT]` (needs activation, GEL) | `create_installment` | `create_installment(months, loan_type)` | `create_installment` + OTP | `create_order` / `sign_order` | `create_installment(bank="tbc")` |
| BNPL | `TBCPaymentMethod.WEB_QR` (4) is commented "also BNPL; needs activation". Not otherwise modelled | - | `create_installment(bnpl=True)` or `payment_methods=["bnpl"]` | - | - | - |
| Callback | unsigned `{"PaymentId"}` | none | RSA SHA256 over raw body | none | none documented | SHA-1 inside payload |
| `handle_callback(expected_amount=)` | **no** | - | yes (checks `transfer_amount`) | - | - | yes |
| Idempotency | none (`merchant_payment_id` is reference only) | none | `Idempotency-Key` on every state change | none | none | unique `order_id`; `reverse_id` for refunds |
| Currencies | GEL, USD, EUR | GEL | GEL, USD, EUR, GBP (installments GEL) | GEL (implied) | tetri prices | any 3-letter code, 2-decimal currencies only |
| Sandbox helper | none (`TEST_BASE_URL` constant exists) | default `base_url` is the test host | `BOGPaymentsConfig.sandbox(...)` | default `base_url` is the sandbox | none | `FlittPaymentsConfig.test_mode()` |
| `from_env` | `TBCPaymentsConfig.from_env("TBC_")` | no | `BOGPaymentsConfig.from_env("BOG_")` | no | no | no |

## Installment options (განვადება)

| Route | Bank | Who picks the term | Merchant confirmation | Status source |
|---|---|---|---|---|
| `TBCInstallmentsClient` | TBC | customer on TBC page | `confirm_installment` at status 5 | poll |
| TBC Checkout `methods=[8]` | TBC | TBC page | - | Checkout payment status (sandbox-unverified) |
| `BOGPaymentsClient.create_installment` | BOG (`bog_loan`) / BNPL (`bnpl`) | **merchant passes** `months` + `loan_type` from the agreement | - | signed callback + receipt |
| `FlittPaymentsClient.create_installment` | TBC via Flitt (>= 50 GEL) | customer on TBC page | - | Flitt callback/status |
| `CredoInstallmentsClient` | Credo | merchant UI (`get_schedule`) + customer OTP | OTP confirm disburses | poll, status undocumented |
| `CredoWidgetClient` | Credo | Credo page (`installment_length` pre-fill for browser post) | - | **none** |

BOG and Credo installments are **not** available through Flitt. There is no
BOG REST installment calculator; the plans are only in BOG's JS SDK.

## Choosing

* Card payments with signed webhooks: BOG or Flitt. TBC Checkout works, but
  its callbacks are unsigned, so you depend entirely on the re-fetch.
* Safe retries after timeouts: BOG (idempotency key). Flitt: reconcile by
  your `order_id`. TBC: no reconciliation without `payId` (see `tbc.md`).
* Several banks' installments: integrate each bank's own client, because
  Flitt covers only TBC.

## Merchant activation (all external, none can be done in code)

* Every provider: a merchant contract and credentials issued by the provider.
* TBC: Checkout must be enabled for the merchant. Methods 4/7/9/14 and
  installments (8) need activation. Installments need a `merchantKey`
  and a campaign. Card registration (zero amount) needs bank enablement.
* BOG: the sandbox supports **cards only**. Installment `months`/`loan_type`
  come from your agreement. `save_card` rules change on 15 Dec 2026
  (`save_card_for_recurring` is "mandatory from 15 Dec 2026" per its docstring).
* Credo: `shop_id` and the **production base URL** come from Credo
  onboarding (only the sandbox host is in the code). Widget `merchant_id` and
  `password` come from Credo.
* Flitt: saved-card (recurring) payments must be enabled by Flitt support for
  production. The test merchant `1549901`/`"test"` is public.

## Explicitly unsupported (do not implement by guessing)

* TBC ecomm / mutual-TLS API (the legacy `TBCProvider`). TBC standalone refund
  endpoint, installment callbacks and callback signatures do not exist.
* BOG: cancel for captured payments (use refund), the REST installment
  calculator, and the iPay API.
* Credo: card payments (no public acquiring API; `openapi.credo.ge` is
  business banking), status meanings, and widget status/callback/refund.
* Flitt: direct PCI card API, embedded checkout, withdrawals, subscriptions,
  open banking, reports, fiscalisation, and BOG/Credo installments.
* `UnsupportedOperationError` exists in `core.exceptions` but no client raises
  it. Unsupported operations are simply absent.
