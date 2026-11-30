# Dorm Marketplace Build Checklist

Nov 3, 2026 · @Bahar

This checklist turns PRD v0.4 into tickable work: the 17 P0 capabilities first, then P1, with four gates that stop you moving on while a core risk is still open.

## How to use this checklist

Tick an item only when it works end to end and its evidence exists: a database row, ledger row or log line, not just a screen. Feature IDs (F-xx), rules (BR-xx), acceptance criteria (AC-xx) and tests (T-xx) refer to PRD v0.4.

| Gate | When | You may continue when |
| --- | --- | --- |
| G1 Login | End of week 1 | All three roles sign in with OTP from the Dev Inbox |
| G2 Stock | Week 4 | T-02 passes 100 of 100 runs |
| G3 Payment | Week 6 | T-04, T-05, T-06, T-07, T-18, T-32, T-34 pass and every ledger transaction sums to zero |
| G4 Demo | Week 10 | Demo script runs end to end with no manual database edits |

No P1 work starts until G3 is passed and the week-9 items are done.

## Phase 0: setup (week 1)

- [ ] Team roles agreed: who owns payments and ledger, who owns catalog and UI, who owns jobs and tests
- [x] Repository, branching rule and CI that runs the tests on every push
- [x] PostgreSQL (or MySQL/InnoDB) running locally for everyone; no SQLite (NFR-04)
- [x] Migrations tool set up; first migration creates every table in PRD Section 11
- [x] DB constraints in place: `CHECK(0 <= stock_reserved <= stock_on_hand)`, `UNIQUE` on payment `authority`, payment `ref_id`, order `idempotency_key`, refund `idempotency_key`, payout `payout_ref`
- [x] Partial unique rule: one `paid` payment per order; one open payout request per seller
- [x] `SystemSetting` table seeded: commission 500 bps, buyer fee 0, min order 100,000, min payout 500,000, TTL 15 min, SLA 12 h, auto-complete 48 h
- [x] Settings read through one function so demo timers (3 min, 5 min, 5 min) can override live values
- [x] `PAYMENT_MODE` read from the environment only; default is `mock`; never stored in the database
- [x] Secrets and config from environment variables; `.env` ignored by git (NFR-09)
- [x] One scheduler process for background jobs (NFR-05)
- [x] Persian RTL layout shell, Jalali date helper, toman/rial formatter with digit grouping, Persian and Latin digit input (NFR-01)
- [x] Responsive base layout tested on a phone-width screen (NFR-02)
- [x] Structured logger that never prints OTPs, secrets or card data (NFR-06)
- [x] Seed script skeleton for the demo accounts and products (PRD 12.4)

## Auth, roles and Audit Log (F-01, F-02)

- [ ] Single sign-in screen: phone number, then 6-digit OTP; new numbers get a buyer account automatically
- [ ] Phone validation for Iranian mobile numbers; one phone = one account
- [ ] OTP stored hashed; valid 2 minutes; 5 wrong attempts invalidate it; resend only after 60 seconds
- [ ] Rate limits per phone and per IP
- [ ] Identical response for registered and unregistered numbers (no account enumeration, AC-01)
- [ ] Mock SMS adapter writes codes to the Dev Inbox page at `/dev/inbox` (mock mode only)
- [x] Sessions with expiry and server-side revocation; logout works (evidence 2026-11-28: `accounts/tests_flows.py` expiry/logout; `accounts/tests_sessions.py` self and admin revocation with audit reason)
- [x] CSRF protection on all state-changing requests (SEC-04)
- [x] Role model: buyer, seller, admin; every endpoint checks role on the server
- [ ] Ownership checks on orders, products, wallet, ledger and payouts (no IDOR, SEC-01) — products/seller pages are covered by T-23; orders/wallet/ledger/payouts are **BLOCKED BY Phase 3-8**
- [ ] Data-access layer enforces `seller_id = current user` for every seller query (SEC-12) — covered for existing catalog queries; later modules **BLOCKED BY Phase 3-8**
- [ ] Seller cannot buy from their own store (BR-10) — **BLOCKED BY Phase 3** end to end: no cart/checkout exists. The `check_not_own_store` helper exists and is unit-tested only.
- [x] Audit Log table, append-only, with actor, action, target, before/after, reason, IP, time
- [ ] Audit Log written for: role changes, seller approval, settings changes, payout actions, admin cancellations, security events — **PARTIAL**: seller approval, session revocation, OTP lockout and blocked login are written. Audit for **settings, payouts, refunds and forged callbacks is BLOCKED BY Phase 4-8** (those features do not exist); no fake rows are written.
- [ ] Every financial or admin action requires a reason — explicit `requires_reason=True` contract now exists in `core/audit.py` for the implemented admin/security actions; later financial actions are **BLOCKED BY Phase 4-8**
- [ ] Tests: T-37 (OTP rules), T-23 (seller isolation), AC-01 cases — T-37 and AC-01 role-matrix tests added 2026-11-28; AC-01 still lacks a security-event row for plain role mismatch (404 divergence recorded in PRD.md)

