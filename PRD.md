# Product Requirements Document (PRD): Dorm Marketplace
## Multi-Vendor Marketplace for Student Businesses in University Dormitories

| Item | Value |
|---|---|
| Document version | **0.4** (supersedes 0.3) |
| Revision date | 3 Nov 2026 |
| Status | Ready to build the **Demo Mode MVP**. Only go-live items remain open (OD-14, OD-15, Appendix A). |
| Scope | Student-project MVP with **in-app escrow**, fully demonstrable with a **mock payment gateway**; a real gateway is a later, optional phase |

> **Conventions.** **OD-xx** = decision register entry (Section 13). **PV-xx** = unverified real-gateway item (Appendix A). **P0** = required for the demo, **P1** = build if time remains, **P2** = deferred. Values in parentheses are **defaults stored in admin-editable settings**, not hard-coded. This document is not legal or tax advice.

---

## 0. What Changed in v0.4

v0.3 was thorough but too large for a student team: 33 features were marked P0, so priority carried no information. v0.4 keeps every v0.3 decision that still makes sense and changes the following.

| # | Change | Why |
|---|---|---|
| 1 | **Priorities re-baselined:** 17 P0 capability bundles, 9 P1, the rest P2 (Section 4). Each row lists the v0.3 IDs it replaces. | Make the plan finishable in one semester |
| 2 | **Scope assumptions added** (team size, duration, tech constraints) (Section 1.3) | The old PRD had no feasibility frame |
| 3 | **Ledger redesigned** as a true double-entry model with a stated sign convention; every event is checked to sum to zero (5.4) | v0.3's account list and "net of fee" wording did not balance |
| 4 | **Leftover split-payment text removed** (old 1.4.1, 3.3, 16.4); gateway docs moved to Appendix A | Contradicted the escrow decision |
| 5 | **Single sign-in flow** (phone → OTP → logged in, creating the account if new) (5.7) | v0.3 promised "no account enumeration" while having separate sign-up and login |
| 6 | **Simplifications:** fixed fee bearer (platform), payout states reduced to `requested → paid / rejected / failed`, buyer cannot cancel after `accepted` (must ask the seller), no `redirected` payment state, no `reverse` adapter method | Fewer states and flows with no loss to the demo story |
| 7 | **Deferred to P1/P2:** disputes, notifications, settings UI, late/surplus payment handling, daily reconciliation report, data-health page, CSV, transaction-history pages | Not needed for the core story |
| 8 | **Added:** non-functional requirements (Persian/RTL, Jalali dates, database choice), risks, milestone plan, glossary, demo-readiness definition | Missing from v0.3 |
| 9 | Test list now has a **priority column**; AC and test IDs are kept for traceability | Know which tests gate the demo |

**Reversible choices (tell me if you disagree):** fixed fee bearer, no buyer cancel after `accepted`, disputes as P1, no `approved` payout state. Each can be restored without redesign.

---

## 1. Overview, Goals and Scope

### 1.1 Overview
A multi-vendor marketplace for student-run businesses in university dormitories. Sellers run a store; buyers place orders and **pay online**; handover is **in person** at a dorm location that complies with dorm rules. The platform earns a commission on every completed sale. Money flows through **in-app escrow**: the platform holds the buyer's payment, credits the seller's wallet when the order completes, and pays the seller after a payout request.

### 1.2 Goals
| # | Goal | Indicator |
|---|---|---|
| G1 | Complete flow: browse → cart → pay (mock) → fulfil → wallet → payout | The demo script (12.7) runs end-to-end with no manual DB intervention |
| G2 | Every rial is traceable | For each order: payment → ledger → wallet → payout/refund; ledger always balances |
| G3 | No overselling | Concurrency test T-02 passes 100 of 100 runs |
| G4 | Payment correctness | Duplicate, forged and lost callbacks are handled (T-05, T-06, T-07) |
| G5 | Non-technical sellers can sell | First product listed within minutes |

### 1.3 Assumptions and constraints
| Item | Assumption (change if wrong) |
|---|---|
| Team and time | 2–4 students, about 12 weeks, part-time |
| Scale | One campus, ≈500 users, ≤ 50 orders/day (OD-18) |
| Deployment | One server, one relational database |
| Database | A database with real row locking and transactions (**PostgreSQL** or MySQL/InnoDB). SQLite is not suitable for the concurrency and payout-locking requirements. |
| Payment | Mock gateway only for grading. No real money, bank or SMS account is needed. |
| UI language | **Persian (RTL)**, with English code and docs (OD-21) |

### 1.4 Scope summary
- **In (P0):** Section 4.
- **Optional (P1):** Section 4.
- **Out (P2 / Phase 2+):** Section 4.3.
- **Never in this project:** buyer wallet or stored value, couriers, ratings, chat, native mobile app.

---

## 2. Roles and Access

| Role | Needs |
|---|---|
| **Buyer** | Browse, search, single-store cart, pay, track order, see delivery info after acceptance, confirm receipt, cancel per rules, see refund status |
| **Seller** | Apply (admin approves), manage store/products/stock, accept or reject paid orders within SLA, mark ready for handover, view own wallet, request payouts |
| **Admin** | Approve sellers, manage categories/stores/products, follow up failed refunds and unknown payments, process payouts, view reports and Audit Log (one admin role; OD-19) |

| Capability | Guest | Buyer | Seller | Admin |
|---|:--:|:--:|:--:|:--:|
| Browse and search | ✔ | ✔ | ✔ | ✔ |
| Cart and orders | ✘ | ✔ | ✔ (not from own store) | ✘ |
| Manage own store/products/orders | ✘ | ✘ | ✔ | ✘ |
| Own wallet and reports | ✘ | ✘ | ✔ | ✘ |
| All financial data, payouts, settings | ✘ | ✘ | ✘ | ✔ |
| Categories, users, stores | ✘ | ✘ | ✘ | ✔ |

---

## 3. Business Model and Money Rules

### 3.1 Revenue and fund flow (decided, OD-04)
The platform earns a percentage **commission `C` from the seller** on orders that reach `completed`, plus an optional **buyer service fee `B`** (default 0%). Both are shown as "pending" until completion.

```
Buyer pays A on the gateway page
   -> platform account holds the funds (escrow)
paid:       seller wallet PENDING += S ; platform fees pending += C + B
completed:  PENDING -> AVAILABLE ; fees pending -> fees earned
payout request:  AVAILABLE -> PAYOUT HOLD
admin pays by bank transfer and records the reference:  PAYOUT HOLD -> paid out
```
- Funds stay with the platform until completion; the seller cannot withdraw earlier.
- Payout is a **manual bank transfer recorded by the admin** (simulated in Demo Mode). No gateway split/payout API is needed.
- The platform owner's withdrawal of earned fees is outside the system.

### 3.2 Formulas
All amounts are **integer rials** (UI shows tomans = rials ÷ 10). Rates are **basis points** (1% = 100 bps). Rates are **snapshotted on the order** at creation.

| Symbol | Definition |
|---|---|
| `P` | Items subtotal (unit price × quantity; no shipping or discounts) |
| `b` | Buyer fee rate in bps (default **0**) |
| `B` | `round_half_up(P × b / 10000)` |
| `A` | **Amount the buyer pays** = `P + B` |
| `r` | Commission rate in bps (default **500** = 5%) |
| `C` | `max(round_half_up(P × r / 10000), C_min)`, `C_min` default 0; must satisfy `C ≤ P` |
| `G` | Gateway fee **reported by the gateway** (mock formula in demo); never estimated |
| `S` | Seller net = `P − C` (computed by subtraction, so rounding remainders go to the platform) |
| `N` | Platform net revenue = `C + B − G` |

Integer rounding: `round_half_up(x × y / 10000) = (x × y + 5000) // 10000`.
**Gateway fee is borne by the platform** (fixed in v0.4; a seller-bears option is Phase 2).
**Invariant per order:** `A = S + C + B`. A transaction that violates it is rejected.

**Buyer-facing breakdown (cart and checkout):** items subtotal `P`; service fee `B` (only if > 0); **total `A`**.
**Seller-facing breakdown (order detail, wallet):** `P`, commission `C` with rate, **net `S`**.

**Worked example (defaults, mock fee):** `P = 1,200,000`, `r = 500`, `b = 0` ⇒ `C = 60,000`, `B = 0`, `A = 1,200,000`, `S = 1,140,000`. Mock fee `G = 12,000` ⇒ `N = 48,000`.
With `b = 100` (1%): `B = 12,000`, `A = 1,212,000`, `S = 1,140,000`. The mock fee on `A` is `G = 12,120`, so `N = 60,000 + 12,000 − 12,120 = 59,880`. (Illustrative fee; the real `G` comes from the gateway.)

**Profitability:** keep `C + B ≥ G` for every allowed order. A **minimum order amount** (default 100,000 rials) enforces this and must be re-checked against the real tariff (PV-06). It must also be ≥ the gateway's minimum refundable amount (PV-05).

### 3.3 When is commission earned?
Only at `completed`. Cancellation, rejection or full refund reverses the pending amounts. `G` is normally not recoverable and stays as a platform expense.

---

## 4. Features and Priorities

### 4.1 P0: required for the demo
| ID | Capability | v0.3 IDs |
|---|---|---|
| F-01 | **Phone + password sign-up/sign-in/change-password**; optional mock-only phone verification; admin-issued one-time reset; logout | F-01, F-02 |
| F-02 | Role-based access, ownership checks, **Audit Log** of financial/admin/role events | F-04, F-30 |
| F-03 | **Seller application** with admin approval | F-03 |
| F-04 | Categories (admin), homepage, category page, search by name, product detail | F-05–F-07, F-11 |
| F-05 | Store (one per seller) and product management (up to 3 images, stock) | F-08, F-09 |
| F-06 | **Inventory with atomic reservation** and concurrency control | F-10 |
| F-07 | Single-store server-side cart | F-13 |
| F-08 | **Checkout:** price breakdown, order creation, stock reservation | F-14 |
| F-09 | **Gateway Adapter + Mock Gateway:** pay, server-side verify, idempotency | F-15, F-32 |
| F-10 | **Background jobs:** reservation expiry; lost-callback recovery via `inquire` | F-16 (part) |
| F-11 | **Fulfilment:** seller accept/reject within SLA, ready for handover, delivery info, buyer "Received", auto-complete | F-17, F-19, F-20 |
| F-12 | Order tracking, status history and timeline | F-18 |
| F-13 | **Cancellation and full refund** per rule table (via adapter) | F-21, F-22 |
| F-14 | **Double-entry ledger** (append-only) | F-24 |
| F-15 | **Seller wallet, payout requests, admin payout processing**, identity/IBAN at first payout | F-25, F-03 (part) |
| F-16 | **Minimal reports:** seller orders and wallet; admin financial dashboard | F-26, F-27 (part) |
| F-17 | **Demo tooling:** Demo Controls, Dev Inbox, seed data, reset | F-32 |

