# TBC Bank

Source: `geopayment/providers/tbc/`. There are two independent APIs with
separate credentials.

* Checkout: https://developers.tbcbank.ge/docs/checkout-api-overview
* Online Installments: https://developers.tbcbank.ge/reference/online-installments-api-reference

```python
from geopayment.providers.tbc import (
    TBCPaymentsClient, TBCPaymentsConfig, TBCPaymentMethod,
    TBCInstallmentsClient, TBCInstallmentsConfig, TBCInstallmentProduct,
)
from geopayment.providers.tbc.constants import TEST_BASE_URL, PRODUCTION_BASE_URL
# TEST_BASE_URL = "https://test-api.tbcbank.ge", PRODUCTION_BASE_URL = "https://api.tbcbank.ge"
```

## TBC Checkout (`/v1/tpay`)

### Config

```text
TBCPaymentsConfig(
    api_key: Secret,          # developer-app key, sent as the `apikey` header
    client_id: str,           # merchant client_id
    client_secret: Secret,
    base_url: str = "https://api.tbcbank.ge",   # PRODUCTION by default
    timeout=(3.05, 15), verbose=False,
)
TBCPaymentsConfig.from_env(prefix="TBC_")   # TBC_API_KEY, TBC_CLIENT_ID, TBC_CLIENT_SECRET
```

There is no `sandbox()` helper. `from_env` does not accept `base_url`, so
for a test host build the config directly with `base_url=TEST_BASE_URL`. The
source does not state whether Checkout sandbox credentials work against
`TEST_BASE_URL`, so confirm that with TBC.

### Operations

| Method | Endpoint | Notes |
|---|---|---|
| `create_payment(*, amount, currency, return_url, callback_url=None, description=None, methods=None, pre_auth=False, save_card=False, save_card_to_date=None, language=None, merchant_payment_id=None, expiration_minutes=None, skip_info_message=None, extra=None, extra2=None) -> Payment` | POST `/v1/tpay/payments` | `currency` is **required** (GEL/USD/EUR). `return_url` must be https. `checkout_url` comes from the `approval_url` link. Never retried |
| `create_card_registration(*, currency, return_url, save_card_to_date=None, ...)` | same | zero amount + `saveCard`. Needs bank enablement. `recId` is in `raw` |
| `get_payment(payment_id) -> Payment` | GET `/v1/tpay/payments/{payId}` | authoritative state |
| `cancel_payment(payment_id, *, amount=None) -> Payment` | POST `.../{id}/cancel` then GET | full or partial return |
| `refund_payment(payment_id, *, amount=None) -> Refund` | = `cancel_payment` | no separate refund API. Per TBC docs, a partial amount can be cancelled only once on the transaction day; later returns go through the bank. `Refund.id` is None |
| `capture_payment(payment_id, *, amount=None) -> Payment` | POST `.../{id}/completion` | completes a pre-auth (within 30 days). A smaller amount returns the difference |
| `pay_with_saved_card(*, rec_id, amount, currency, pre_auth=False, merchant_initiated=False, merchant_payment_id=None, extra=None, extra2=None)` | POST `/v1/tpay/payments/execution` | `merchant_initiated=True` sends `initiator: merchant` |
| `delete_saved_card(rec_id)` | POST `/v1/tpay/payments/{recId}/delete` | |
| `parse_callback(body, headers=None) -> CallbackEvent` | - | unsigned |
| `handle_callback(body, headers=None, *, store=None) -> Payment` | parse + GET | **no `expected_amount`** |

Validation done by `builders.build_payment_body`: `description` <= 30
characters; `extra` must be ASCII, <= 25; `extra2` ASCII, <= 52; `language`
KA/EN (any case); `save_card_to_date` MMYY; `methods` unique and from
`TBCPaymentMethod.ALL`; method 8 only with GEL; `save_card` is not allowed with
WebQR (4), Apple Pay (9) or Installment (8).

`TBCPaymentMethod`: `WEB_QR=4` (also BNPL; needs activation), `CARD=5`
(default), `INTERNET_BANK=7`, `INSTALLMENT=8` (GEL, needs campaign/merchant
key), `APPLE_PAY=9`, `GOOGLE_PAY=14`.