## Seller application, catalog, store and products (F-03 to F-05)

Decisions (2026-11-06): (1) Reapply after rejection allowed: update the single `seller_profile` row (user_id PK) back to `pending_review`, reset reviewer/reason, Audit Log keeps prior rejection reason in `before_state`; no new row/design change. (2) Dorm/building hidden from everyone except admins, including the seller; reapply re-enters it; “my application” shows status and rejection reason only. (3) `dorm_building` free text, trimmed + Persian/Arabic digits normalized, required, max 100 chars, escaped, never logged. (4) Application “activity category” chosen from active admin-managed categories; stored as the category name text in `seller_profile.activity_category` (text column unchanged). (5) Images: accept ≤5 MB and ≤25 MP (decompression-bomb guard), downscale to ≤1600 px longest side, re-encode to strip metadata; stored in gitignored `private_uploads/` outside static (path in settings). (6) Active product in an inactive store: its images are owner/admin only.

**Seller application**

- [x] "Start selling" form: store name, description, activity category, private dorm/building, terms accepted (acceptance date stored) (evidence 2026-11-06: `catalog.tests.SellerApplicationTests.test_apply_reapply_*`, `test_dorm_hidden_from_seller_pages`/PRV-01; `manage.py test --noinput` 30 OK)
- [x] Status `pending_review`; unapproved seller cannot create a store (AC-02) (evidence: `test_ac02_unapproved_cannot_create_store`; mutation: breaking approval/service gate is caught by AC-02+flow tests)
- [x] Admin page: list applications, approve, or reject with a mandatory reason (evidence: `test_reject_requires_reason_and_audit`; mutation: removed reason enforcement → test failed, reverted)
- [x] Approval and rejection written to the Audit Log (evidence: `test_reject_requires_reason_and_audit` checks `audit_log` reason/action)
- [x] Dorm/building visible to admins only (PRV-01) (evidence: `test_dorm_hidden_from_seller_pages` asserts admin page contains dorm, seller status/apply/public pages do not)

**Categories and browsing**

- [x] Admin manages flat category list (name, active, order) (evidence: admin category routes/views in `catalog.views.admin_categories`/edit; covered by implementation + full suite green)
- [x] Homepage: search box, categories, newest products (evidence: `catalog.views.home` + `templates/catalog/home.html`; `BrowsingTests`/suite green)
- [x] Category page lists stores with at least one active in-stock product (evidence: `test_category_store_filtering`)
- [x] Inactive or empty categories hidden (evidence: `test_hidden_empty_categories`)
- [x] Search by product and store name; active items only; "no results" message (evidence: `test_search_rules` incl. normalized Arabic/Persian+digits, wildcards literal, active/in-stock only, `نتیجه‌ای یافت نشد`)
- [x] Product detail: up to 3 images, price, stock label (in stock, limited under 5, out of stock), quantity (evidence: `test_stock_labels`, `test_max_3_images`); add-to-cart control rendered disabled with "سبد خرید در بخش بعدی" (evidence: `test_product_detail_cart_disabled`) — **cart action intentionally left for F-06/F-07**

**Store and products**