### 4.2 P1: build if time remains (suggested order)
| ID | Capability | v0.3 IDs |
|---|---|---|
| F-20 | In-app notifications (new paid order, status changes, SLA warning at 75%) | F-29 |
| F-21 | **Disputes** while `ready_for_handover`, admin decision | F-23 |
| F-22 | Admin **System Settings UI** with change history | part of 9 |
| F-23 | Sorting and "in stock only" filter | F-12 |
| F-24 | Late-payment re-reserve and surplus (duplicate) payment handling | 5.1 r7, 5.3.3 |
| F-25 | Transaction history pages (buyer, seller, admin) | F-33 |
| F-26 | Daily gateway reconciliation report, Invariant Checker, data-health page | F-16 (rest), 5.2 |
| F-27 | CSV export for seller reports | F-26 |
| F-28 | Admin deactivation of stores/products | F-28 |

Until F-22 exists, settings live in a seeded table edited by the team; the snapshot-on-order rule (BR-26) still applies from day one.

### 4.3 P2: deferred
Public user reports, partial refunds, multi-store carts, multiple stores per seller, multiple delivery methods, post-completion dispute window, gateway-fee-bearer toggle, granular admin roles and two-step financial approval, automated payouts via gateway APIs, SMS/email notifications, automatic IBAN–national-ID verification, analytics, featured products, variants, recommendations, chat, discounts, ratings, couriers, standalone app, buyer wallet.

---

## 5. System Behavior

### 5.1 Inventory
Each product has `stock_on_hand` and `stock_reserved`; `available = on_hand − reserved`. Each order line has a **StockReservation** (`active | committed | released | expired`, `expires_at`).

1. Reservation happens at **checkout**, not on add-to-cart.
2. It is one **atomic** statement: `UPDATE product SET stock_reserved = stock_reserved + :q WHERE id = :id AND stock_on_hand − stock_reserved >= :q`; zero rows updated means failure. Read-then-write checks in application code are forbidden. All lines are reserved in one transaction (all-or-nothing) in fixed product-ID order to avoid deadlocks.
3. TTL: default **15 min** (demo: 3 min), at least the gateway session timeout plus margin (PV-03).
4. **Commit** on `payment_status = paid`: `on_hand` and `reserved` both decrease by `q`.
5. **Release** (exactly once, idempotent) on definitive payment failure, TTL expiry, or buyer cancelling before payment.
6. Rejection or cancellation of a paid order **before `ready_for_handover`** returns stock to `on_hand` automatically. After that, only manual adjustment.
7. A seller cannot set `on_hand` below `reserved`.
8. `available = 0` shows "out of stock" and blocks ordering; buyers see "in stock / limited (< 5) / out of stock", not exact numbers.
9. Every change writes a `StockMovement` (reason, reference).
10. **Late payment (P1, F-24):** if a successful payment arrives after release, try to re-reserve; on failure cancel with `late_payment_no_stock` and refund fully. In P0 builds the demo avoids this case by keeping the mock session shorter than the TTL.

### 5.2 Statuses (three independent axes)

**Order status:** `pending_payment`, `awaiting_seller`, `accepted`, `ready_for_handover`, `completed`, `cancelled` (with reason and actor), `rejected` (reason mandatory), `disputed` (P1).

**Payment status:** `none`, `initiated`, `verifying`, `paid`, `failed`, `unknown` (needs reconciliation), `refund_pending`, `refunded`, `refund_failed`.

**Settlement status (on the order):** `not_applicable`, `held` (S in wallet pending), `credited` (S in wallet available), `withheld` (dispute/admin hold; P1).

**Transition rules** (anything else is rejected with 409 and logged):

| From | To | Condition / actor | Effect |
|---|---|---|---|
| `pending_payment` | `awaiting_seller` | Payment verified `paid` (system only) | Reservation committed; ledger entries |
| `pending_payment` | `cancelled` | Buyer, definitive failure, or TTL | Reservation released |
| `awaiting_seller` | `accepted` | Seller within SLA | none |
| `awaiting_seller` | `rejected` | Seller + reason | Full refund; stock returned |
| `awaiting_seller` | `cancelled` | Buyer (free) or system (SLA expiry) | Full refund; stock returned |
| `accepted` | `ready_for_handover` | Seller | none |
| `accepted` | `cancelled` | Seller + reason, or admin + reason | Full refund; stock returned |
| `ready_for_handover` | `completed` | Buyer taps Received, or auto after **48 h** (demo: 5 min) | `held → credited` |
| `ready_for_handover` | `disputed` | Buyer reports a problem (P1) | `withheld` |
| `disputed` | `completed` / `cancelled` | Admin only, reason recorded | Credit wallet, or full refund |
| Any non-terminal | `cancelled` | Admin + reason | Full refund |
| Terminal statuses | none | No reversal; corrections only through compensating ledger entries | none |

**Allowed combinations** (violations are bugs; the Invariant Checker, F-26, reports them):

| `order_status` | `payment_status` | `settlement_status` |
|---|---|---|
| `pending_payment` | none, initiated, verifying, failed, unknown | not_applicable |
| `awaiting_seller`, `accepted`, `ready_for_handover` | paid | held |
| `completed` | paid | credited |
| `rejected`, `cancelled` | none or failed (never paid); refund_pending, refunded, refund_failed (was paid) | not_applicable |
| `disputed` | paid, refund_pending, refunded | withheld (or not_applicable once refunded) |

### 5.3 Online Payment
All gateway-specific details live behind a **PaymentGateway Adapter** with a `mock` implementation (Demo Mode, Section 12) and a future real one (Appendix A). **Server logic is identical in both.**

#### 5.3.1 Standard flow
1. **Checkout:** validate lines (store/product active, current price, minimum order), create the order in `pending_payment`, reserve stock atomically, snapshot `P, b, B, A, r, C`.
2. Create a **PaymentAttempt** with a unique `idempotency_key`. The amount is **always computed on the server**.
3. Call `createPayment(A, callback_url, order_id)`; store the returned `authority` (UNIQUE). Status → `initiated`.
4. Redirect the buyer to the gateway page.
5. The gateway redirects back to `callback_url`. Query parameters are **never trusted**; they only trigger verification.
6. **Verify** server-to-server with `authority` and the expected amount. `paid` requires a successful response **and** equal amount **and** `authority` belonging to this order **and** the order still accepting payment. Store `ref_id` and `fee`.
7. Apply all effects of `paid` in **one DB transaction**: payment and order status, reservation commit, ledger entries, Audit Log.
8. The result page reads state from the **database**, never from URL parameters.

#### 5.3.2 Idempotency
- `authority` and `ref_id` are UNIQUE; at most one `paid` payment per order.
- Verify reads the payment under lock (`SELECT ... FOR UPDATE`); if already `paid`, return the stored result with **no side effects**.
- Checkout uses a client-generated `idempotency_key` plus a locked button so a double click cannot create two orders.
- A second successful payment for an already-paid order is flagged "surplus", refunded automatically and queued for the admin (P1, F-24).

#### 5.3.3 Situations
| Situation | Behavior |
|---|---|
| Gateway reports failed / user cancelled | `failed`; retry allowed until TTL; after TTL, release reservation and cancel order |
| Callback arrives but verify errors or times out | `unknown`; buyer sees "payment under review" (never success or failure); job retries with increasing intervals |
| Buyer paid but never returned | Reconciliation job calls `inquire`; on success runs the same `paid` path |
| Verified amount ≠ order amount | `unknown(amount_mismatch)`; order does **not** advance; admin alert |
| Unknown `authority`, or one belonging to another order | Reject, security log, no state change |
| Gateway unavailable at checkout | Show "payment temporarily unavailable"; release reservation; cancel order |
| Crash after successful verify, before commit | Transaction rolls back; the reconciliation job completes it later (safe to repeat) |

#### 5.3.4 Jobs (P0)
| Job | Interval (live / demo) | Does |
|---|---|---|
| Reservation expiry | 1 min / 15 s | Expire reservations past TTL, cancel their orders, release stock |
| Payment reconciliation | 5 min / 30 s | For payments in `initiated`, `verifying` or `unknown` older than X minutes, call `inquire` and update status; alert the admin if `unknown` for more than Y hours |
| Seller SLA and auto-complete | 1 min / 15 s | Cancel + refund overdue `awaiting_seller` orders; complete `ready_for_handover` orders past the deadline |

All jobs must be safe to run twice and safe to run concurrently.

#### 5.3.5 Refund
- **Full refunds only.** A `Refund` row with a unique `idempotency_key` (order_id + type) prevents duplicates.
- Status `refund_pending → refunded | refund_failed`. `refunded` is confirmed from the adapter response or inquiry, **never assumed**. `refund_failed` goes to an admin queue and the buyer sees a clear message.
- **Under escrow** the money is still held, so a pre-completion refund is: refund `A` through the adapter, remove `S` from seller pending, reverse pending fees. Nothing is clawed back from the seller.
- Gateway fee is **not** refunded; no penalties (OD-11).
- Admin correction **after** a wallet credit is a signed adjustment entry with a mandatory reason (P1; with `dispute_window_hours = 0` it only happens by admin action outside the normal flow).

### 5.4 Financial Ledger

**Principles:** every event writes immutable ledger entries; balances are sums of entries; corrections are compensating entries only.

**Sign convention:** each ledger transaction's entries sum to **zero**. Assets and expenses increase with `+`; liabilities and revenue increase with `−`. Displayed wallet balances are the negated sums of the seller's liability accounts.

**Accounts:** `gateway_cash` (money held at the payment account), `gateway_fee_expense`, `seller_pending[s]`, `seller_available[s]`, `seller_payout_hold[s]`, `platform_fees_pending`, `platform_fees_earned`, `platform_adjustments`.

| Event | Entries (sum = 0) |
|---|---|
| Payment `paid` | `gateway_cash` +(A−G); `gateway_fee_expense` +G; `seller_pending` −S; `platform_fees_pending` −(C+B) |
| Order `completed` | `seller_pending` +S; `seller_available` −S; `platform_fees_pending` +(C+B); `platform_fees_earned` −(C+B) |
| Payout requested (X) | `seller_available` +X; `seller_payout_hold` −X |
| Payout marked paid | `seller_payout_hold` +X; `gateway_cash` −X |
| Payout rejected | `seller_payout_hold` +X; `seller_available` −X |
| Payout returned by bank (after paid) | `gateway_cash` +X; `seller_available` −X |
| Refund before completion | `gateway_cash` −A; `seller_pending` +S; `platform_fees_pending` +(C+B) (gateway fee expense stays) |
| Admin adjustment (Y) | `seller_available` ∓Y; `platform_adjustments` ±Y, reason mandatory |