### Status map (`status.PAYMENT_STATUS_MAP`, case-insensitive)

created->CREATED, processing->PENDING, succeeded->SUCCEEDED, failed->FAILED,
expired->EXPIRED, waitingconfirm->AUTHORIZED,
cancelpaymentprocessing->PENDING, paymentcompletionprocessing->PENDING,
returned->REFUNDED, partialreturned->PARTIALLY_REFUNDED, anything else->UNKNOWN.

### Errors specific to TBC

* TBC can report failure **inside a 2xx body** (`httpStatusCode` >= 400). The
  transport raises `APIError(status_code=<that code>)` whose `body` contains
  only `developerMessage`.
* Wrong `client_id`/`client_secret` gives HTTP 400 on the token call, which
  is raised as `AuthenticationError(status_code=400)`.

### Callbacks

The body is `{"PaymentId": "..."}`. There is **no signature**. The SDK
validates the id and `handle_callback` re-fetches with `get_payment`.
The store key is `tbc:{PaymentId}:{status}`, and it is recorded **only
when the fetched status is final**. A non-final callback can repeat and is
processed again. Restrict the endpoint to TBC's published callback IPs at
the network layer (the SDK cannot). Answer 200, including on
`DuplicateCallbackError`.

### Timeout on `create_payment`: important gap

Creation is not idempotent, and the SDK has **no lookup by
`merchant_payment_id`**: `get_payment` needs TBC's `payId`, which you never
received. After a `TimeoutError_`/`TransportError` on create, **do not**
create another payment automatically. Mark the attempt `unknown`, let it
expire (`expiration_minutes`), and reconcile manually or let the customer
start a new attempt deliberately. Always send `merchant_payment_id`, so that
TBC-side reconciliation is possible.

## TBC Online Installments (`/v1/online-installments`)

### Config

```text
TBCInstallmentsConfig(
    api_key: Secret,          # developer-app key (OAuth client id)
    api_secret: Secret,
    merchant_key: str,        # from TBC
    campaign_id: str | None = None,
    base_url: str = TEST_BASE_URL,   # SANDBOX by default; pass PRODUCTION_BASE_URL explicitly
    timeout=(3.05, 15), verbose=False,
)
```

There is no `from_env`, so read the env vars yourself (`geopayment.core.secrets.read_env`).

### Operations

| Method | Notes |
|---|---|
| `create_installment(*, products, invoice_id=None, campaign_id=None, price_total=None) -> Installment` | `products`: `TBCInstallmentProduct(price, quantity=1, name=None)` or dicts. `priceTotal` defaults to the **sum of `price`** (not price x qty). Pass `price_total` if your prices are per unit with qty > 1 (sandbox-unverified). `id` = `sessionId`, `checkout_url` = `Location` header. GEL only |
| `get_installment(session_id)` | GET with a JSON body (as documented). `session_id` must be a UUID |
| `confirm_installment(session_id) -> None` | merchant confirms goods. Call **only at status 5** (APPROVED) |
| `cancel_installment(session_id) -> None` | |
| `list_status_changes(*, take=None) -> dict` | `{"synchronization_request_id", "total_count", "changes": [Installment], "raw"}` |
| `sync_status_changes(synchronization_request_id=None) -> None` | acknowledge after you have **stored** the changes |

A 401 may also mean "no active installment for this session" (documented).
`TokenCache` retries only once.

### Status map (`statusId` -> `InstallmentStatus`)

0,1,2 -> PENDING; 3 EXPIRED; 4 CANCELLED (client/team); **5 APPROVED
(waiting for merchant)**; 6 REJECTED; 7 CANCELLED (merchant); **8 CONFIRMED
(disbursed)**; 9 PENDING (pending disbursement, deliberately not success);
10, 11, 12 PENDING; 13 REJECTED. Fulfil/ship only at **8**, or follow your
contract's guidance on 9.

No callbacks exist: run a periodic poller (see `examples/installments.md`).