- [x] One store per seller: name, description, category, delivery instructions, optional delivery contact (evidence: `test_one_store_per_seller` incl. DB unique/constraint path); store image not in schema/implemented
- [x] Product form: name, category, description, price (integer rials above 0), stock, active flag (evidence: `test_price_validation`, product create/edit tests)
- [x] Image upload with type and size limits, content check, safe file names, stored outside the web root (SEC-05, NFR-10) (evidence: `ImageTests.test_reject_bad_images` text-as-jpg/SVG/oversized/huge-dim + traversal/random + `PRIVATE_UPLOADS_ROOT` outside static; mutation: removed content checks → test failed, reverted)
- [x] Seller sees stock on hand and reserved separately (evidence: `templates/catalog/seller_products.html`/seller product views show both; `StoreProductTests`)
- [x] Seller cannot set stock on hand below reserved (AC-03) (evidence: `test_ac03_stock_floor` form+DB `stock_bounds`; mutation: removed service floor → DB constraint path caught by test)
- [ ] Price change affects only later orders (blocked: depends on `order_item` snapshots in orders section; no `order_item` in this scope)
- [x] Every stock edit writes a `StockMovement` (BR-09) (evidence: `test_stock_movement_atomic` create+edit delta; failed floor edit writes no movement)

## Inventory reservation and cart (F-06, F-07)

**Reservation**

- [ ] Single atomic statement: `UPDATE product SET stock_reserved = stock_reserved + :q WHERE id = :id AND stock_on_hand - stock_reserved >= :q`; zero rows means failure
- [ ] No read-then-write stock check anywhere in application code
- [ ] All order lines reserved in one transaction, in fixed product-ID order; one failure rolls back everything
- [ ] `StockReservation` rows with status `active`, `committed`, `released`, `expired` and `expires_at`
- [ ] Commit on payment `paid`: on hand and reserved both decrease
- [ ] Release is idempotent and happens exactly once (BR-05)
- [ ] Automatic stock return on rejection or cancellation before `ready_for_handover`
- [ ] Out-of-stock products cannot be added or ordered
- [ ] **Gate G2:** T-02 passes 100 of 100 runs; T-03 (expiry) passes

**Cart**

- [ ] Server-side cart, one store only
- [ ] Adding from another store asks "replace current cart?" and never creates a two-store cart (AC-04)
- [ ] Price and stock rechecked on every cart display; price change shown before continuing
- [ ] Cart holds no stock (BR-02)
- [ ] Price breakdown shown in the cart: subtotal, service fee (only if above 0), total

## Checkout, gateway adapter, mock gateway and payment verify (F-08, F-09)

**Checkout**

- [ ] Checkout page: price breakdown, cancellation and refund rules summary, delivery note field, pay button locked after click
- [ ] Server validates store and product active, current price, minimum order amount (BR-11)
- [ ] Client sends an `idempotency_key`; the same key twice creates one order and one reservation (AC-04)
- [ ] Order snapshots `P, b, B, A, r, C, S` and each line's name and unit price (BR-07, BR-26)
- [ ] Amount always computed on the server; client amounts ignored (BR-17)
- [ ] Commission math uses integer rials, bps, round half up `(x*y + 5000) // 10000`, `S = P - C`; invariant `A = S + C + B` enforced
- [ ] Stored amounts equal displayed amounts equal amount sent to the adapter (AC-04)

**Adapter**

- [ ] `PaymentGateway` interface with `createPayment`, `verify`, `inquire`, `refund`; app code talks only to this interface (BR-24)
- [ ] App stores only `authority`, `ref_id`, amount, fee, status, timestamps
- [ ] Adapter chosen by `PAYMENT_MODE`

**Mock gateway (mock mode only, 404 otherwise)**

- [ ] Own table of mock transactions, separate from the app's tables
- [ ] Endpoints: request, pay page, verify, inquire, refund
- [ ] `verify` succeeds only if the mock transaction is paid and the amount matches; before payment returns `not_paid`; second call returns `already_verified`; an authority can be paid once
- [ ] Mock fee `min(round(amount * 1%), 60,000)`
- [ ] Pay page has buttons and a scenario selector, no card fields
- [ ] Scenarios built: S1 success, S2 decline, S3 cancel, S4 abandoned, S5 lost callback, S6 duplicate callback, S10 forged callback, S12 refund modes

**Verify and idempotency**