**Rules**
1. A ledger transaction is written in the same DB transaction as the state change it records.
2. Snapshotted order amounts are the calculation reference; later setting changes do not affect them.
3. Every seller-related entry carries `seller_id`; seller queries **always** enforce `seller_id = current user` in the data-access layer, not only in the UI.
4. Reports are built from the ledger, not from separate counters.
5. **Checks:** the sum of all entries is zero; per seller, `pending + available + payout_hold` equals the sum of that seller's entries; `gateway_cash` equals the net amount the gateway reports (daily, F-26).

### 5.5 Seller Wallet and Payouts

**Wallet balances (ledger views, not editable tables):** Pending (paid, not completed), Available (withdrawable), Payout hold (inside an open request), Lifetime paid out (informational).

**Release:** pending → available when the order becomes `completed` (buyer confirms, or 48 h after `ready_for_handover` with no dispute).

**Payout flow**
1. **Preconditions:** seller approved; amount ≥ minimum payout (default 500,000 rials); amount ≤ available (never negative); no other open request.
2. **First payout only:** the seller enters **full legal name, national ID and IBAN** (`IR` + 24 digits, valid ISO 13616 check digits, in their own name). The admin checks the account holder matches and approves the details. Later changes need re-approval and are blocked while a request is open. Data is encrypted at rest and masked in the UI.
3. The seller requests amount `X` ⇒ status `requested`; `X` moves from available to payout hold atomically.
4. The admin either **rejects** with a reason (⇒ `X` returns to available) or makes the bank transfer outside the platform and records the **bank reference and date**, setting `paid`. In Demo Mode the button is "Mark as paid (simulated)" and generates `DEMO-<id>`.
5. If the bank later returns the transfer, the admin sets `failed` ⇒ `X` returns to available with a note.

**Statuses:** `requested → paid | rejected`; `paid → failed`. A payout request has a unique `payout_ref`; marking `paid` is idempotent and row-locked. Target handling time is 3 business days (informational).

**Isolation:** a seller sees only their own wallet, entries and requests.

### 5.6 Reports (P0 minimum)
| Audience | Content |
|---|---|
| Seller | Orders list (status, `P`, `C`, `S`); wallet summary (pending / available / payout hold / paid out); payout requests with status and bank reference |
| Admin | Financial dashboard: completed sales volume, earned commission and fees, pending fees, gateway fees, net revenue, refunds, escrow balance; queues for unknown payments, `refund_failed` and payout requests; per-seller balances; Audit Log search |

P1 additions: CSV exports, transaction-history pages, daily reconciliation report, data-health page, disputes list.

### 5.7 Other behavior

**Authentication (OD-01 — reversed 2026-12-22 by user request).** Phone number + self-created password. Sign-up asks for an Iranian mobile number, password and confirmation; the new account is a buyer and the response is identical whether the phone was new or already registered (no account enumeration, no overwrite of an existing password). Sign-in uses the same phone + password. Passwords are stored only as salted Django hashes; validators require at least 8 characters, not all digits, not a common password and not equal to the phone, with Persian messages next to the field. Login is rate-limited per IP and per phone and locks out after 5 wrong passwords; unknown phone and wrong password show the same error. A signed-in user can change their password (other sessions are revoked and `password_changed` is audited). Password recovery is an admin-issued one-time link from the manage-users page (hash stored, 30-minute expiry, single use, works in every mode, no SMS required; issuance and completion are audited without any password or token value). The old phone+OTP login flow is replaced; OTP remains only as an optional mock-mode phone-ownership check for the signed-in user's own phone via the Dev Inbox (404 outside mock mode, never creates an account or signs anyone in). One phone number = one account.

**Seller onboarding (OD-02).** The user applies with store name, description, activity category and a private dorm/building; the admin approves or rejects with a reason. National ID and IBAN are collected only at the first payout request. The seller's acceptance of commission and payout terms is recorded.

**Catalog.** Inactive or empty categories are hidden; a category page lists stores with at least one active, in-stock product. Product: name, category, up to 3 images, description, price (integer rials > 0), stock, active flag. A price change affects only later orders.

**Cart.** Single store; adding from another store asks "replace current cart?". Price and stock are rechecked on every display and at checkout; a price change is shown to the buyer before continuing.

**Seller processing (OD-08).** The buyer pays first. The paid order appears in the seller's dashboard (with a notification in P1). The seller must accept or reject within the **SLA (12 h; demo 5 min)**. No response ⇒ system cancellation and full refund. Rejection needs a reason.

**Delivery (OD-12, OD-20).** Each store has a **delivery instructions** text and an optional **delivery contact**. From `accepted` they are visible **only to the buyer of that order**. The buyer may add a note (room/time) visible only to that order's seller. The buyer taps **Received**, or the order auto-completes 48 h after `ready_for_handover`.

**Cancellation (OD-10).** Table in 7.5. After `accepted` the buyer asks the seller (outside the system, using the shared contact); only the seller or admin cancels in the system.

**Disputes (P1, OD-13).** While `ready_for_handover` the buyer can report "not received / wrong item" with text ⇒ `disputed`, settlement `withheld`. The seller can reply. The admin decides **complete** (credit wallet) or **cancel with full refund**, with a reason.
*Known gap until F-21 ships:* a buyer cannot block auto-completion. The demo script should show disputes only if F-21 is built.

**Admin deactivation (P1, OD-16).** Deactivating a store or product blocks new orders immediately; paid orders continue unless the admin cancels a specific order (full refund, reason).

---

## 6. User Stories

| ID | Story | Feature | Pri |
|---|---|---|:--:|
| US-B01 | As a buyer I sign in with my phone number and a one-time code. | F-01 | P0 |
| US-B02 | I browse categories and stores and search products. | F-04 | P0 |
| US-B03 | I put products from one store in a cart and see the exact total before paying. | F-07, F-08 | P0 |
| US-B04 | I pay online and am sure that if money was deducted, my order exists. | F-09, F-10 | P0 |
| US-B05 | I see clear status and a retry option when payment fails or is unclear. | F-09, F-10 | P0 |
| US-B06 | I track my order and see delivery info after acceptance. | F-11, F-12 | P0 |
| US-B07 | I confirm receipt. | F-11 | P0 |
| US-B08 | I cancel an unprocessed order and get my money back, and see refund status. | F-13 | P0 |
| US-B09 | I report a problem with an order. | F-21 | P1 |
| US-B10 | I see my payment and refund history. | F-25 | P1 |
| US-S01 | I apply to sell and provide ID and bank details only when I first withdraw. | F-03, F-15 | P0 |
| US-S02 | I manage my store, products and stock. | F-05 | P0 |
| US-S03 | I accept or reject new paid orders within the deadline. | F-11 | P0 |
| US-S04 | I mark orders ready for handover and edit delivery instructions. | F-11 | P0 |
| US-S05 | I see commission and net share per order. | F-16 | P0 |
| US-S06 | I see my wallet: pending, available, in payout. | F-15, F-16 | P0 |
| US-S07 | I request a payout and track it. | F-15 | P0 |
| US-S08 | I export transactions as CSV. | F-27 | P1 |
| US-S09 | No other seller can see my financial data. | F-02 | P0 |
| US-A01 | I approve or reject seller applications. | F-03 | P0 |
| US-A02 | I manage categories and, in P1, deactivate stores/products. | F-04, F-28 | P0/P1 |
| US-A03 | I resolve unknown payments and failed refunds. | F-10, F-13, F-16 | P0 |
| US-A04 | I review payout requests, record the bank reference and see what is owed to each seller. | F-15 | P0 |
| US-A05 | I see commission, gateway fees and the escrow balance. | F-16 | P0 |
| US-A06 | I configure commission and limits. | F-22 | P1 |
| US-A07 | I decide disputes. | F-21 | P1 |
| US-A08 | All financial and admin actions are in an Audit Log. | F-02 | P0 |

---

## 7. Business Rules

### 7.1 Inventory
- **BR-01** Reservation only through the atomic conditional update; `reserved ≤ on_hand` always (DB CHECK).
- **BR-02** Reserve at checkout; the cart holds no stock.
- **BR-03** TTL (15 min) ≥ gateway payment-session timeout + margin.
- **BR-04** Reservation → committed only with `payment_status = paid`.
- **BR-05** Release is idempotent and happens once.
- **BR-06** Stock returns automatically on rejection/cancellation before `ready_for_handover`.
- **BR-07** Line price and name are snapshotted on the order.
- **BR-09** Every stock change writes a `StockMovement`.

### 7.2 Orders
- **BR-10** One store per order; sellers cannot buy from their own store.
- **BR-11** Minimum order amount (100,000 rials), stored in settings.
- **BR-12** Transitions only per Section 5.2, each recorded with actor, time, reason.
- **BR-13** Sellers see only `paid` orders of their store.
- **BR-14** Seller SLA 12 h; no response ⇒ system cancellation and full refund.
- **BR-15** Buyer may confirm any time after `ready_for_handover`; otherwise auto-complete after 48 h.

### 7.3 Payment
- **BR-16** `paid` only after server-side verify, amount match and `authority` matching the order.
- **BR-17** Amounts are always computed on the server.
- **BR-18** `authority` and `ref_id` unique; one `paid` payment per order.
- **BR-19** Repeated callback or verify has no effect.
- **BR-20** An unknown outcome is never shown as success or failure.
- **BR-23** No card data or PINs are ever stored or logged.
- **BR-24** The gateway sits behind the Adapter; swapping gateways must not change the data model.
- *Deferred with F-24:* BR-08 (late payment) and BR-22 (surplus payments).

### 7.4 Commission, ledger, wallet, payouts
- **BR-25** Integer rials; rates in bps; round half up; remainder to the platform.
- **BR-26** `r`, `b`, `A`, `B`, `C`, `S` are snapshotted on the order at creation.
- **BR-27** Commission and fees are earned only at `completed`.
- **BR-28** `G` is recorded from the gateway (or mock) response; the platform bears it.
- **BR-29** Ledger is append-only and balanced; corrections only by compensating entries with a reason.
- **BR-30** Wallet credited to pending on `paid`, to available only on `completed`.
- **BR-31** Minimum payout 500,000 rials; one open request per seller; never exceeds available.
- **BR-32** Payout transitions are idempotent and locked; marking `paid` twice has no effect.
- **BR-34** A seller sees only their own wallet, entries and requests.
- **BR-35** National ID and IBAN are admin-approved before the first payout; changes need re-approval and are blocked while a request is open.
- **BR-36** (P1) An admin adjustment can make `available` negative; while negative the seller cannot request payouts and later credits first cover the deficit.
- **BR-45** Only the admin changes settings; every change is Audit-Logged with old/new values and affects only new orders.

