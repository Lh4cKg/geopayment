# Provider support matrix

"Implemented" = code + mocked-HTTP unit tests. **Nothing below is
sandbox-verified or production-proven yet**; run the checklist in each
provider page against the provider's sandbox before going live.

| Provider / API | Card payment | Refund | Cancel | Pre-auth | Saved card | Installments | Callbacks |
|---|---|---|---|---|---|---|---|
| TBC Checkout (`TBCPaymentsClient`) | yes | yes (cancel w/ amount) | yes | yes | yes | - | unsigned, `PaymentId` only |
| TBC Online Installments (`TBCInstallmentsClient`) | - | - | cancel application | - | - | yes | none (poll) |
| BOG Payment Manager (`BOGPaymentsClient`) | yes | yes | pre-auth reject only | yes | yes | yes (`bog_loan`/`bnpl`) | signed (RSA) |
| Credo Installments (`CredoInstallmentsClient`) | - | - | - | - | - | yes | none |
| Credo browser post (`CredoWidgetClient.sign_order`, from a downstream integration; manual not seen) | - | - | - | - | - | yes (browser post) | none documented |
| Credo Widget API (`CredoWidgetClient`, from a downstream integration; manual not seen) | - | - | - | - | - | yes (redirect) | none documented |
| Flitt (`FlittPaymentsClient`) | yes | yes (reversal) | - | yes | yes | TBC only | signed (SHA-1) |

The legacy provider classes were removed in 0.7.0. See
[migration.md](migration.md).

## Unsupported operations (and why)

* **Credo card payments** - no public Georgian Credo card-acquiring API
  exists. `openapi.credo.ge` is *Business Internet Banking* (accounts,
  statements, transfers) and is not a payment-acceptance API. Not
  implemented, deliberately.
* **Credo status mapping** - Credo does not define `state`/`externalState`/
  `applicationStatus`; statuses stay `UNKNOWN` with the raw value exposed.
* **BOG installment calculator over REST** - only the JS SDK exposes plans in
  the current Payment Manager.
* **BOG cancel for ordinary payments** - no such API; use refund.
* **TBC standalone refund / installment callbacks / callback signatures** -
  not offered by TBC.
* **BOG and Credo installments via Flitt** - Flitt documents TBC only.
* **Flitt**: direct (PCI) cards, embedded checkout, withdrawals,
  subscriptions, open banking, reports, fiscalisation - not implemented.

## Merchant activation / external dependencies

Every provider requires a merchant contract and credentials issued by the
provider. Additionally: TBC installments need `merchantKey` and a campaign
from TBC; Credo needs a shop id and the production base URL from Credo; Flitt
saved-card payments must be enabled by Flitt support for production; BOG
sandbox supports cards only; BOG's `save_card` rules change on 15 Dec 2026.