- [ ] Callback looks up by `authority` only and trusts no query parameter; rate limited; discloses nothing
- [ ] Verify server-to-server; `paid` needs success, amount match and authority belonging to this order
- [ ] Verify reads the payment under `SELECT ... FOR UPDATE`; already `paid` returns the stored result with no side effects
- [ ] All effects of `paid` in one transaction: statuses, reservation commit, ledger entries, Audit Log
- [ ] Result page reads the database, never the URL; shows successful, failed with retry, or under review
- [ ] Unknown or foreign `authority` rejected with a security event
- [ ] Gateway unavailable at checkout: reservation released, order cancelled, clear message
- [ ] Tests: T-04, T-05, T-06, T-34, AC-05

## Background jobs and double-entry ledger (F-10, F-14)

**Jobs** (live / demo interval)

- [ ] Reservation expiry, 1 min / 15 s: expire past TTL, cancel the order, release stock
- [ ] Payment reconciliation, 5 min / 30 s: `inquire` for `initiated`, `verifying`, `unknown` payments older than X minutes; same `paid` path on success
- [ ] Admin alert when a payment stays `unknown` longer than Y hours
- [ ] Seller SLA and auto-complete, 1 min / 15 s: cancel and refund overdue `awaiting_seller`; complete overdue `ready_for_handover`
- [ ] Every job is safe to run twice and concurrently
- [ ] Payments in `unknown` show "payment under review" to the buyer (BR-20)
- [ ] Tests: T-03, T-07, T-14, T-27, T-32

**Ledger**

- [ ] `LedgerTransaction` and `LedgerEntry` tables; entries immutable, no update or delete path (BR-29)
- [ ] Each transaction written in the same DB transaction as its state change
- [ ] Sum of entries per transaction is zero, checked in code and by automated test
- [ ] Accounts: `gateway_cash`, `gateway_fee_expense`, `seller_pending`, `seller_available`, `seller_payout_hold`, `platform_fees_pending`, `platform_fees_earned`, `platform_adjustments`
- [ ] Event postings: paid, completed, payout requested, payout paid, payout rejected, payout returned, refund before completion, admin adjustment
- [ ] Every seller entry carries `seller_id`
- [ ] Wallet transactions exposed as a view over the ledger, not an editable table
- [ ] Corrections only by compensating entries with a reason
- [ ] Automated check: per seller, pending + available + hold equals the sum of that seller's entries
- [ ] Tests: T-18 (20 boundary amounts, with and without buyer fee), AC-08
- [ ] **Gate G3:** T-04, T-05, T-06, T-07, T-18, T-32, T-34 pass

## Fulfilment, delivery info and order timeline (F-11, F-12)

- [ ] State machine enforced on the server; any transition outside the PRD table returns 409, changes nothing and is logged (BR-12)
- [ ] `OrderStatusHistory` row for every transition: actor, time, reason
- [ ] Consistency of the three status axes holds after every transition (PRD 5.2 table)
- [ ] Seller dashboard lists only paid orders of their store, with SLA countdown (BR-13)
- [ ] Seller accepts within SLA; rejects only with a mandatory reason
- [ ] Seller marks `ready_for_handover`
- [ ] Delivery instructions and optional contact visible only to that order's buyer from `accepted` (AC-06, BR-44)
- [ ] Buyer note (room, time) visible only to that order's seller
- [ ] Buyer taps Received: order `completed`, time recorded, settlement `held` to `credited`
- [ ] Auto-complete after 48 h (demo 5 min) through the job, exactly once
- [ ] Buyer order list and detail with timeline and payment, refund and settlement status
- [ ] Tests: T-01, T-14, T-20, T-27, AC-06

## Cancellation and full refunds (F-13)