### 7.5 Cancellation and refund (OD-10, OD-11)
| Stage | Who | Condition | Result |
|---|---|---|---|
| `pending_payment` | Buyer / system | Free | No payment; reservation released |
| `awaiting_seller` | Buyer | Free | Full refund |
| `awaiting_seller` | Seller (reject) | Reason mandatory | Full refund |
| `awaiting_seller` | System | SLA expired | Full refund |
| `accepted` | Seller or admin | Reason mandatory | Full refund |
| `accepted` | Buyer | Asks the seller; cannot cancel directly | n/a |
| `ready_for_handover` | None directly | Dispute (P1) or admin | Admin decision |
| `completed` | None | Not allowed | n/a |
- **BR-37** Refund is full only, returned through the adapter to the original payment.
- **BR-38** Gateway fee is not refunded; no penalties.
- **BR-39** No commission is collected on cancelled or refunded orders.
- **BR-41** Cancellation, refund and delivery rules are shown at checkout and on a rules page.

### 7.6 Store and access
- **BR-42** An inactive store/product cannot receive new orders.
- **BR-43** Each seller accesses only their own resources.
- **BR-44** Delivery info is visible only to the order's parties (and admins during review).

---

## 8. Acceptance Criteria and Tests

### 8.1 Definition of Done (financial and order features)
1. **Persistent:** state is in the database and survives refresh and restart; required ledger and Audit Log rows exist.
2. **Server-enforced:** validation and access control cannot be bypassed by editing requests.
3. **Verified payment:** "payment successful" appears only after server-side verify through the adapter (the mock's separate verify endpoint in Demo Mode).
4. **Consistent:** the three status axes and ledger invariants hold after every scenario.
5. **Negative paths** (failure, duplicate, concurrent, network loss) have defined, tested behavior.
6. **Observable:** an admin can see why any state holds.

### 8.2 Invalid implementations (not accepted)
- A success page or button that changes a label without server persistence and verification.
- `paid` decided from the `Status=OK` URL parameter or from the client.
- A mock path that skips server-side verification, or a mock gateway reachable in live mode.
- Stock checked "read then write", or deducted only on the client.
- Reports built from fixed numbers or unreconciled counters.
- Status changes without state-machine validation and history.
- A refund shown as done without adapter confirmation.
- Ownership filtering only in the UI.

### 8.3 Acceptance criteria (Given / When / Then)
Criteria marked *(P1)* belong to P1 features.

**AC-01 Authentication and access**
- Buyer calls a seller/admin API ⇒ 403 and a security event.
- Seller A requests seller B's order/product/wallet ID ⇒ 403/404 with no data and no existence-revealing difference.
- Auth rules (updated 2026-12-22): 5 wrong passwords in 15 min lock login attempts; per-IP and per-phone limits apply; unknown phone and wrong password return the same error; signup returns the same generic message for new and existing phones. Optional mock-only phone-verification OTPs still follow the 6-digit/mock-Dev-Inbox rules (2 min expiry, 5 wrong attempts invalidate, 60 s resend).

> **Divergence recorded 2026-11-28 (Phase 1, item k).** The implementation keeps
> **404** for a wrong-role request, not the 403 written above.
> `accounts/permissions.py::role_required` raises `Http404` so a buyer cannot tell
> a seller/admin page apart from a missing page. This matches the
> "no existence-revealing difference" rule and the existing tests assert 404.
> Still missing from AC-01: a plain role mismatch does **not** yet write a
> security-event Audit Log row; that gap is listed in `PROGRESS.md` rather than
> claimed as done.

**AC-02 Seller onboarding and payout details**
- Application ⇒ `pending_review`; an unapproved seller cannot create a store.
- Payout request without admin-approved identity/IBAN ⇒ rejected with a clear message.
- IBAN not matching `IR` + 24 digits with valid check digits ⇒ validation error.
- IBAN change while a request is open ⇒ rejected; otherwise needs admin re-approval and is Audit-Logged.

**AC-03 Product and stock**
- `on_hand = 3`, two buyers concurrently check out 2 units each ⇒ exactly one order; `reserved ≤ on_hand` always.
- Reservation past TTL ⇒ job marks it `expired`, decreases `reserved`, cancels the order.
- Seller sets `on_hand < reserved` ⇒ rejected.
- Price change after ordering ⇒ earlier order unchanged.

**AC-04 Cart and checkout**
- Adding a second store's product ⇒ warning, and replacement only on confirmation.
- Order below minimum amount ⇒ rejected.
- Same checkout submitted twice with one key ⇒ one order, one reservation.
- Displayed `P`, `B`, `A` equal the stored order amounts and the amount sent to the adapter.

**AC-05 Payment**
- Successful payment ⇒ after verify: `paid`, `awaiting_seller`, reservation committed, `on_hand` decreased, correct ledger rows, `ref_id` and `fee` stored.
- Forged callback (`Status=OK`, fake `authority`) ⇒ no state change, security event.
- Repeated callback ⇒ identical result, zero new ledger rows, stock not decremented again.
- User never returned ⇒ reconciliation job moves the order to `awaiting_seller`.
- Failed or abandoned payment ⇒ `failed`, retry possible until TTL, then release.
- Verified amount ≠ order amount ⇒ `unknown(amount_mismatch)`, order does not advance *(P1)*.
- Two successful payments for one order ⇒ second refunded and queued for admin *(P1)*.
- Payment after expiry without stock ⇒ cancel + full refund *(P1)*.

**AC-06 Fulfilment**
- `awaiting_seller` past SLA ⇒ system cancel and refund.
- Rejection without a reason ⇒ validation error.
- Illegal transition (e.g. seller `accepted → completed`) ⇒ 409, no change.
- Delivery info retrievable only by that order's buyer; others get 403.
- "Received" ⇒ `completed`, time recorded; no response by deadline ⇒ auto-complete.

**AC-07 Cancellation and refund**
- Buyer cancels in `awaiting_seller` ⇒ `refund_pending` then `refunded` after adapter confirmation; compensating ledger rows; stock returned; commission reversed.
- Second refund request ⇒ no second row.
- Adapter error on refund ⇒ `refund_failed`, admin queue; the UI never says "refund done".
- Buyer cancels in `ready_for_handover` ⇒ rejected.

**AC-08 Commission and ledger**
- `P = 1,200,000`, `r = 500`, `b = 0`, mock `G = 12,000` ⇒ `C = 60,000`, `B = 0`, `A = 1,200,000`, `S = 1,140,000`, `N = 48,000`, and `A = S + C + B`.
- Every ledger transaction sums to zero; rounding differences go to the platform.
- Changing `r` ⇒ earlier orders keep their snapshot.
- Cancelled/refunded order ⇒ earned commission is zero.

**AC-09 Wallet and payouts**
- Payment ⇒ seller pending +`S`, available unchanged.
- Completion ⇒ `S` moves pending → available exactly once; fees move to earned.
- Cancel/reject before completion ⇒ pending −`S`, no commission earned.
- Payout `X ≤ available` and ≥ minimum ⇒ available −`X`, hold +`X` atomically; `X > available` or a second open request ⇒ rejected.
- Two simultaneous payout requests ⇒ only one succeeds.
- Marking a payout `paid` twice ⇒ hold decreases once.
- Rejected or bank-returned payout ⇒ amount returns to available with an Audit Log entry.
- `pending + available + hold` equals the sum of that seller's ledger entries.
- A `disputed` order's `S` stays pending until the admin decides *(P1)*.

**AC-10 Reports and isolation**
- Seller report totals equal ledger totals for that `seller_id`; tampering with `seller_id` yields only own data.
- Admin escrow figures reconcile with the ledger.

**AC-11 Settings** *(P1)*
- Admin changes rates ⇒ only new orders use them; old orders keep snapshots; change Audit-Logged with old/new values; invalid values (negative, > 100%) rejected.

**AC-12 Demo Mode**
- `PAYMENT_MODE=mock` ⇒ every P0 scenario in 12.3 produces the documented outcome through the normal verify/reconciliation path.
- `PAYMENT_MODE=live` ⇒ mock endpoints, Demo Controls and Dev Inbox return 404 and cannot be enabled by request parameters.
- No card data is requested, stored or logged anywhere.

### 8.4 Test scenarios
Evidence means database/ledger/log records, not just the UI. **P0** tests gate the demo.

| ID | Pri | Scenario | Expected result and evidence |
|---|:--:|---|---|
| T-01 | P0 | Full purchase: OTP login → cart → pay (S1) → accept → ready → Received → payout request → admin marks paid | Order `completed`; wallet pending → available → hold → paid out; balanced ledger; payout record with reference |
| T-02 | P0 | Concurrent last-unit purchase (100 scripted runs) | Exactly one order every run; `reserved ≤ on_hand` |
| T-03 | P0 | Reservation expiry | Reservation `expired`, stock freed, order `cancelled`, `StockMovement` |
| T-04 | P0 | Failed payment then retry | `failed` then `paid`; one reservation; one ledger set |
| T-05 | P0 | Same callback sent 5 times | One `paid`; no extra rows; stock decremented once |
| T-06 | P0 | Forged callback | No state change; security event |
| T-07 | P0 | User never returns | Job sets `awaiting_seller` after the interval |
| T-08 | P1 | Verify failure (S8) | `unknown`, "under review" shown, later `paid` |
| T-09 | P1 | Amount mismatch (S9, unit test) | `unknown(amount_mismatch)`; alert; order stays |
| T-10 | P1 | Late payment with stock | Re-reserve; order continues |
| T-11 | P1 | Late payment without stock | Cancel + full refund + compensating ledger |
| T-12 | P1 | Two payments, one order (S11) | One `paid`; second refunded; admin queue |
| T-13 | P0 | Seller rejection | `rejected`, refund, stock returned, commission reversed |
| T-14 | P0 | Seller SLA (accelerated) | System cancellation and refund |
| T-15 | P0 | Buyer cancel at each stage | Free + refund in `awaiting_seller`; blocked in `accepted` and `ready` |
| T-16 | P0 | Failed refund (S12 fail) | `refund_failed`, admin queue; UI never shows "refunded" |
| T-17 | P0 | Duplicate refund request | One `Refund` row |
| T-18 | P0 | Commission math: 20 boundary amounts (1, 999, 1,200,000, …), `b = 0` and `b > 0` | `A = P + B`; `A = S + C + B`; rounding favors platform; all ledger transactions sum to zero |
| T-19 | P1 | Rate change after order creation | Earlier order unchanged |
| T-20 | P0 | Wallet release via Received and via auto-complete | Pending → available exactly once each; fees earned |
| T-21 | P0 | Payout request: double click, over-limit, second open request | One request; others rejected; available never negative |
| T-22 | P0 | Admin payout: mark paid twice; reject; bank-return | Hold decreases once; rejected/returned amounts back to available; Audit Log |
| T-23 | P0 | Seller A uses B's IDs on every seller endpoint | All 403/404; no leak |
| T-24 | P1 | Daily reconciliation with a planted discrepancy | Shows in report; resolvable |
| T-25 | P1 | Invariant Checker with planted inconsistent states | Reported in data-health page |
| T-26 | P1 | Dispute with both admin outcomes | Wallet released or refund; Audit Log |
| T-27 | P0 | Auto-complete | Automatic `completed`; one wallet release |
| T-28 | P0 | Payout without approved IBAN; IBAN change with open request | Rejected; re-approval required; Audit Log |
| T-29 | P1 | Deactivate store with active order | New orders blocked; existing order continues |
| T-30 | P1 | 50 concurrent checkouts | No deadlocks or reservation leaks |
| T-31 | Live | Real small-value payment, refund, payout (pilot) | Gateway panel, ledger and bank all match |
| T-32 | P0 | Lost callback (S5) | Job calls `inquire` and sets `paid` |
| T-33 | P1 | Duplicate and delayed callback (S6, S7) | One `paid`; "under review" then "paid" |
| T-34 | P0 | Decline, cancel, abandon (S2, S3, S4) | `failed` or abandoned; reservation held to TTL then released; retry works |
| T-35 | P1 | Refund outcomes: success, delayed (S12) | `refunded` / `refund_pending → refunded` |
| T-36 | P0 | App started with `PAYMENT_MODE=live`; request mock URLs | 404; Demo Controls unavailable |
| T-37 | P0 | Auth rules (replaced 2026-12-22): password lockout after 5 wrong passwords, per-IP/per-phone rate limits, unknown phone vs wrong password identical response; optional mock OTP verify rules (wrong attempts, expiry, resend) | Per rules; identical login responses |
| T-38 | P1 | Settings change 5% → 8% | New order 8%, old order 5%, Audit Log |

**Demo readiness:** all P0 tests pass and AC-01..AC-10 and AC-12 pass for P0 items, with evidence recorded.

---

## 9. User Flows and Pages

### 9.1 Flows
1. **Sign-in and seller activation:** phone → OTP (Dev Inbox in demo) → signed in as buyer → "Start selling" form + terms → `pending_review` → admin approves or rejects with reason → create store and products.
2. **Purchase:** browse/search → product → cart (recheck price/stock) → checkout (breakdown, minimum) → server validates, creates order, reserves stock, creates PaymentAttempt → gateway page → callback → server verify → one transaction (paid, commit, ledger) → result page from DB (successful / failed with retry / under review).
3. **Fulfilment:** seller sees paid order → accept/reject (SLA) → ready for handover → buyer sees delivery info → in-person handover → Received (or auto after 48 h) → wallet available.
4. **Cancellation and refund:** event → rule check → status change → release/return stock → adapter refund → `refund_pending` → confirmation → `refunded` → compensating ledger. Failure → `refund_failed` → admin queue.
5. **Wallet and payout:** paid → pending → completed → available → payout request (first time: identity + IBAN for approval) → admin pays by bank and records reference → `paid`. Rejected or failed → back to available.
6. **Dispute (P1):** buyer reports during `ready_for_handover` → `disputed` → admin reviews both texts → complete or refund.

### 9.2 Pages
| Area | Pages |
|---|---|
| Public / buyer | Homepage; sign-in (phone + OTP); category; store; search results; product detail; cart; **checkout** (breakdown, rules summary, delivery note, pay button locked after click); payment result; my orders and detail (timeline, delivery info, cancel, Received, refund status); rules page. *P1:* notifications, transaction history, report-a-problem. |
| Seller | Application; dashboard (orders needing action with SLA countdown, wallet summary); store (with delivery instructions); products and product form (stock and reserved); orders and detail; **wallet**; **payout requests** (first-time identity + IBAN form). *P1:* CSV export. |
| Admin | Seller applications; users/stores/products/categories; orders and payments (three-axis status, events); unknown payments queue; refunds queue; **payout queue** (identity/IBAN approval, reject / mark paid with reference, per-seller totals); **financial dashboard**; Audit Log; **Demo Controls** and **Mock Gateway pages** (mock mode only). *P1:* settings, disputes, deactivation, data health. |

> **Divergence recorded 2026-12-23 (redesign and notifications, approved; not yet fully implemented).**
> **There is no public store page, and this work will not add one or a new store URL.**
> Store name, completed-order count (hidden at 0; no ratings/stars) and the
> optional seller-consented public room label will be shown on existing surfaces:
> product cards, product detail next to the store name, and category/search store
> listings. The private dorm/building field stays private (PRV-01); the opt-in
> room label is the only explicit exception. In-app notifications (F-20/OD-17)
> are promoted from P1 to part of this work, in-app only (no SMS). All listed
> pages are being restyled without changing URLs, field names or behaviour; the
> sign-in pages use the phone + password flow recorded on 2026-12-22.

---

## 10. Non-Functional Requirements, Security and Privacy

### 10.1 Non-functional requirements
| ID | Requirement |
|---|---|
| NFR-01 | **Persian (RTL) UI**; dates displayed in the Jalali calendar and stored in UTC; time zone Asia/Tehran; amounts stored as integer rials and displayed in tomans with digit grouping; Persian and Latin digits accepted in input |
| NFR-02 | Responsive design for phones first; current Chrome, Safari and Firefox (last two versions) |
| NFR-03 | Performance at demo scale: p95 page response under 2 s with 50 concurrent users (T-30, P1) |
| NFR-04 | Relational DB with transactions and row locking; DB-level constraints for the invariants in Section 11 |
| NFR-05 | Background jobs run through one scheduler and are idempotent |
| NFR-06 | Structured logging of payment events, state transitions and security events; no secrets, OTPs or card data in logs |
| NFR-07 | Backups of the database before each demo and a tested restore |
| NFR-08 | Basic accessibility: labels, contrast, keyboard operability of checkout and payment-result pages |
| NFR-09 | Configuration (payment mode, secrets) from environment variables only |
| NFR-10 | Image uploads stored outside the web root or on object storage, served through safe URLs |

### 10.2 Security
| ID | Requirement |
|---|---|
| SEC-01 | RBAC and server-side ownership checks on every endpoint (prevent IDOR), especially orders, wallet and ledger |
| SEC-02 | OTP: 2 min expiry, 5 attempts, 60 s resend, per-phone and per-IP rate limits, identical responses for known and unknown numbers; sessions expire and can be revoked |
| SEC-03 | OTPs stored hashed with short TTL |
| SEC-04 | Input validation, output encoding (XSS), parameterized queries, CSRF protection |
| SEC-05 | Image upload type and size limits, content check, safe file names |
| SEC-06 | HTTPS and HSTS outside local development |
| SEC-07 | Payment: no card data stored; server-side verify and amount/authority match; callback endpoint looks up by `authority` only, trusts no parameters, is rate-limited and discloses nothing. **Mock endpoints exist only when `PAYMENT_MODE=mock` and return 404 otherwise.** |
| SEC-08 | Idempotency of every financial operation through unique keys and DB constraints |
| SEC-09 | Immutable Audit Log; every financial or admin action needs a reason; at least two admin accounts recommended in live mode |
| SEC-10 | IBAN/identity change: admin re-approval, notification, blocked while a payout is open |
| SEC-11 | Alerts for suspicious patterns: repeated failed payments, frequent IBAN changes, many refunds |
| SEC-12 | Seller financial isolation enforced in the data-access layer (mandatory `seller_id` filter) |

### 10.3 Privacy
| ID | Requirement |
|---|---|
| PRV-01 | Phone numbers, rooms and identity are never shown on public pages |
| PRV-02 | Delivery info only to the parties of the order, from `accepted` |
| PRV-03 | National ID and IBAN encrypted at rest, masked in the UI, visible only to the owner and admins |
| PRV-04 | Seller reports show only the buyer's display name |
| PRV-05 | Retention of financial and identity data per legal advice (OD-14); other data deletable or anonymizable |
| PRV-06 | Plain-language notice of what is collected and why |

---

## 11. Core Data Entities
All amounts are BIGINT rials. Types and names are finalized in technical design.

| Entity | Key fields and constraints |
|---|---|
| **User / UserRole** | id, unique phone, display name, account status; role and status |
| **SellerProfile** | user_id (1:1), store name/description/category, private dorm/building, review status, reviewer, terms-acceptance date; payout details: legal name, national ID (encrypted), IBAN (encrypted), `payout_details_status` (`none/pending/approved`), approver |
| **Store** | id, owner_user_id, name, description, image, category, status, `delivery_instructions`, `delivery_contact` (optional) |
| **Category** | id, name, active, order |
| **Product / ProductImage** | store_id, category_id, name, description, `price`, `stock_on_hand`, `stock_reserved`, active; CHECK `0 ≤ stock_reserved ≤ stock_on_hand`; max 3 images |
| **StockReservation / StockMovement** | reservation: order_item_id, product_id, quantity, status, `expires_at`; movement: product_id, type, amount, reference, reason, time |
| **Cart / CartItem** | user_id, store_id; product_id, quantity |
| **Order / OrderItem / OrderStatusHistory** | order: buyer_id, store_id, seller_id, the three status axes, `subtotal_P`, `buyer_fee_bps`, `buyer_fee_B`, `amount_A`, `commission_bps`, `commission_C`, `seller_net_S`, `buyer_note`, `idempotency_key` (UNIQUE), `cancel_reason`, `cancelled_by`; item: product snapshot (name, unit price), quantity; history: from/to, actor, reason, time |
| **Payment** | order_id, `provider`, `authority` (UNIQUE), `ref_id` (UNIQUE, nullable), amount, `gateway_fee`, status, `idempotency_key`, raw response (no sensitive data); at most one `paid` per order |
| **PaymentEvent** | payment_id, type (request / callback / verify / inquiry), payload summary, time |
| **Refund** | order_id, payment_id, amount, status, `provider_ref`, `idempotency_key` (UNIQUE), reason |
| **LedgerTransaction / LedgerEntry** | transaction: event type, reference (order / refund / payout), time; entry: account, `seller_id` (nullable), signed amount; each transaction sums to 0; entries immutable |
| **PayoutRequest** | seller_id, `payout_ref` (UNIQUE), amount, status (`requested/paid/rejected/failed`), `bank_reference`, `paid_at`, reviewer, reason; at most one `requested` per seller |
| **WalletTransaction** | A **view** over ledger entries (credit_pending, release, payout_hold, payout_paid, payout_returned, adjustment, refund_reversal), not an editable table |
| **Dispute** *(P1)* | order_id, buyer text, seller response, status, admin decision, reason |
| **ReconciliationRun / Mismatch** *(P1)* | date, result; mismatch type, payment_id, review status, note |
| **Notification** *(P1)* | user_id, type, reference, read flag |
| **SystemSetting** | key, value, history, changed-by: `commission_bps` (500), `buyer_fee_bps` (0), `min_order_amount` (100000), `min_payout_amount` (500000), `reservation_ttl_min` (15), `seller_sla_hours` (12), `auto_complete_hours` (48); `payment_mode` is read from the environment, never editable |
| **AuditLog** | actor, action, target, before/after summary, reason, IP, time |

**Key constraints:** `UNIQUE(payment.authority)`, `UNIQUE(payment.ref_id)`, `UNIQUE(order.idempotency_key)`, `UNIQUE(refund.idempotency_key)`, `UNIQUE(payout_request.payout_ref)`, one `paid` payment per order, one open payout request per seller, `CHECK(stock_reserved ≤ stock_on_hand)`, and a zero-sum check per ledger transaction (service-level check plus automated tests, or a DB trigger).

---

## 12. Demo Mode and Mock Payment Gateway

### 12.1 Principles
- Goal: show the **complete money flow** on a laptop or cheap server with no gateway, bank or SMS account.
- **Same server logic in all modes.** Only the `PaymentGateway` and SMS adapters change with `PAYMENT_MODE = mock | sandbox | live`.
- The mock is **not a shortcut:** the app still creates a payment, redirects, receives a callback, calls a **separate server-to-server verify**, stores the result and reconciles lost callbacks.
- No card data is ever collected: the mock page has **buttons and a scenario selector, no card fields**.
- Demo-only features exist only when `PAYMENT_MODE=mock` and return 404 otherwise (AC-12, T-36).

### 12.2 Adapter contract
| Method | Input | Output |
|---|---|---|
| `createPayment` | amount `A`, `callback_url`, `order_id`, description | `authority`, `pay_url` |
| `verify` | `authority`, expected amount | `status` (`paid` / `not_paid` / `already_verified` / `error`), `ref_id`, `fee` |
| `inquire` | `authority` | `status` (`paid` / `failed` / `abandoned` / `pending`), `ref_id`, `fee` |
| `refund` | `ref_id`, amount, reason | `status` (`success` / `pending` / `failed`), `refund_ref` |

The rest of the app stores only `authority`, `ref_id`, amount, `fee`, status and timestamps. A `reverse` method (fee-free cancellation within a short window) is optional and deferred.

### 12.3 Mock Gateway behavior
**Endpoints (mock mode only):** `POST /mock-gateway/request`, `GET /mock-gateway/pay/{authority}`, `POST /mock-gateway/verify`, `POST /mock-gateway/inquire`, `POST /mock-gateway/refund`. The mock keeps **its own table** of transactions, separate from the app's.

**Rules it enforces like a real gateway:** `verify` succeeds only if the mock transaction is actually paid **and** the amount matches; `verify` before payment returns `not_paid`; a second `verify` returns `already_verified` (the app treats it as idempotent success); an `authority` can be paid once. **Mock fee (illustrative):** `min(round(amount × 1%), 60,000 rials)`.

**Scenarios** (chosen on the mock page; default set in Demo Controls):

| # | Pri | Scenario | Expected outcome |
|---|:--:|---|---|
| S1 | P0 | Successful payment | verify → `paid`; order `awaiting_seller`; wallet pending +`S`; ledger rows |
| S2 | P0 | Bank decline / insufficient funds | `failed`; retry until TTL |
| S3 | P0 | User cancels | `failed`; reservation held until TTL, then released |
| S4 | P0 | User closes window (abandoned) | Stays `initiated`; after TTL release and cancel |
| S5 | P0 | **Success but callback lost** | "Payment under review"; reconciliation `inquire` → `paid` |
| S6 | P0 | **Duplicate callback** | One `paid`; no double credit |
| S7 | P1 | Delayed callback (30 s) | "Under review" then `paid` |
| S8 | P1 | Verify temporarily fails | `unknown` → retried → `paid` |
| S9 | P1 | Amount tamper (demo-only toggle) | `unknown(amount_mismatch)`; order does not advance |
| S10 | P0 | **Forged callback** (Demo Controls button) | Rejected; security event |
| S11 | P1 | Two payments for one order | One `paid`; second refunded and queued |
| S12 | P0 | Refund modes (`MOCK_REFUND_MODE`): `success` / `delayed` (≈60 s) / `fail` | `refunded` / `refund_pending → refunded` / `refund_failed` + admin queue |

### 12.4 Demo accounts and seed data
- **Fake phone numbers** (not real people): admin `0900 000 0000`; buyers `0900 000 0001..0003`; sellers `0900 000 0011` ("Glow Room", Cosmetics, approved), `0900 000 0012` ("Midnight Bites", Food, approved), `0900 000 0013` (application pending, for the approval demo). In mock mode only, `seed_demo` gives every seeded account the obviously fake password **`DemoPass-2026!`** (stored only as a salted hash; the seed refuses non-mock mode and is idempotent). Optional phone-verification codes still appear on the Dev Inbox (`/dev/inbox`); they are not used to log in.
- **Categories:** Cosmetics, Food, Clothing, Handmade.
- **Products (≈8):** normal items with stock; **"Last Item Demo"** with stock = 1; one out of stock; one inactive.
- **Wallets:** seller 0011 already has completed orders so `available` exceeds the minimum payout.
- **Settings:** defaults from Section 3. "Reset demo data" is available in mock mode only.

### 12.5 Accelerated timers
| Setting | Live default | Demo |
|---|---|---|
| Reservation TTL | 15 min | 3 min |
| Seller SLA | 12 h | 5 min |
| Auto-complete after `ready_for_handover` | 48 h | 5 min |
| Expiry / SLA / auto-complete job tick | 1 min | 15 s |
| Reconciliation tick | 5 min | 30 s |

Demo Controls also has **"Run jobs now"**. There is no fake system clock; timers are simply short.

### 12.6 What is real and what is simulated
| Real in the demo | Simulated |
|---|---|
| Orders, stock reservation, concurrency control | Card entry and bank authorization |
| Server-side verification, idempotency, reconciliation | Gateway network behavior |
| Ledger, escrow, wallet, commission math | SMS delivery |
| Cancellation, refund state machine | The actual bank transfer for payouts |
| Payout workflow and admin processing | Gateway fees (mock formula) |
| Reports, Audit Log | |

### 12.7 Demo script (≈15 minutes)
1. **Login with phone + password** (`DemoPass-2026!`, mock-mode seeded demo password) as seller `0011`; show the store and products. Approve seller `0013` as admin (also logs in with the seeded demo password).
2. **Browse and cart** as buyer `0001`; show the **price breakdown**. *(P1: as admin change commission to 8% and show it affects only new orders, then restore 5%.)*
3. **Pay (S1):** checkout → mock gateway → success; show `awaiting_seller`, wallet **pending** and the ledger rows.
4. **Fulfil:** seller accepts → ready → buyer sees delivery instructions → **Received** → wallet **available**; show fees earned on the admin dashboard.
5. **Payout:** seller requests payout → enters (fake) identity and IBAN → admin approves details → seller requests the amount → admin **Mark as paid (simulated)** → seller sees the reference.
6. **Failures:** S2 then retry success; S3; S4 → wait 3 minutes → reservation released, order cancelled.
7. **Lost callback (S5):** "payment under review" → "Run jobs now" → paid.
8. **Duplicate (S6) and forged (S10) callbacks:** one credit; forgery rejected.
9. **Concurrency:** two browsers buy "Last Item Demo" → one succeeds.
10. **Refunds:** seller rejects a paid order → `refunded`; set `MOCK_REFUND_MODE=fail` → `refund_failed` in the admin queue.
11. *(P1)* **Dispute:** order in `ready_for_handover` → buyer reports → admin refunds.
12. **Reports:** seller wallet; admin dashboard with escrow figures. *(P1: data-health page all green.)*

### 12.8 Switching to Live Mode
1. Complete OD-14, OD-15 and Appendix A prerequisites; get written answers to PV-01..PV-10.
2. Implement the real adapter (sandbox first); keep the mock for tests only.
3. Set `PAYMENT_MODE=live` through the environment only; confirm mock endpoints, Demo Controls and Dev Inbox are gone (T-36).
4. Replace the mock SMS with a real provider; restore live timers.
5. Re-check minimum order and commission against the real tariff (PV-06).
6. Run the small real-money pilot (T-31).
7. Launch with a few sellers; review discrepancies daily.

---

## 13. Decisions

### 13.1 Register
| ID | Topic | Status | Decision |
|---|---|---|---|
| OD-00 | Country, currency | Decided | Iran, IRR (integer rials; UI in tomans) |
| OD-01 | Authentication | **Reversed 2026-12-22** | Was phone + OTP, no passwords. Now phone + self-created password (signup/login/change-password); optional mock-only OTP phone verification; admin-issued one-time password reset; no SMS in the recovery path |
| OD-02 | Seller onboarding | Decided | Admin approves application; national ID + IBAN collected and approved at first payout |
| OD-03 | Gateway | Decided (for now) | Adapter; **Mock Gateway** for the demo; real provider chosen at go-live |
| OD-04 | Fund flow | Decided | Escrow → seller wallet (pending/available) → payout request → manual bank payout |
| OD-05 | Gateway fee bearer | Decided (**simplified in v0.4**) | Platform bears it; seller-bears option is P2 |
| OD-06 | Commission | Decided | Admin-configurable, default 5%; optional buyer fee, default 0% |
| OD-07 | Release timing | Decided | At completion; minimum payout 500,000 rials; payout handled ≤ 3 business days |
| OD-08 | Seller approval vs payment | Decided | Buyer pays first; seller accepts within 12 h or auto-cancel and refund |
| OD-09 | Reservation TTL / stock return | Decided | 15 min; automatic return before `ready_for_handover` |
| OD-10 | Cancellation | Decided (**simplified**) | Table 7.5; buyer cannot cancel directly after `accepted` |
| OD-11 | Refunds | Decided | Full only, to original payment; fee not refunded; no penalties |
| OD-12 | Receipt confirmation | Decided | Received, or auto-complete 48 h after ready |
| OD-13 | Disputes | Decided, **P1** | Buyer text + seller reply + admin decision, only while `ready_for_handover` |
| OD-14 | Legal/tax owner, VAT, seller terms | **Open (go-live)** | Needs an accountant/lawyer |
| OD-15 | Dormitory regulations | **Open (go-live)** | Needs dorm administration input |
| OD-16 | Deactivated store with active orders | Decided, **P1** | New orders blocked; paid orders continue unless admin cancels |
| OD-17 | Notifications | **Promoted 2026-12-23** (was P1) | In-app; SMS only for OTP. Now being built as part of the redesign work, with a DB unique constraint per user and event key. |
| OD-18 | Scale | Decided (assumption) | ≈500 users, ≤ 50 orders/day, one server and database |
| OD-19 | Admin roles | Decided | One admin role |
| OD-20 | Delivery info | Decided | Instruction text + optional contact, shown only to the order's buyer from `accepted` |
| OD-21 | UI language | **New, decided (default)** | Persian RTL, Jalali dates |
| OD-22 | Payout states | **New, decided** | `requested → paid / rejected`, `paid → failed`; no `approved` step |
| OD-23 | Scope baseline | **New, decided** | P0 = Section 4.1; the P1 order is a suggestion |

### 13.2 Rationale for key decisions
- **Phone + OTP (OD-01, historical rationale; reversed 2026-12-22):** the original design used the norm for Iranian consumer apps, needed no email and avoided password storage; student status is not verified automatically and admin approval of sellers/in-dorm handover limit exposure. **Divergence:** on 2026-12-22 the user requested password-based accounts instead, so OD-01 is reversed: phone + self-created password (hashed with Django's hashers), signup/login/change-password, optional mock-only OTP phone verification, and an admin-issued one-time reset link (no SMS). Forgot-password self-service by SMS is not built. *Rejected historically:* university email, email + password, social login; the password part of that historical rejection no longer applies.
- **"My account" (2026-12-22):** every signed-in user has `/account/` showing only their own phone (owner only), editable display name, roles, Jalali join date, a change-password link and their own orders. Sellers additionally see application status/rejection reason, store details, product count, wallet link and payout-details status with masked national ID/IBAN; buyers see only orders and display name. Opening `/account/<other_id>/` is always 404; admins use admin pages; password hashes are never rendered; the private dorm/building stays hidden (PRV-01).
- **Light onboarding (OD-02):** identity checks apply exactly where real money leaves the platform. *Rejected:* full KYC at sign-up, automatic IBAN–ID inquiry (paid service; later), no verification.
- **Pay first (OD-08):** the buyer is committed before the seller invests effort; escrow makes refunds simple. *Mitigation:* seller dashboard countdown and quick "mark out of stock".
- **Escrow with manual payout (OD-04):** no dependence on split/payout APIs; refunds are trivial while funds are held. Live-mode legality is tracked in OD-14 and PV-09.
- **Fixed fee bearer, simpler cancellation, fewer payout states (OD-05, OD-10, OD-22):** each removes a branch from the state machine and tests without changing the demo story.

### 13.3 Still open (needed only to go live)
**OD-14: legal and tax owner of the platform and gateway account**
| Option | Pros | Cons |
|---|---|---|
| An individual student holds the gateway account | Fastest | Personal liability; may not qualify for e-Namad; limits on holding third-party funds (PV-09) |
| Registered business or student-association/university entity | Cleaner position for commission and escrow | Setup time and cost |
| Partner with an existing licensed marketplace or payment provider | Offloads compliance | Fees; less control |

Needed: advice on VAT/income treatment of commission and on holding seller funds in escrow.

**OD-15: dormitory regulations.** Which handover locations and goods are allowed? Is dorm administration approval needed? Record the answer and reflect it on the rules page and in the store instruction field.

---

## 14. Implementation Plan

Assumes about 12 weeks and 3–4 people; adjust milestones to your calendar. Build in **Demo Mode first**; the real gateway is a separate later phase.

| Weeks | Work | Gate |
|---|---|---|
| 1 | Skeleton, database, settings table with defaults, `PAYMENT_MODE=mock`, F-01 (OTP + Dev Inbox), F-02 (RBAC, Audit Log), responsive RTL shell | Login works for all three roles |
| 2–3 | F-03 seller application, F-04 categories and browse/search, F-05 store and products | Seeded catalog browsable |
| 3–4 | F-06 inventory reservation, F-07 cart | **T-02 passes** |
| 4–6 | F-08 checkout, F-09 adapter + mock gateway + verify + idempotency, F-10 jobs, F-14 ledger | **T-04, T-05, T-06, T-07, T-18, T-32, T-34 pass** |
| 7–8 | F-11 fulfilment, F-12 timeline, F-13 cancellation and refund, F-15 wallet and payouts | T-01, T-13..T-17, T-20..T-22, T-27, T-28 pass |
| 9 | F-16 reports, F-17 demo tooling and seed data; start P1 items in the order of Section 4.2 | T-23, T-36, T-37 pass |
| 10 | Demo hardening: rehearse 12.7 end to end, fix defects, backup and restore test | Script runs without manual DB edits |
| 11 | P1 work that fits; documentation; buffer | n/a |
| 12 | Final demo and handover | Demo readiness criterion (8.4) met |

**Dependency chain:** OTP login → seller application → store/product → stock reservation → cart/checkout → adapter + mock → payment + verify → ledger → fulfilment → wallet + payouts → reports. Live Mode adds the real adapter on top of Appendix A prerequisites.

---

## 15. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Scope creep back to the v0.3 feature set | Missed deadline | Treat Section 4.1 as the contract; P1 only after the week-9 gate |
| Concurrency bugs in reservation or payouts | Overselling, over-withdrawal | Atomic SQL + DB constraints from the start; run T-02 and T-21 in CI |
| Payment state bugs (duplicate, lost callbacks) | Wrong balances | Build the mock scenarios together with the payment code; ledger zero-sum check as an automated test |
| SQLite or similar chosen for convenience | Concurrency guarantees silently fail | Use PostgreSQL or MySQL from day one (NFR-04) |
| Persian/RTL and Jalali handling added late | UI rework | Decide in week 1 (NFR-01) |
| Demo environment fails on the day | Failed presentation | Seed and reset tooling; backup before demo; rehearse in week 10 |
| Graders or users expect real payments | Misaligned expectations | State clearly that verification logic is real and the bank is simulated (12.6) |
| Real-gateway legal limits (holding funds, e-Namad, tax) | Cannot launch commercially | Treat as post-project; Appendix A and OD-14 |

---

## Appendix A. Live-Mode Readiness (not needed for the demo)

> The demo and MVP **do not depend** on anything here. This is the checklist for turning on real money. Based on public sources searched on 29 Oct 2026 (Zarinpal documentation and secondary articles). Some official pages could not be accessed, so part of this comes from search summaries and older secondary sources, and it was **not re-verified in v0.4**. Treat nothing as final without written confirmation from the provider. Other gateways (Zibal, IDPay, Pay.ir, etc.) were not verified.

### A.1 What public documentation supports (Zarinpal example)
| Capability | Finding | Confidence |
|---|---|---|
| Standard flow | Request with `merchant_id`, amount (rials), `callback_url`, metadata → `authority` → redirect → verify | High |
| Floating split | `wages` array (IBAN, amount, description) divides each payment at payment time | High |
| Fee in response | `fee` and `fee_type`; fee payer selectable in the panel | High |
| Verification mode | Automatic or manual; in manual mode an unverified payment is returned | High |
| Reversal | Fee-free reversal within 30 minutes | High |
| Refund | Transaction ID, amount (minimum 20,000 rials), reason, method (`CARD` / `PAYA`); full or partial; status inquiry | High |
| Listings | Transaction and settlement lists with status filters | High |
| Next-day split / payout | Payout from panel balance to IBAN | Medium-high |

### A.2 Unverified items (confirm before going live)
| ID | Item | Why it matters |
|---|---|---|
| PV-01 | Exact `wages` rules (sum, minimums, maximum IBANs) | Only if split is adopted later |
| PV-02 | "Unverified transactions" path, verify deadline, callback behavior on connection loss | Reconciliation design |
| PV-03 | Payment-session timeout | Reservation TTL (BR-03) |
| PV-04 | Refund or reversal of a split transaction | Only if split is adopted later |
| PV-05 | Refund methods in practice, time to return funds, buyer IBAN need, cost | Refund policy, minimum order |
| PV-06 | Exact current tariff (sources conflict: 0.5% + 350 tomans capped at 12,000 tomans, or 1% capped at 3,000/4,000/6,000 tomans) | `G`, minimum order, profitability |
| PV-07 | Recipient-IBAN conditions for split/payout | Only if automated payouts are adopted |
| PV-08 | Payout timing, minimums, fees, holidays | Only if automated payouts are adopted |
| PV-09 | **May a marketplace merchant collect funds on behalf of third parties** under Shaparak/central-bank rules and the contract? Is a special merchant type needed? | **Risk of suspension; blocks the escrow model if "no"** |
| PV-10 | Sandbox availability and limits for a new merchant | Testing and the pilot |

### A.3 Prerequisites for obtaining a gateway (confirm with the provider)
| Prerequisite | Description |
|---|---|
| Website with complete information | Products, prices, contact and about pages, return/refund policy |
| **e-Namad** | Commonly required; documents include identity, a bank account in the applicant's name, domain ownership, a mobile number in the applicant's name; a business license may be needed. Takes weeks. |
| **Tax code / file** | Required under the store-terminals law and the taxpayer system; separate tax obligations (OD-14) |
| Owner identity verification | ID card photo, signed form with a face photo, scanned documents; about 24–48 h after upload (secondary source) |
| Settlement bank account | In the gateway owner's name |
| Intermediary gateway | May be offered first, showing the provider's logo, until e-Namad is obtained |

### A.4 Conclusions
1. Technically, the pay/verify/refund flow is documented and fits the Adapter.
2. Legal and operational feasibility for a student project hinges on **PV-09, OD-14 and the prerequisites**, not on code.
3. Split-at-payment and provider payout APIs are optional later replacements for manual payouts behind the same `PayoutRequest` states.
4. Before building the real adapter, run a 1–2 week spike whose output is the provider's written answers to the questions below plus one real small-value payment and refund.

### A.5 Questions to ask providers (2–3 companies)
1. May a marketplace merchant collect funds for several sellers? What contract or license? (PV-09)
2. What are the exact refund rules, methods, timing and cost? (PV-04, PV-05)
3. Full written tariff for payment, refund and payout, and who pays? (PV-06, PV-08)
4. Payment-session timeout, `authority` validity, callback behavior, and how to query unverified transactions? (PV-02, PV-03)
5. Sandbox environment and limits for a new merchant? (PV-10)
6. Documents needed for an individual student; is an intermediary gateway available until e-Namad? (A.3)
7. Suspension duration and unblock process; chargebacks and bank disputes.
8. Can split recipients be individuals, and must they register? (PV-07, only if split is considered)

### A.6 Sources reviewed
- Zarinpal documentation: https://www.zarinpal.com/docs/paymentGateway/ , https://www.zarinpal.com/docs/paymentGateway/connectToGateway , https://www.zarinpal.com/docs/paymentGateway/moreFeatures/setshare , https://www.zarinpal.com/docs/paymentGateway/moreFeatures/session-validation , https://www.zarinpal.com/docs/apiDocs/query/refund , https://www.zarinpal.com/docs/apiDocs/query/payout , https://www.zarinpal.com/docs/apiDocs/query/reconciles , plus SDK reversal and refund pages.
- Secondary sources (less definitive, possibly outdated): articles on split payment and tariffs, gateway comparisons, e-Namad and tax-code guides, reports on the store-terminals law and the taxpayer system.

---

## Appendix B. Glossary

| Term | Meaning |
|---|---|
| Escrow | The platform holds the buyer's payment until the order completes |
| Authority | The gateway's transaction identifier returned when a payment is created |
| Verify | Server-to-server call confirming a payment actually succeeded and for what amount |
| Idempotent | Safe to repeat: a second identical request has no additional effect |
| Reservation / TTL | Temporary stock hold at checkout and its time-to-live |
| SLA | Time limit for the seller to accept or reject a paid order |
| Reconciliation | Comparing our records with the gateway's and fixing differences |
| Ledger | Append-only record of every money movement; balances are sums of entries |
| Double-entry | Each ledger transaction's entries sum to zero |
| IBAN / Sheba | Iranian bank account identifier: `IR` + 24 digits |
| Rial / toman | 1 toman = 10 rials; stored in rials, displayed in tomans |
| bps | Basis points: 1% = 100 bps |
| PSP | Payment service provider / gateway |
| Mock Gateway | Built-in simulated gateway used in Demo Mode |
| e-Namad | Iranian electronic trust badge commonly required to obtain a gateway |

---

*End of document. v0.4 is ready for building the Demo Mode MVP. Before Live Mode, close OD-14 and OD-15 and confirm the PV items in Appendix A.*

---

## Addendum: UI redesign, opt-in room label and in-app notifications (2026-12-23)

Status: implemented on branch `feat/ui-redesign-notifications`. Every number and
result in this addendum comes from a check observed on 2026-12-23.

### Dated divergences / reversals

- **PRV-01 room exception (2026-12-23).** The existing private
  `seller_profile.dorm_building` field is unchanged and remains hidden from
  everyone except admins. A separate optional `store.public_room_label`
  (max 30 characters, Persian/Arabic digits normalized) and
  `store.show_public_room` consent flag (default **OFF**) were added. Only when
  consent is explicitly ON may the label appear on product cards, product
  detail, category/search store listings and the live orders feed. Turning
  consent OFF hides it immediately, including from the cached feed. Buyers'
  names, phones and rooms are never shown publicly; this label is the only
  explicit exception to PRV-01.
- **Ratings excluded (2026-12-23).** No rating/star system was built. Product
  cards and product detail show the real number of completed orders per store
  (hidden at 0, no stars), as decided.
- **F-20 notifications promoted (2026-12-23).** In-app notifications are now
  delivered (in-app only, no SMS). The list of event texts is centralised in
  `core/notification_messages.py`. Duplicates are blocked by PostgreSQL
  `UNIQUE(user_id, event_key)` plus `ON CONFLICT DO NOTHING`; the legacy
  payout-details insert keeps working with a NULL `event_key`. Reminder and
  75%-SLA-warning notifications are computed from the existing scheduler job
  (single scheduler process).
- **Pages decision (2026-12-23, Option A).** No public store page or new store
  URL was added. Store name, completed-order count and consent-gated room label
  are shown on existing product cards, product detail next to the store name,
  and category/search store listings. `/sell/store/` and `/account/` remain
  seller management/consent pages. Notifications live at `/notifications/`
  with mark-as-read and mark-all-read actions. All pages listed in Section 9.2
  plus login, signup, change password, admin reset, OTP verification, My account
  and notifications were restyled with `static/css/theme.css` (CSS variables,
  self-hosted Vazirmatn only, no external CDN/font/package).
- **Home pagination (2026-12-23).** The home page now renders one row of four
  active in-stock products first. The "نمایش بیشتر" button fetches
  `/products/more/?page=N` (HTML fragment, `X-Has-More`/`X-Next-Page` headers)
  without a page reload and disappears at the end; without JavaScript the same
  link works as `?page=N`.
- **Phase D admin notifications and optional Telegram ID (2026-12-24).** Active
  admins are notified in-app (once per event per admin) for five events:
  seller application submitted/reapplied, payout details submitted, payout
  requested, refund failed, and unknown payment callback (`admin.*` texts in
  `core/notification_messages.py`; messages contain no phone, amount, IBAN,
  legal name, room, or raw payment authority). An optional, owner-provided
  `telegram_id` column was added to `app_user` via
  `core/migrations/0008_user_telegram_id.py` (unmanaged pattern) and is visible
  only to the owner on `/account/` and to admins; it is never shown on public
  pages or to other buyers/sellers, can be cleared at any time, and is audited.
  A new admin-only page `/manage/users/<id>/` shows phone, optional Telegram
  ID, roles, status, store, application status and recent orders, and writes
  an `admin.user_contact_viewed` Audit Log row on every open.
- **Phase E order progress and seller sales history (2026-12-24).** Buyer order
  detail and seller order cards show a five-step progress bar (paid, waiting
  for seller, accepted, ready for handover, completed) with the current step
  highlighted, status-specific «حالا چه کار کنم؟» guidance, real remaining-time
  countdowns for the seller SLA deadline and pending-payment expiry (server
  fallback minutes plus `site.js` second-by-second update), and explicit
  styled cancelled/rejected/refund alerts. Order lists show coloured status
  badges; no order-state logic changed. A dedicated seller-only
  `/sell/sales/` page lists only the signed-in seller's own orders with Jalali
  date, product names/quantities, buyer display name only, amount, commission,
  net, status badge, status filter and 20-row pagination. Public rules, home
  hero and checkout wording now state that payment/refunds/payouts are
  mock-demo only with no real money transfer; the stale “features not active”
  and OTP wording was removed.

### Schema / unmanaged-table handling

- `core/migrations/0006_store_product_ui_fields.py` (Step 0) added store/product
  UI columns; `core/migrations/0007_notification_in_app_fields.py` adds
  `notification.event_key`, `message`, `link` and the unique index. Both use the
  existing `SeparateDatabaseAndState` + `ADD COLUMN IF NOT EXISTS` pattern for
  this project's unmanaged models (`managed = False`); `core/sql/schema.sql`
  carries the same columns/indexes. `Notification` remains unmanaged.
- `core/demo_reset.py` already includes the `notification` table in its table
  and delete lists so demo reset remains FK-safe. Concurrency test cleanup lists
  were extended with `notification` for the same reason.

### Reference files / honesty notes

- `docs/design/mockup.png` is **missing** from the repo; only
  `docs/design/mockup.jpeg` exists and was used. All three brand PNGs
  (`static/img/brand/logo.png`, `mascot.png`, `wordmark.png`) and
  `static/img/favicon.png` exist; all four are RGBA with transparent corners,
  zero opaque light border pixels, and no opaque white halo or fake checkerboard
  background. The header uses the full logo on desktop and the mascot on narrow
  phones (self-hosted Vazirmatn kept).
- Mockup claims that are **not true** for this system: the rating/star scores
  and the "۷٬۰۰۰ دانشجو" social-proof number are not built and were not
  implemented. The hero pill text "پرداخت امن آنلاین از طریق سایت" was kept as
  requested, but in this demo payment goes through the built-in **mock gateway**
  (`/mock-gateway/`) only; there is no real bank/PSP payment.
- The mockup's live-feed/sidebar content is represented from real completed
  orders; if there are no completed orders the live feed / best-sellers section
  stays empty/hidden rather than inventing activity.

### Verification recorded on 2026-12-23

- Focused feature tests: `catalog/tests_ui_features.py` (features 1–6) and
  `core/tests_notifications.py` (feature 7); full five checks and browser/smoke
  results are recorded in `PROGRESS.md` and `AUDIT.md`.

## Addendum: seller store settings, permanent soft delete, strict stock/price and reserved-stock note (2026-12-25, branch `feat/seller-store-settings`)

User-approved decisions implemented on this branch (no payment, ledger, refund,
wallet, reservation, order-state, authentication or URL changes):

### Store settings and visibility

- `/sell/store/` for an approved seller without a store shows the real
  «ایجاد فروشگاه» form (name, description, category, delivery instructions,
  delivery contact) directly after the first-visit room-consent pop-up; the
  form posts to the existing `/sell/store/` URL.
- Store name uniqueness: `store.name` has **no** unique constraint, so two
  different sellers may use the same store name. One seller account can still
  own only one store; a second store via the service raises `ServiceError`.
- Seller can deactivate and reactivate the store from `/sell/store/` with an
  inline confirmation. An inactive store and all its products are hidden from
  home, categories, search and product detail (buyers/anonymous get 404);
  cart and checkout mark the lines unavailable, and the server rejects checkout
  with `CheckoutError('یکی از اقلام دیگر در دسترس نیست؛ سبد را بررسی کنید.')`
  without creating an order. Paid orders placed before deactivation still go
  through accept → ready → received normally.

### Permanent soft delete

- Delete is a permanent soft delete: `Store.deleted_at` (`core/migrations/
  0009_store_deleted_at.py`, `core/sql/schema.sql`) and `status='deleted'`.
  There is no reactivation and the same account cannot create a new store.
- Deletion requires the signed-in seller, a POST with explicit
  `confirm=1` and a `typed_name` that matches the exact current store name;
  the server never relies on the client-side hidden field alone.
- Blockers (server-computed and listed on the page before the typed-name
  step): any order in `pending_payment`, `paid`, `accepted` or
  `ready_for_handover`; any `pending`/`failed` refund; any open (`requested`)
  payout request; a positive wallet available/pending balance; any active
  `StockReservation`.
- A short Persian explanation appears before the typed-name confirmation.
  On success the store is marked `deleted` and its products are deactivated in
  the same transaction so they disappear everywhere and leave no dangling
  active reservation. Orders, wallet, sales history and store data stay
  readable for the seller.
- Deleted store products are hidden from home/categories/search and 404 on
  product detail for non-owner/non-admin; creating/editing products and store
  edits are rejected with a read-only Persian message.

### Stock and price validation

- «موجودی فیزیکی» accepts only non-negative whole numbers. Empty values,
  decimals, negative values and mixed text (e.g. `5 بسته`) are rejected on the
  client and the server; Persian digits (`۸`) are accepted and normalized to
  Latin digits. The unit belongs in «واحد».
- «قیمت (ریال)» accepts only a positive whole number (Persian digits accepted).
- 422/422-style server validation and inline Persian messages; no silent
  coercion of partial numbers.

### Reserved stock note and error

- Product edit shows a reserved-stock note **only when** `stock_reserved > 0`,
  including the reserved number. Trying to set `stock_on_hand` below the
  reserved amount fails on the server with a Persian error that names the
  reserved number.

### Real-browser evidence

- `core/browser_checks.py`: store settings/product-form test, soft-delete +
  room-consent modal test and the two-account buyer → seller → admin journey
  (happy path, reject/refund, S4 unpaid, SLA timeout, deactivation midway).
  Desktop 1280×800 and phone ~390×844 screenshots are in
  `docs/design/screens/` and `docs/design/screens/journey/`. Manual steps are
  in `SANDBOX_WALKTHROUGH.md` section 11; results are in `PROGRESS.md` and
  `AUDIT.md`.
