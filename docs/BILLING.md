# Credits and billing — v2.0

## Working local workflow

`BILLING_MODE=sandbox` is the default. It simulates subscription entitlements and never requests payment details or charges money. A new or migrated account receives 30 starter credits once.

| Plan | Credits | Maximum active render jobs |
| --- | ---: | ---: |
| Free | 30 once | 2 |
| Creator | 300 per paid monthly period | 4 |
| Pro | 1,200 per paid monthly period | 8 |
| Agency | 5,000 per paid monthly period | 16 |

Prices are intentionally not invented. The server maps paid plans to your configured Stripe **test** monthly Price IDs. Stripe Checkout displays the actual configured test price. No real charge or live key is supported by this release.

In sandbox mode, selecting a paid plan grants its simulated allowance once per plan per UTC calendar month. Repeating the selection, returning to Free, or refreshing cannot repeat that grant. Trying different plans grants each once; this is deliberately a testing feature. Sandbox renewal is not an automatic scheduler: selecting the plan in a new month grants that month's simulation. Balance carries over. The dashboard's active job quota falls back to Free if the simulated period expires.

## What a render costs

The server calculates `scene count + 3D scene count`. A five-scene video with two procedural 3D scenes costs seven credits. Costs represent this product's render allowance, not currency, GPU seconds, or a third-party AI provider invoice.

The queue reserves the entire quote in the same transaction that creates a render job. Reserved credits are unavailable for other renders. A successful, currently leased worker captures the reservation exactly once; the account's balance decreases and lifetime used credits increase. Failure or cancellation releases the hold. The available balance is `balance - reserved`.

A manual retry after a terminal failure uses a new reservation key. Automatic lease recovery retains the original reservation. Job state and accounting commit together. A batch that exceeds credits or active-job limits rolls back in full. Unspent credits carry over; cancelling a subscription changes quota entitlements but does not erase the remaining banked balance. External API charges for optional AI/voice integrations are outside this ledger.

## Stripe test setup

1. Use a Stripe test environment. Create one fixed recurring monthly price with quantity one for each paid plan. Metered, yearly, multi-item, and variable-quantity subscriptions are not supported.
2. Set `BILLING_MODE=stripe_test`, `STRIPE_SECRET_KEY=sk_test_...`, and the three server-only variables `STRIPE_PRICE_CREATOR`, `STRIPE_PRICE_PRO`, and `STRIPE_PRICE_AGENCY`.
3. Set `PUBLIC_ORIGIN` to the exact HTTPS site origin, or the exact local HTTP origin for testing. Configure the billing portal in the same Stripe test environment.
4. Configure a **snapshot** webhook endpoint at `/api/billing/webhook`, using API version `2025-06-30.basil`, and store its secret as `STRIPE_WEBHOOK_SECRET=whsec_...`.
5. Subscribe to `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `customer.subscription.paused`, and `customer.subscription.resumed`.
6. Start Checkout from the signed-in account's billing screen. Returning from the hosted page does not grant credits. A verified paid invoice must arrive.

This code uses the official REST API through Python's standard HTTPS client. It pins the API version and supports Basil's item-level billing periods and invoice parent/pricing fields. It also reads equivalent older invoice fields for synthetic compatibility tests. The provider integration was tested with controlled fixtures, not an actual Stripe account or a live network payment.

## Verification and reconciliation

The webhook reads the exact raw request bytes and verifies HMAC-SHA256 with `Stripe-Signature`. It enforces a five-minute delivery timestamp window. It rejects live events, live API keys, Connect events, malformed payloads, and unsupported ownership. All customer and subscription relationships originate from authenticated server-created Checkout requests. A client cannot select arbitrary price IDs, an account to credit, or an amount of credits.

Supported webhook handlers retrieve current Stripe subscription state and paid invoices rather than granting from a browser response. Network calls happen outside the queue's write lock. The transaction rechecks duplicate event IDs, validates customer/metadata ownership, and applies a subscription event timestamp watermark. Cancellation is terminal for a subscription ID, so a delayed active snapshot cannot revive it. Durable ownership bindings remain for earlier subscriptions. A late paid invoice can therefore grant its unpaid credit allowance even after cancellation or replacement, without changing the current subscription or reviving its quotas. Invoice eligibility is independent of whether the status update is newer.

Grants are deduplicated by billing period and subscription ID, separately from invoice IDs and event IDs. Only initial and recurring invoices (`subscription_create`, `subscription_cycle`) grant the plan's allowance. Proration or other invoice reasons are recorded but do not grant a full extra month of credits. The next paid renewal supplies the newly selected plan's allowance. Refunds, disputes, tax workflows, dunning emails, and backfilling webhook deliveries are not implemented. Do not enable real commerce by removing the test-key guard.

The ledger stores grants, holds, captures, and releases as append-only application events with database constraints on nonnegative balances and holds. A duplicate webhook or network retry must not duplicate credits. Errors roll back both event processing and any pending ledger changes so the provider can retry.

The admin screen reports Stripe test invoice totals **by currency and minor units**, clearly marked as simulated payments. It does not combine currencies or claim them as real revenue. Sandbox plan changes record no invoice amount.

## Tests

Run `python -m unittest test_billing -v`. Tests cover concurrent overspend, partial-batch rollback, duplicate free grants, reservation state transitions, wrong owners/costs, sandbox cycles, effective expiry, signed webhook replay/expiry/live rejection, duplicate invoices/periods, subscription cancellation ordering, price allowlisting, invoice failure rollback, and server-owned Checkout fields. These tests use synthetic fixtures; end-to-end Stripe test account verification remains an operator deployment task.

## References

- [Stripe: Receive events and verify webhook signatures](https://docs.stripe.com/webhooks)
- [Stripe: Subscription webhooks](https://docs.stripe.com/billing/subscriptions/webhooks)
- [Stripe: Create a Checkout Session](https://docs.stripe.com/api/checkout/sessions/create)
- [Stripe: Subscription item billing periods in Basil](https://docs.stripe.com/changelog/basil/2025-03-31/deprecate-subscription-current-period-start-and-end)

References consulted 14 December 2026. These sources specify provider behavior; local feature and test statements above describe this release's code.


## Workspace ownership in v2.0

`billing_workspaces` maps each personal/team workspace to one immutable billing owner. Team creation adds a mapping and membership, never a new free-credit grant. Jobs retain the workspace ID for content isolation, but credit reservations and aggregate active-job quotas use the owner. Two teams and a personal workspace under one owner share the plan limit. Members rendering in a team spend that owner's credits; their own personal balance is separate.

Only the workspace Owner can change the plan, open Checkout/portal or read the billing ledger. Other members see the shared plan and available/reserved/used totals without customer identifiers, invoices or ledger records. Server administrators have their explicitly allowlisted operations view.