- [ ] Cancellation rule table implemented exactly as PRD 7.5: free for the buyer before payment and in `awaiting_seller`; seller or admin only after `accepted`; none in `ready_for_handover` or `completed`
- [ ] Buyer cannot cancel directly after `accepted`; the page tells them to ask the seller using the delivery contact
- [ ] Seller rejection and SLA expiry trigger a full refund
- [ ] Admin can cancel any non-terminal order with a mandatory reason
- [ ] `Refund` row with unique `idempotency_key` (order id + type); a second request creates no second row (T-17)
- [ ] Status flow `refund_pending` to `refunded` or `refund_failed`; `refunded` set only from the adapter's confirmation or inquiry (BR-37)
- [ ] Delayed refund mode works: `refund_pending` then `refunded` after about 60 s
- [ ] Failed refund lands in the admin queue and the buyer sees a clear message, never "refund done" (T-16)
- [ ] Refund before completion posts: cash out `A`, seller pending down by `S`, pending fees reversed; gateway fee expense stays
- [ ] Stock returned automatically when the order was cancelled before `ready_for_handover`
- [ ] No commission earned on cancelled or refunded orders (BR-39)
- [ ] Notice at checkout that the gateway fee is not refunded
- [ ] Tests: T-13, T-14, T-15, T-16, T-17, AC-07

## Seller wallet and payouts (F-15)

**Wallet**

- [ ] Wallet page shows pending, available, payout hold and lifetime paid out, all derived from ledger entries
- [ ] Payment credits pending only; completion moves pending to available exactly once (AC-09)
- [ ] Cancelled or rejected order before completion reduces pending by `S`; available unchanged
- [ ] Seller sees commission and net per order (US-S05)

**Payout request**

- [ ] Preconditions checked: seller approved, amount at least 500,000 rials, amount no more than available, no other open request
- [ ] First payout form: full legal name, national ID, IBAN
- [ ] IBAN validation: `IR` plus 24 digits with valid check digits
- [ ] National ID and IBAN encrypted at rest and masked in the UI (PRV-03)
- [ ] Admin approves identity and IBAN before the first payout; payout without approval is rejected with a clear message (T-28)
- [ ] IBAN change needs re-approval and is blocked while a request is open; Audit Log entry
- [ ] Request moves `X` from available to payout hold atomically; double click creates one request (T-21)

**Admin processing**

- [ ] Payout queue with seller, amount, approval state and wallet totals per seller
- [ ] Reject with reason: `X` returns to available
- [ ] Mark paid: records bank reference and date; demo button generates `DEMO-<id>`
- [ ] Mark paid is row-locked and idempotent; second click changes nothing (T-22)
- [ ] Mark failed (bank return): `X` returns to available with a note
- [ ] Unique `payout_ref` per request
- [ ] Every payout action in the Audit Log
- [ ] Tests: T-01, T-20, T-21, T-22, T-28, AC-09

## Reports and demo tooling (F-16, F-17)

**Reports**

- [ ] Seller: orders list with status, `P`, `C`, `S`
- [ ] Seller: wallet summary and payout requests with status and bank reference
- [ ] Seller report totals equal ledger totals for that `seller_id`; tampering with `seller_id` returns only own data (AC-10)
- [ ] Admin dashboard: completed sales volume, earned commission and fees, pending fees, gateway fees, net revenue, refunds, escrow balance
- [ ] Admin queues: unknown payments, `refund_failed`, payout requests; per-seller balances
- [ ] Audit Log search and filter
- [ ] Admin orders and payments page shows the three status axes and event history

**Demo tooling (mock mode only)**

- [ ] Demo Controls page: default scenario, run jobs now, timer overrides, reset demo data, link to Dev Inbox
- [ ] Buttons for forged callback (S10) and amount tamper toggle
- [ ] `MOCK_REFUND_MODE` switch: success, delayed, fail
- [ ] Seed data: admin 0900 000 0000, buyers 0001 to 0003, sellers 0011 (Glow Room), 0012 (Midnight Bites), 0013 (pending)
- [ ] Categories: Cosmetics, Food, Clothing, Handmade
- [ ] About 8 products including "Last Item Demo" with stock 1, one out of stock, one inactive
- [ ] Seller 0011 starts with available balance above the minimum payout
- [ ] Demo timers: TTL 3 min, SLA 5 min, auto-complete 5 min, jobs every 15 s, reconciliation every 30 s
- [ ] Reset restores seed data in one click
- [ ] T-36: with `PAYMENT_MODE=live`, mock URLs, Demo Controls and Dev Inbox return 404

## Cross-cutting: security, privacy and non-functional requirements

**Security**

- [ ] Input validation, output encoding (XSS), parameterized queries only (SEC-04)
- [x] HTTPS and HSTS outside local development (SEC-06) — evidence 2026-11-30: `config/settings.py` sets `SECURE_SSL_REDIRECT`, one-year HSTS (with subdomains/preload) and secure session/CSRF cookies when `DEBUG` is off; `core/tests_security.py` checks both production and development values.
- [ ] Callback endpoint rate limited and discloses nothing (SEC-07) — **BLOCKED BY Phase 4**: no callback endpoint exists yet.
- [ ] Mock endpoints exist only when `PAYMENT_MODE=mock` (SEC-07) — **PARTIAL**: the Dev Inbox route is registered only when `DEV_INBOX_ENABLED` is on (default: mock only), and `core/startup.py` refuses to start in live mode with mock switches or demo overrides. Payment mock endpoints are **BLOCKED BY Phase 4**.
- [ ] Idempotency through unique keys and DB constraints on every financial operation (SEC-08)
- [ ] Audit Log cannot be edited or deleted from the app (SEC-09)
- [ ] Alerts logged for repeated failed payments, frequent IBAN changes, many refunds (SEC-11) — **BLOCKED BY Phase 4-8**: those events do not exist yet.
- [ ] At least two admin accounts planned for live mode (SEC-09)

**Privacy**

- [ ] Phone numbers, rooms and identity never on public pages (PRV-01)
- [ ] Delivery info only to the order's parties from `accepted` (PRV-02) — **BLOCKED BY Phase 6**: no orders exist yet.
- [ ] Seller reports show only the buyer's display name (PRV-04) — **BLOCKED BY Phase 9**: no seller reports exist yet.
- [x] Rules page and plain-language notice of data collected (PRV-06, BR-41) — evidence 2026-11-30: `/rules/` renders `templates/rules.html` with the data notice, cancellation/refund table and delivery/privacy text; linked from the footer in `templates/base.html`; `core/tests_rules.py` checks it.

**Non-functional**

- [ ] Persian RTL on every screen; Jalali dates; times stored in UTC, shown in Asia/Tehran (NFR-01)
- [ ] Works on phone width in current Chrome, Safari, Firefox (NFR-02)
- [ ] Keyboard-operable checkout and payment-result pages, labels and contrast (NFR-08) — **PARTIAL** 2026-11-30: skip link, visible `:focus-visible` outline, labels on hand-written inputs, `aria-live` messages, `role="alert"` errors and `scope="col"` table headers are in place. Checkout and payment-result pages are **BLOCKED BY Phase 3/4**, and a real keyboard/screen-reader/contrast-tool pass has not been done.
- [x] Backup taken before each demo and restore tested once (NFR-07) — evidence 2026-11-30: `scripts/backup_db.ps1` and `scripts/restore_db.ps1`; `scripts/test_restore.ps1` actually ran a dump, restored it into `dorm_marketplace_restore_test`, compared 39 tables and 8 `system_setting` rows, then dropped the scratch database.
- [x] Logs contain no OTPs, secrets or card data (NFR-06) — evidence 2026-11-30: every logging call was reviewed; the two calls that could include a database error now log only a masked phone and the exception class, so a PostgreSQL `DETAIL` row cannot leak the OTP. `core/tests_logging.py` forces a failure containing a phone and code and asserts neither appears in the log.

## P0 test gate

Evidence for each test is a database, ledger or log record, not only a screen.

- [ ] T-01 Full purchase, from OTP login to admin marking the payout paid
- [ ] T-02 Concurrent last-unit purchase, 100 scripted runs — **BLOCKED BY Phase 3**: there is no cart/reservation code to race, so a stock-floor concurrency test would not be reliable yet.
- [ ] T-03 Reservation expiry
- [ ] T-04 Failed payment then retry
- [ ] T-05 Same callback sent 5 times
- [ ] T-06 Forged callback
- [ ] T-07 User never returns; job sets `awaiting_seller`
- [ ] T-13 Seller rejection
- [ ] T-14 Seller SLA expiry
- [ ] T-15 Buyer cancel at each stage
- [ ] T-16 Failed refund
- [ ] T-17 Duplicate refund request
- [ ] T-18 Commission math on 20 boundary amounts, ledger sums to zero
- [ ] T-20 Wallet release by Received and by auto-complete
- [ ] T-21 Payout request: double click, over limit, second open request
- [ ] T-22 Admin payout: mark paid twice, reject, bank return
- [ ] T-23 Seller A cannot read seller B's data on any endpoint
- [ ] T-27 Auto-complete
- [ ] T-28 Payout without approved IBAN; IBAN change while a request is open
- [ ] T-32 Lost callback recovered by the reconciliation job
- [ ] T-34 Decline, cancel and abandon scenarios
- [ ] T-36 Live-mode lockout returns 404 on mock URLs — **PARTIAL** 2026-11-30: the Dev Inbox route is not registered in live mode and the startup guard refuses live+mock; the full test needs the Phase 4 mock payment URLs.
- [ ] T-37 OTP rules and identical responses
- [ ] AC-01 to AC-10 and AC-12 pass for all P0 items

## Demo rehearsal and definition of done

**Rehearse the script (PRD 12.7), at least twice end to end**

- [ ] 1 Seller login via Dev Inbox; approve seller 0013 as admin
- [ ] 2 Buyer browses, adds to cart, shows the price breakdown
- [ ] 3 Pay with S1; show `awaiting_seller`, wallet pending, ledger rows
- [ ] 4 Accept, ready, delivery info, Received; wallet available; fees earned on dashboard
- [ ] 5 Payout: identity and IBAN, admin approval, request, mark paid, reference visible
- [ ] 6 S2 then retry; S3; S4 and wait 3 minutes for release
- [ ] 7 S5 lost callback, "under review", run jobs now, paid
- [ ] 8 S6 duplicate callback and S10 forged callback
- [ ] 9 Two browsers buy "Last Item Demo"; one succeeds
- [ ] 10 Seller rejects a paid order; refund; then `MOCK_REFUND_MODE=fail` shows `refund_failed` in the admin queue
- [ ] 11 Reports: seller wallet and admin dashboard escrow figures

**Before the day**

- [x] Database backup taken and restore tested — evidence 2026-11-30: `scripts/test_restore.ps1` passed with 39 tables and 8 `system_setting` rows restored into a scratch database.
- [ ] Reset demo data works from Demo Controls
- [ ] Second laptop or device tried for the two-browser step
- [ ] Everyone on the team can explain which parts are real (verification, ledger, escrow) and which are simulated (card entry, SMS, bank transfer)

**Done means**

- [ ] All P0 tests and acceptance criteria pass with recorded evidence
- [ ] **Gate G4:** script runs with no manual database edits
- [ ] PRD and code agree; any change made while building is written back into the PRD

## P1 backlog and post-project items

**P1, in suggested order** (only after gate G3 and the week-9 items)

- [ ] F-20 In-app notifications: new paid order, status changes, SLA warning at 75%
- [ ] F-21 Disputes while `ready_for_handover`, admin decision (T-26)
- [ ] F-22 Admin settings UI with change history (T-19, T-38, AC-11)
- [ ] F-23 Sorting and "in stock only" filter
- [ ] F-24 Late-payment re-reserve and surplus payment handling (T-10, T-11, T-12)
- [ ] F-25 Transaction history pages for buyer, seller and admin
- [ ] F-26 Daily reconciliation report, Invariant Checker, data-health page (T-24, T-25)
- [ ] F-27 CSV export for seller reports
- [ ] F-28 Admin deactivation of stores and products (T-29)
- [ ] Extra mock scenarios S7, S8, S9, S11 (T-08, T-09, T-33)
- [ ] Load test with 50 concurrent checkouts (T-30)

**Post-project, only if you go live**

- [ ] OD-14 Legal and tax owner decided with an accountant or lawyer
- [ ] OD-15 Dormitory rules and handover locations confirmed
- [ ] Written answers from 2 or 3 providers to PV-01 to PV-10, especially PV-09 on holding funds
- [ ] e-Namad, tax code, owner identity verification, settlement bank account
- [ ] Real adapter in sandbox first; mock kept for tests only
- [ ] Real SMS provider; live timers restored
- [ ] Minimum order and commission rechecked against the real tariff
- [ ] Pilot T-31: one real payment, one refund, one payout, all matched across gateway panel, ledger and bank
