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

**Gate status on 2026-12-17 (re-verified, supersedes the 2026-12-16 note):** **G1, G2 and G3 are met.** G1 was verified for all three roles through the real OTP flow on 2026-12-02. G2 was met on 2026-12-03 because T-02 passed **100/100** runs on PostgreSQL, T-03 (expiry) passed (`inventory/tests_expiry.py`), and AC-03's exact 3-unit/two-buyer race passed **20/20** (`inventory/tests_concurrency.py`); both printed the same results in the 2026-12-16 Phase 7 verification run. Phase 3's inventory and cart work is complete on `feat/phase3-inventory-cart`. Phase 4's checkout, mock gateway, adapter and callback/verify code is committed through step 7 (`d2aa3aa..6338dad`); **the PRD-named tests were added on 2026-12-13**. Phase 5 (`feat/phase5-jobs-ledger`) adds the double-entry ledger, the paid-event posting and the first two jobs with real services. Phase 6 (`feat/phase6-fulfilment`, tip `7337938`) adds the full PRD 5.2 state machine, history, completion posting, seller dashboard, delivery info/timeline and the SLA/auto-complete jobs, so **G3 is met** (T-04 incl. its ledger half, T-05, T-06, T-07, T-18, T-32, T-34 incl. S4 TTL release; every ledger transaction sums to zero). Phase 7 (`feat/phase7-refunds`, tip `e9f1d89`) added cancellation rules, the full-refund service and ledger posting, the admin refund_failed queue, buyer refund status and the `poll_refunds` job. Phase 8 (`feat/phase8-wallet-payouts`) adds the wallet page, encrypted payout details/approval, payout request/hold, admin payout queue and mark-paid/reject/bank-return, admin-adjustment service only, and real-order seed; the suite is **347 tests** in both runners (verified 2026-12-17; T-02 100/100, AC-03 20/20). **G4 is not met** and needs Phase 9 reports/demo tooling and the actual end-to-end rehearsal.

No P1 work starts until G3 is passed and the week-9 items are done.

## Phase 0: setup (week 1)

*Re-checked 2026-12-02 against the code, a fresh test run and a fresh database.*

- [ ] Team roles agreed: who owns payments and ledger, who owns catalog and UI, who owns jobs and tests — **not blocked by a phase**; it needs a human decision. Re-checked 2026-12-02: `TEAM.md` still lists all three areas as `unassigned`.
- [ ] Repository, branching rule and CI that runs the tests on every push — **re-checked 2026-12-02: not true as written, so unticked.** The repository and `.github/workflows/ci.yml` exist, but the workflow only triggers on pushes/PRs **to `main`** (not to every branch), this repository **has no remote at all**, therefore CI has **never run**, and **no pull request has ever been opened**. `BRANCHING.md` exists but has never been followed.
- [x] PostgreSQL (or MySQL/InnoDB) running locally for everyone; no SQLite (NFR-04) — evidence 2026-12-02: `config/settings.py:68-75` uses the `postgresql` engine; `.env` (gitignored) points at `dorm_marketplace`; `psql` 18.6 answered on `localhost:5432`.
- [x] Migrations tool set up; first migration creates every table in PRD Section 11 — evidence 2026-12-02: `core/migrations/0001_initial.py` contains **29 `CREATE TABLE`** statements; a brand-new database migrated cleanly (`core.0001`, `core.0002`, `catalog.0001`, `sessions.0001`).
- [x] DB constraints in place: `CHECK(0 <= stock_reserved <= stock_on_hand)`, `UNIQUE` on payment `authority`, payment `ref_id`, order `idempotency_key`, refund `idempotency_key`, payout `payout_ref` — evidence 2026-12-02: `scripts\check_db_guards.sql` run live printed the `stock_bounds` definition and proved a bad stock update is rejected (transaction rolled back).
- [x] Partial unique rule: one `paid` payment per order; one open payout request per seller — evidence 2026-12-02: the same script printed `one_paid_payment_per_order`; `one_open_payout_per_seller` is in `core/migrations/0001_initial.py`.
- [x] `SystemSetting` table seeded: commission 500 bps, buyer fee 0, min order 100,000, min payout 500,000, TTL 15 min, SLA 12 h, auto-complete 48 h — evidence 2026-12-02: `SELECT count(*) FROM system_setting` = **8**.
- [x] Settings read through one function so demo timers (3 min, 5 min, 5 min) can override live values — evidence: `core/settings_reader.py::get_system_setting` applies `DEMO_*` env overrides; `get_payment_mode()` reads the env only.
- [x] `PAYMENT_MODE` read from the environment only; default is `mock`; never stored in the database — evidence: `config/settings.py:115` (`os.getenv`), `settings_reader.get_payment_mode()`.
- [x] Secrets and config from environment variables; `.env` ignored by git (NFR-09) — evidence 2026-12-02: `.gitignore` contains `.env`; `.env.example` documents every variable; `git log --all` never tracked `.env`.
- [x] One scheduler process for background jobs (NFR-05) — `core/management/commands/run_scheduler.py` runs one `BlockingScheduler` and registers five real jobs: `expire_reservations`, `reconcile_payments`, `enforce_seller_sla`, `auto_complete_orders`, `poll_refunds`. **Live demo-mode run 2026-12-16 (~32 s):** APScheduler added all five jobs and logged `poll_refunds` executing successfully at 15 s with `refund_poll_run started=0 finished=0` (the earlier four-job run was 2026-12-15).
- [x] Persian RTL layout shell, Jalali date helper, toman/rial formatter with digit grouping, Persian and Latin digit input (NFR-01) — evidence 2026-12-02: `templates/base.html` has `lang="fa" dir="rtl"`; `core/templatetags/persian_tags.py` exposes `jalali` / `toman` / `rials`, used in home, search, product detail, seller product and admin templates; `normalize_digits` is used in `accounts/validators.py`, `catalog/search.py` and `catalog/views.py`; Vazirmatn is self-hosted in `static/fonts/`.
- [ ] Responsive base layout tested on a phone-width screen (NFR-02) — **unticked 2026-12-02: the CSS exists but was never tested on a phone-width screen.** `base.html` and the catalog templates contain `@media (max-width: 600px)` rules and `catalog/tests.py::test_phone_layout_markers` asserts that text exists — that is a marker check, **not** a browser check. No Playwright/Selenium is installed, so nothing was verified in a real browser. **Not blocked by a phase**; it needs a real-browser pass.
- [x] Structured logger that never prints OTPs, secrets or card data (NFR-06) — evidence 2026-12-02: `core/logging_filters.py` writes one JSON object per line with a `request_id`, redacts 11-digit phones, 16-digit card numbers and `otp/code/passcode = <digits>`, and redacts exception text; `core/tests_logging.py` (8 tests) forces a failure containing a phone and code and asserts neither reaches the log.
- [x] Seed script skeleton for the demo accounts and products (PRD 12.4) — evidence 2026-12-02: `core/management/commands/seed_demo.py` is fully implemented (not a skeleton): on a brand-new database it created `users=8 categories=4 seller_profiles=3 stores=2 products=8`, a second run created nothing (idempotent), and it refuses to run unless `PAYMENT_MODE=mock`; `core/tests_seed.py` covers it.

## Auth, roles and Audit Log (F-01, F-02)

*Re-checked 2026-12-02: `accounts/tests_flows.py` (14), `accounts/tests_sessions.py` (6), `accounts/tests_auth.py` (4), `accounts/tests_isolation.py` (3) and `accounts/test_login_e2e.py` (1) all pass.*

- [x] Single sign-in screen: phone number, then 6-digit OTP; new numbers get a buyer account automatically — evidence 2026-12-02: `accounts/tests_flows.py::test_end_to_end_otp_login_creates_a_buyer` and `accounts/test_login_e2e.py` walk the real `/accounts/otp/request/` → `/dev/inbox/` → `/accounts/otp/verify/` flow.
- [x] Phone validation for Iranian mobile numbers; one phone = one account — evidence: `accounts/validators.py`, the `phone_format` CHECK and `app_user.phone UNIQUE`; `accounts/tests_auth.py::test_*phone*`.
- [x] OTP stored hashed; valid 2 minutes; 5 wrong attempts invalidate it; resend only after 60 seconds — evidence 2026-12-02: `accounts/tests_flows.py::test_expired_otp_is_rejected`, `test_five_wrong_attempts_invalidate_the_code`, `test_resend_cooldown_is_enforced`; hashing in `accounts/otp.py` (HMAC-SHA256).
- [x] Rate limits per phone and per IP — evidence: `accounts/tests_flows.py::test_per_ip_limit_blocks_the_eleventh_request`; counters in `accounts/otp.py` over the `otp_rate_counter` table.
- [x] Identical response for registered and unregistered numbers (no account enumeration, AC-01) — evidence: `accounts/tests_flows.py::test_registered_and_unregistered_numbers_get_the_same_response`.
- [x] Mock SMS adapter writes codes to the Dev Inbox page at `/dev/inbox` (mock mode only) — evidence 2026-12-02: `config/urls.py` registers `/dev/inbox/` only when `DEV_INBOX_ENABLED` is on (default: mock only), so live mode is a plain 404; `accounts/tests_auth.py` covers mock/live.
- [x] Sessions with expiry and server-side revocation; logout works (evidence 2026-11-28: `accounts/tests_flows.py` expiry/logout; `accounts/tests_sessions.py` self and admin revocation with audit reason)
- [x] CSRF protection on all state-changing requests (SEC-04)
- [x] Role model: buyer, seller, admin; every endpoint checks role on the server
- [x] Ownership checks on orders, products, wallet, ledger and payouts (no IDOR, SEC-01) — products/seller pages and all Phase 6 order endpoints are covered by T-23 (`orders/tests_fulfilment.py::EndpointIsolationTests`); Phase 7 refund/cancel ownership and admin-queue isolation by `refunds/tests_flow.py::Phase7EndpointIsolationTests`; Phase 8 wallet/ledger/payout isolation by `wallet/tests_views.py::WalletIsolationAndVisibilityTests` (seller A sees only own page rows, seller B query-param attempt still only own data, wrong roles get 404 on seller and admin payout pages/actions with no state change) and `wallet/tests.py::WalletDerivationMultiTransactionTests::test_seller_read_helpers_return_only_that_sellers_rows`
- [x] Data-access layer enforces `seller_id = current user` for every seller query (SEC-12) — catalog/order/cart queries filter by the logged-in seller; Phase 8 seller reads require an explicit `seller_id` and raise without it (`wallet/tests.py::ValidationAndCryptoTests::test_mandatory_seller_id_filter_in_data_access_layer`) and return only that seller's rows (`WalletDerivationMultiTransactionTests::test_seller_read_helpers_return_only_that_sellers_rows`); seller views derive the id from `request.user.id` and ignore posted/query parameters (`WalletIsolationAndVisibilityTests`)
- [x] Seller cannot buy from their own store (BR-10) - evidence 2026-12-10 (step 5): enforced twice on the server — `cart/services.py::add_to_cart` refuses own-store products (`cart/tests.py::test_seller_cannot_buy_from_own_store`) and `orders/checkout.py::_validate_lines` refuses them again at order time even if a row reached the cart by another path (`orders/tests_checkout.py::test_order_from_the_buyers_own_store_is_rejected` builds that cart with the models directly); the database CHECK `buyer_is_not_seller` is the final backstop
- [x] Audit Log table, append-only, with actor, action, target, before/after, reason, IP, time
- [ ] Audit Log written for: role changes, seller approval, settings changes, payout actions, admin cancellations, security events — **PARTIAL, updated 2026-12-17**: seller approval, session revocation, OTP lockout, blocked login, forged callbacks (`security.forged_callback`), illegal transitions, every cancellation/rejection (`order.cancelled`/`order.rejected`), refunds (`refund.requested`/`refund.confirmed`/`refund.failed`), and all Phase 8 payout details/payout actions (`payout_details.submitted`/`approved`/`changed`, `payout.requested`, `payout.paid`, `payout.rejected`, `payout.failed`) are written and tested (`wallet/tests.py::ValidationAndCryptoTests::test_details_change_and_approval_are_audited_with_reasons`, `AdminProcessingTests::test_every_payout_action_is_in_the_audit_log_with_reason`). **Still missing:** settings-change Audit Log rows because the admin settings-change feature (P1 AC-11) is not built. No fake rows are written.
- [ ] Every financial or admin action requires a reason — explicit `requires_reason=True` contract exists in `core/audit.py`; Phase 7 cancellations/refund retries and Phase 8 payout-detail approval, reject and bank-failure actions reject blank reasons (HTTP 400 at the views; `wallet/tests.py` asserts the service refusals). **Still missing:** settings changes (P1 AC-11 not built).
- [ ] Tests: T-37 (OTP rules), T-23 (seller isolation), AC-01 cases - **PARTIAL, updated 2026-12-18.** T-37 is covered (`accounts/tests_flows.py`: expired OTP, resend cooldown, five wrong attempts, identical responses) and the AC-01 role matrix is covered (`test_buyer_is_404_on_seller_and_admin_pages`, `test_seller_is_404_on_admin_pages`, `test_admin_is_404_on_seller_pages`, `test_admin_can_reach_admin_pages`, `test_anonymous_is_redirected_to_login`). AC-01's security-event row for authenticated wrong-role requests is now covered by `accounts/permissions.py::role_required` writing `security.role_mismatch` with no personal data and the same 404; `accounts/tests_role_mismatch.py` covers buyer on seller page, seller on admin page, admin on seller page, repeats, and anonymous (redirect, no row). T-23 also covers the Phase 6 seller endpoints (`EndpointIsolationTests`), Phase 7 cancel/refund/admin endpoints (`refunds/tests_flow.py::Phase7EndpointIsolationTests`) and Phase 8 wallet/ledger/payout pages and services (`wallet/tests_views.py::WalletIsolationAndVisibilityTests`, `wallet/tests.py::ValidationAndCryptoTests::test_mandatory_seller_id_filter_in_data_access_layer`). **Still remaining on this line:** none for plain role mismatches; Phase 9 endpoints are added to T-23 with its own tests.

## Seller application, catalog, store and products (F-03 to F-05)

*Re-checked 2026-12-02: `catalog/tests.py` runs 20 tests and all pass, so every ticked item below still holds. Since the audit, this section changed only in lint annotations, narrower exception handling in `catalog/services.py`, the explicit `requires_reason=True` audit contract, and the Jalali/toman template filters — no catalog behaviour was reverted.*

Decisions (2026-11-06): (1) Reapply after rejection allowed: update the single `seller_profile` row (user_id PK) back to `pending_review`, reset reviewer/reason, Audit Log keeps prior rejection reason in `before_state`; no new row/design change. (2) Dorm/building hidden from everyone except admins, including the seller; reapply re-enters it; “my application” shows status and rejection reason only. (3) `dorm_building` free text, trimmed + Persian/Arabic digits normalized, required, max 100 chars, escaped, never logged. (4) Application “activity category” chosen from active admin-managed categories; stored as the category name text in `seller_profile.activity_category` (text column unchanged). (5) Images: accept ≤5 MB and ≤25 MP (decompression-bomb guard), downscale to ≤1600 px longest side, re-encode to strip metadata; stored in gitignored `private_uploads/` outside static (path in settings). (6) Active product in an inactive store: its images are owner/admin only.

**Seller application**

- [x] "Start selling" form: store name, description, activity category, private dorm/building, terms accepted (acceptance date stored) (evidence re-checked 2026-12-02: `catalog.tests.SellerApplicationTests.test_apply_reapply_*`, `test_dorm_hidden_from_seller_pages`/PRV-01; the full 92-test suite passes)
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
- [x] Product detail: up to 3 images, price, stock label (in stock, limited under 5, out of stock), quantity (evidence: `test_stock_labels`, `test_max_3_images`); real add-to-cart form posts to `/cart/add/` (evidence: `test_product_detail_cart_enabled`, re-verified 2026-12-03). The temporary disabled placeholder and its `test_product_detail_cart_disabled` test were replaced by F-07; the test comment explains the change.

**Store and products**

- [x] One store per seller: name, description, category, delivery instructions, optional delivery contact (evidence: `test_one_store_per_seller` incl. DB unique/constraint path); store image not in schema/implemented
- [x] Product form: name, category, description, price (integer rials above 0), stock, active flag (evidence: `test_price_validation`, product create/edit tests)
- [x] Image upload with type and size limits, content check, safe file names, stored outside the web root (SEC-05, NFR-10) (evidence: `ImageTests.test_reject_bad_images` text-as-jpg/SVG/oversized/huge-dim + traversal/random + `PRIVATE_UPLOADS_ROOT` outside static; mutation: removed content checks → test failed, reverted)
- [x] Seller sees stock on hand and reserved separately (evidence: `templates/catalog/seller_products.html`/seller product views show both; `StoreProductTests`)
- [x] Seller cannot set stock on hand below reserved (AC-03) (evidence: `test_ac03_stock_floor` form+DB `stock_bounds`; mutation: removed service floor → DB constraint path caught by test)
- [ ] Price change affects only later orders (blocked: depends on `order_item` snapshots in orders section; no `order_item` in this scope)
- [x] Every stock edit writes a `StockMovement` (BR-09) (evidence: `test_stock_movement_atomic` create+edit delta; failed floor edit writes no movement)

## Inventory reservation and cart (F-06, F-07)

> **Status 2026-12-03: COMPLETE on `feat/phase3-inventory-cart` through the end of step 5.**
> `inventory/` has an unmanaged `StockReservation` model plus the reservation, release,
> commit and expiry services. `cart/` now has the server-side single-store cart. Checkout
> and payments are Phase 4: as of Phase 4 step 1 (2026-12-05) the tests create their
> `shop_order` / `order_item` rows through the new `orders.Order` and `orders.OrderItem`
> models instead of raw SQL, and the reservation service still receives pre-created
> `order_item` ids. Checkout-side AC-04 items and the paid-order commit caller remain
> Phase 4; scheduler wiring remains Phase 5.

**Reservation**

- [x] Single atomic statement: `UPDATE product SET stock_reserved = stock_reserved + :q WHERE id = :id AND stock_on_hand - stock_reserved >= :q`; zero rows means failure — evidence 2026-12-03: `inventory/services.py::reserve_order_lines`; `inventory/tests.py::test_reserve_more_than_available_fails_and_changes_nothing` and `test_reserve_lines_uses_condition_and_writes_movement`.
- [x] No read-then-write stock check anywhere in application code — evidence 2026-12-03: the only stock check in `reserve_order_lines` is the conditional `UPDATE … WHERE stock_on_hand - stock_reserved >= %s`; it reads `cur.rowcount`.
- [x] All order lines reserved in one transaction, in fixed product-ID order; one failure rolls back everything — evidence 2026-12-03: one `transaction.atomic()`; `_normalise_lines` sorts by `(product_id, order_item_id)`; `test_reserve_all_lines_is_all_or_nothing` and `test_lines_are_processed_in_fixed_product_id_order` pass.
- [x] `StockReservation` rows with status `active`, `committed`, `released`, `expired` and `expires_at` — evidence 2026-12-03: `inventory/models.py::StockReservation`; `inventory/tests.py` writes/queries active, committed and released; `inventory/tests_expiry.py::test_t03_expiry_frees_stock_cancels_order_and_writes_movement` proves expired.
- [ ] Commit on payment `paid`: on hand and reserved both decrease — **SERVICE READY, NOT WIRED:** `inventory/services.py::commit_reservation` is tested directly (`test_commit_decreases_on_hand_and_reserved_once`), but no payment code can call it until Phase 4.
- [x] Release is idempotent and happens exactly once (BR-05) — evidence 2026-12-03: `inventory/services.py::release_reservation`; `test_release_is_idempotent_and_happens_once` proves the second call changes nothing and writes no second movement.
- [x] Automatic stock return on rejection or cancellation before `ready_for_handover` - Phase 6's `transition_order` calls `return_committed_reservation` for paid orders and `release_reservation` for unpaid ones, exactly once; `orders/tests_fulfilment.py` asserts the returned `on_hand` and a single `return` movement. Phase 7 reuses it for buyer/seller/admin cancellations (`refunds/tests_flow.py`).
- [x] Out-of-stock products cannot be added or ordered — evidence: `cart/tests.py::test_out_of_stock_and_inactive_products_cannot_be_added` proves they cannot be **added**; 2026-12-10 (step 5) `orders/tests_checkout.py::test_insufficient_stock_blocks_checkout` proves a stale cart line cannot be **ordered** (checkout re-reads `stock_on_hand - stock_reserved`, writes no order and no reservation), and `test_a_failed_reservation_rolls_the_whole_attempt_back` proves that even if the conditional `UPDATE` fails inside the attempt, the whole order creation rolls back
- [x] **Gate G2:** T-02 passes 100 of 100 runs; T-03 (expiry) passes — evidence 2026-12-03: `inventory/tests_concurrency.py::T02ConcurrentLastUnitTests::test_t02_100_runs_exactly_one_buyer_wins_the_last_item` printed **`T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`** The test asserts `connection.vendor == 'postgresql'`, so it cannot silently pass on SQLite. `inventory/tests_expiry.py` has 4 passing T-03 tests.
- [x] AC-03 exact concurrency scenario: `on_hand = 3`, two buyers each buy 2, exactly one order, `reserved <= on_hand` always — evidence 2026-12-03: `inventory/tests_concurrency.py::T02ConcurrentLastUnitTests::test_ac03_two_buyers_each_want_two_of_three_units` ran 20 scripted two-thread races and printed **`AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.`** Each run asserts one `reserved` + one `sold_out`, `stock_on_hand == 3`, `stock_reserved == 2`, `reserved <= on_hand`, and one active reservation of quantity 2. The class also deletes its committed rows in `tearDown` because Django's `flush` ignores this project's unmanaged tables (root cause of a test-isolation failure found in step 5).

**Cart**

- [x] Server-side cart, one store only — evidence 2026-12-03: `cart/models.py`, `cart/services.py::add_to_cart`; `cart/tests.py` 13 tests pass. `Cart` is unique per user and stores exactly one store; `CartItem` belongs to that cart.
- [x] Adding from another store asks "replace current cart?" and never creates a two-store cart (AC-04) — evidence 2026-12-03: `StoreConflict` is raised without `replace=True`; `test_second_store_requires_confirmation_then_replaces` and `test_add_from_second_store_shows_warning_and_only_replaces_on_confirmation` prove the cart stays on store A until the confirmation POST.
- [x] Price and stock rechecked on every cart display; price change shown before continuing — evidence: `cart_summary()` recomputes current price and availability on every display and flags unavailable lines (`test_breakdown_uses_current_price_and_buyer_fee`, `test_display_flags_unavailable_items`); the **price-change warning** exists since 2026-12-10 (step 5): the checkout form carries the `P`/`A` it displayed and `orders/checkout.py::_check_price_change` refuses to create anything when the server's numbers differ, and `orders/views.py::checkout_start` re-renders the fresh breakdown with the warning (`orders/tests_checkout.py::test_price_change_between_display_and_submit_warns_and_creates_nothing` changes the price between GET and POST, asserts zero orders, then confirms the new numbers successfully)
- [x] Cart holds no stock (BR-02) — evidence 2026-12-03: `cart/tests.py::CartServiceTests::test_add_creates_server_side_cart_and_item` asserts `stock_reserved == 0` after adding; the cart never calls the reservation service.
- [x] Price breakdown shown in the cart: subtotal, service fee (only if above 0), total — evidence 2026-12-03: `cart/services.py::cart_summary` uses integer rials and `(P*b+5000)//10000`; `test_breakdown_uses_current_price_and_buyer_fee` and `test_cart_page_shows_breakdown_and_service_fee_only_when_positive` pass. The product detail add-to-cart placeholder was replaced with the real form; the old `test_product_detail_cart_disabled` encoded the temporary placeholder and was renamed to `test_product_detail_cart_enabled` (explained in the test comment).

## Checkout, gateway adapter, mock gateway and payment verify (F-08, F-09)

> **Status 2026-12-10: IN PROGRESS — step 5 of 7 done on `feat/phase4-checkout-payment`.**
> Steps 1-3 built the `orders` app (unmanaged `Order`/`OrderItem`/`Payment` +
> the two-transition allowlist), the shared PRD 3.2 money math
> (`core/money.py`, cart delegates to it) and the `payments` app's
> `PaymentGateway` interface with `get_gateway()` mode selection.
> Step 4 added the mock gateway: a **real migration**
> (`payments/migrations/0001_create_mock_gateway.py`, mock mode only,
> `CREATE TABLE IF NOT EXISTS` mirroring `core/sql/schema.sql`) now creates
> `mock_gateway.mock_transaction`, which no migration ever created before;
> `payments/mock_service.py` is the only module touching that gateway-side
> table (raw SQL, because Django cannot model a schema-qualified `db_table`);
> `payments/mock_gateway.py::MockGateway` implements the interface in-process
> (no `httpx`, PRD 12.6: gateway network behaviour is the simulated part);
> `payments/mock_views.py` exposes the five PRD 12.3 endpoints
> (`/mock-gateway/request`, `pay/{authority}` GET+POST, `verify`, `inquire`,
> `refund`), registered in `config/urls.py` only when `PAYMENT_MODE=mock`
> **and** re-checked per view so tests can force live mode; the pay page
> (`templates/payments/mock_pay.html`) has scenario buttons and **no card
> fields**; scenarios S1-S6, S10 and S12 (refund modes via
> `MOCK_REFUND_MODE`) are implemented and tested; mock fee is
> `min(round(amount * 1%), 60000)` reusing `core.money`.
> Step 5 added the checkout page and service: `orders/checkout.py` revalidates
> every line server-side (store/product active, stock, BR-10), detects a price
> change between display and submission (PRD 5.7), enforces the
> `min_order_amount` setting (BR-11), snapshots `P b B A r C S` through
> `core.money` (cross-checked against the buyer-facing breakdown), then
> creates order + lines + reservation + payment attempt in **one** transaction
> and calls the gateway only through the interface; `orders/views.py` +
> `templates/orders/checkout.html` render the breakdown, the rules summary
> (BR-41), the delivery note and the pay button that locks after the first
> click. On `GatewayUnavailable` the attempt fails, the reservations are
> released and the order is cancelled in one transaction (PRD 5.3.3), while
> the buyer keeps their cart.
> Steps 6 added the callback + verify endpoint: `/payment/callback/`
> (`payment_callback`, registered from `CALLBACK_PATH` so the route can never
> drift from the URL checkout handed the adapter) looks the payment up by
> `authority` **only**, is rate-limited per IP and per authority before any
> lookup (`core/ratelimit.py`, shared with OTP), records the received
> `Status` without ever obeying it, verifies server-to-server through the
> adapter, and applies every `paid` effect — payment row, the order's three
> axes via `transition_order`, all reservation commits and the Audit Log row
> — in ONE transaction (`payments/verify.py`; the ledger entries of PRD
> 5.3.1 step 7 are **BLOCKED BY Phase 5** and are not faked). Unknown or
> foreign authorities are rejected with a `security.forged_callback` audit
> row and a fixed page that reflects nothing; repeated callbacks return the
> stored result with no side effects and no second verify call. The result
> page (`templates/payments/result.html`) reads only the database and shows
> successful / failed-with-retry / under review; the retry button starts a
> **new** payment attempt for the same order and reservation until the TTL
> (`orders/checkout.py::retry_payment`).
> Step 7 (2026-12-13) added the PRD-named P0 tests that were missing:
> `payments/tests_phase4_named.py` covers T-04 + T-34 S2, T-34 S3, T-34 S4
> (only the Phase 4 half: the TTL release is BLOCKED BY Phase 5), T-36,
> AC-05 success, AC-05 forged/repeated callbacks and AC-05 lost/abandoned
> payments; `orders/tests_checkout.py` adds the AC-04 cross-store +
> idempotency + amount-chain test. The ledger rows, reconciliation job and
> TTL release stay **BLOCKED BY Phase 5** and are not faked.

**Checkout**

- [x] Checkout page: price breakdown, cancellation and refund rules summary, delivery note field, pay button locked after click — evidence 2026-12-10 (step 5): `orders/views.py::checkout_page` + `templates/orders/checkout.html` show `P`/`B`/`A` (raw rials in the form, toman in the text), a rules summary excerpted from `templates/rules.html` (cancel-before-payment is free, refunds are full only, the gateway fee is not refunded, the buyer note goes only to that seller, inactive store/product takes no new order — BR-41) linking to `/rules/`, a `delivery_note` textarea and a pay button whose submit handler sets `disabled = true` (PRD 5.3.2 lock); `orders/tests_checkout.py::CheckoutPageTests` (8 tests) asserts all of it, that every `<input>` on the page is hidden (no card fields) and that the cart links to `/checkout/`
- [x] Server validates store and product active, current price, minimum order amount (BR-11) — evidence 2026-12-10 (step 5): `orders/checkout.py::_validate_lines` (active product/store, available stock, buyer != seller), `_check_price_change` (the page's displayed `P`/`A` must still equal the server's, PRD 5.7) and `_check_minimum` (reads `min_order_amount` from `system_setting`); tests `test_inactive_product_or_store_blocks_checkout`, `test_insufficient_stock_blocks_checkout`, `test_below_minimum_order_is_rejected` (also re-seeds the setting to 200,000 to prove the value comes from the database, not the code) and `test_price_change_between_display_and_submit_warns_and_creates_nothing`
- [x] Client sends an `idempotency_key`; the same key twice creates one order and one reservation (AC-04) — evidence 2026-12-10 (step 5): the page carries a fresh `uuid4().hex` per GET in a hidden field; `orders/checkout.py::checkout` looks the key up first and answers a repeat with the **same** order/payment/pay_url (`_replay`), with an `IntegrityError` fallback for a lost race; tests `test_same_key_twice_creates_one_order_and_one_reservation` (service) and `test_double_post_of_the_same_form_creates_one_order` (HTTP: both POSTs redirect to the same `/mock-gateway/pay/…`, one order, one reservation, `stock_reserved == 1`)
- [x] Order snapshots `P, b, B, A, r, C, S` and each line's name and unit price (BR-07, BR-26) — evidence 2026-12-10 (step 5): `orders/checkout.py::_snapshot` calls `core.money.breakdown` with the `buyer_fee_bps`/`commission_bps`/`commission_min` settings and refuses to write anything if `invariant_holds` or the cart-display cross-check fails; `OrderItem` stores `product_name`, `unit_price`, `line_total` snapshots; test `test_snapshot_matches_shared_money_math_and_holds_the_invariant` (150,000 ⇒ `C = 7,500`, `S = 142,500`, `A = 150,000`, `A = S + C + B`)
- [x] Amount always computed on the server; client amounts ignored (BR-17) — evidence 2026-12-10 (step 5): the displayed values are used for **one** thing only — noticing a price change — and are required (omitting them is rejected, so the check cannot be skipped); tests `test_client_sent_amounts_never_compute_money` POSTs forged `subtotal_p`/`amount_a`/`buyer_fee_b`/`commission_c`/`seller_net_s` fields and asserts the stored order still carries the server numbers, and `test_omitting_the_displayed_amounts_is_rejected`
- [x] Commission math uses integer rials, bps, round half up `(x*y + 5000) // 10000`, `S = P - C`; invariant `A = S + C + B` enforced — evidence: `core/money.py` (step 2, `core/tests_money.py` 11 tests incl. the PRD worked example and a 216-combination invariant sweep) is the single implementation; `orders/checkout.py::_snapshot` is its only order-writing caller and re-checks `invariant_holds` before any row exists (test `test_snapshot_matches_shared_money_math_and_holds_the_invariant`)
- [x] Stored amounts equal displayed amounts equal amount sent to the adapter (AC-04) — evidence 2026-12-10 (step 5): `orders/tests_checkout.py::test_page_displayed_amounts_equal_stored_and_adapter_amounts` parses the values off the rendered page, POSTs them and asserts `order.subtotal_p`/`order.amount_a`/`payment.amount` and the amount captured by a recording adapter are the same number; `test_adapter_gets_the_stored_amount_and_the_attempt_precedes_the_call` additionally proves the `created` payment row (no authority yet) exists **before** `create_payment` is invoked, with the same amount (PRD 5.3.1 steps 2-3)

**Adapter**

- [x] `PaymentGateway` interface with `createPayment`, `verify`, `inquire`, `refund`; app code talks only to this interface (BR-24) — evidence 2026-12-05 (step 3): `payments/gateway.py::PaymentGateway` declares the four abstract methods with the PRD 12.2 inputs (`create_payment(amount, callback_url, order_id, description)`, `verify(authority, expected_amount)`, `inquire(authority)`, `refund(ref_id, amount, reason)`, all keyword-only) and frozen result dataclasses `CreatePaymentResult/VerifyResult/InquireResult/RefundResult`; `payments/tests_gateway.py` proves the contract, that a partial adapter cannot be instantiated, and scans `orders/cart/inventory/catalog/accounts/core/config` so no app module names a concrete adapter
- [x] App stores only `authority`, `ref_id`, amount, fee, status, timestamps — evidence 2026-12-10 (step 5): the first `Payment` rows are written by `orders/checkout.py` with exactly `order_id`, `provider` (`mock`/`live` from `PAYMENT_MODE`), `amount` (= the server-computed `A`), `status` (`created` → `initiated`, or `failed` + `failure_reason` on compensation), `idempotency_key`, `created_at`, `updated_at`, and — after the gateway answers — `authority` plus `raw_response = {'pay_url': …}`. `raw_response` is the schema's jsonb column for the gateway's own response and holds **only the redirect URL**: no card number, CVV or PIN ever enters a signature, a row or a log (BR-23), and the mock pay page collects none (`test_page_has_no_card_fields` asserts every `<input>` on checkout is hidden)
- [x] Adapter chosen by `PAYMENT_MODE` — evidence 2026-12-06 (step 4): `payments/gateway.py::get_gateway()` returns `MockGateway` for `mock`, the refusing `UnavailableGateway` for `live`, and raises `GatewayUnavailable` for any other value instead of silently mocking; tests cover all three branches

**Mock gateway (mock mode only, 404 otherwise)**

- [x] Own table of mock transactions, separate from the app's tables — evidence 2026-12-06 (step 4): `payments/migrations/0001_create_mock_gateway.py` (mock mode only, `CREATE TABLE IF NOT EXISTS mock_gateway.mock_transaction` exactly as `core/sql/schema.sql` declares; no migration ever created it before — verified: `manage.py migrate` applied it on the dev DB and `SELECT count(*)` returns 0); only `payments/mock_service.py` reads/writes it, via raw SQL because Django cannot model a schema-qualified `db_table`
- [x] Endpoints: request, pay page, verify, inquire, refund — evidence 2026-12-06 (step 4): `payments/mock_views.py` + `payments/mock_urls.py` register `POST /mock-gateway/request`, `GET|POST /mock-gateway/pay/{authority}`, `POST /mock-gateway/verify`, `POST /mock-gateway/inquire`, `POST /mock-gateway/refund`; `config/urls.py` includes them only when `PAYMENT_MODE == 'mock'` and every view re-checks so `override_settings(PAYMENT_MODE='live')` gets 404
- [x] `verify` succeeds only if the mock transaction is paid and the amount matches; before payment returns `not_paid`; second call returns `already_verified`; an authority can be paid once — evidence 2026-12-06 (step 4): `payments/mock_service.py::verify`/`pay`; tests `test_verify_before_payment_is_not_paid`, `test_verify_after_payment_then_already_verified`, `test_verify_with_a_wrong_amount_never_returns_paid`, `test_an_authority_can_be_paid_only_once`
- [x] Mock fee `min(round(amount * 1%), 60,000)` — evidence 2026-12-06 (step 4): `payments/mock_service.py::mock_fee` reuses `core.money.round_half_up_bps`; tests assert 1,050 → 11 (half up), 1,212,000 → 12,120 (PRD 3.2) and the 60,000 cap
- [x] Pay page has buttons and a scenario selector, no card fields — evidence 2026-12-06 (step 4): `templates/payments/mock_pay.html`; `test_pay_page_shows_scenario_buttons_and_no_card_fields` asserts every `<input>` on the page is `type="hidden"` (csrf only) and no `cvv`/`card_number`/password/tel field exists
- [x] Scenarios built: S1 success, S2 decline, S3 cancel, S4 abandoned, S5 lost callback, S6 duplicate callback, S10 forged callback, S12 refund modes — evidence 2026-12-06 (step 4): pay-page buttons + `mock_service.pay`/`mock_views.pay`; S1/S2/S3 return the browser to the callback with `Authority` + `Status`, S4/S5 never notify the app, S6 fires one simulated gateway callback **plus** the browser return (two deliveries), S10 delivers `Status=OK` for a non-existent `FORGED-*` authority and changes nothing, S12 honours `MOCK_REFUND_MODE=success|delayed|fail` (one test each); 34 tests in `payments/tests_mock_gateway.py`

**Verify and idempotency**

- [x] Callback looks up by `authority` only and trusts no query parameter; rate limited; discloses nothing — evidence 2026-12-10 (step 6): `payments/views.py::payment_callback` parses `Authority` for lookup and `Status` **for the event row only**, rate limits *before* the lookup through `core/ratelimit.py` (`callback:ip:` 30/h, `callback:authority:` 10/h on the schema's `otp_rate_counter`, whose `counter_key` is free-form — the counter moved unchanged out of `accounts.otp`), then hands off to `payments/verify.py::handle_callback`; the rejection renders one fixed sentence with HTTP 404 and reflects nothing. Tests: `test_rate_limit_blocks_a_callback_flood_before_any_lookup` (31st request → 429 + `security.callback_rate_limited`, and **exactly** 30 forged events — the blocked request never reached a lookup), `test_rejection_discloses_nothing` (no authority, order number or amount in the page), `test_status_ok_alone_never_marks_a_payment_paid` (the lying `Status=OK` is recorded in `payment_event` and still yields `not_paid`)
- [x] Verify server-to-server; `paid` needs success, amount match and authority belonging to this order — evidence 2026-12-10 (step 6): `payments/verify.py::handle_callback` calls `gateway.verify(authority=…, expected_amount=payment.amount)` through `payments.gateway` only; the authority→payment lookup *is* the ownership check (authorities are UNIQUE), and the mock answers `paid` only when its transaction is paid **and** the amount equals what we passed (`payments/tests_mock_gateway.py::test_verify_with_a_wrong_amount_never_returns_paid`); `test_verify_receives_the_stored_amount` asserts the adapter receives exactly the stored `authority`/`amount` pair and that its `paid` answer stores `ref_id` + `gateway_fee` (BR-16, BR-28)
- [x] Verify reads the payment under `SELECT ... FOR UPDATE`; already `paid` returns the stored result with no side effects — evidence 2026-12-10 (step 6): `handle_callback` locks the payment in the receipt transaction and again in the outcome transaction, re-checking `status == 'paid'` before applying anything; `test_repeated_callback_after_paid_skips_the_gateway` patches `payments.verify.get_gateway` with `side_effect=AssertionError` so **any** gateway call fails the test, then proves the page still renders the paid state with one `verify` event, one `payment.paid` audit row and one stock commit
- [ ] All effects of `paid` in one transaction: statuses, reservation commit, ledger entries, Audit Log — **PARTIAL 2026-12-10 (step 6):** `payments/verify.py::_commit_paid` runs payment → `paid` (+`ref_id`, `gateway_fee`, `paid_at`), `transition_order(..., 'awaiting_seller')` (three axes in one UPDATE + history row), every active `commit_reservation` (repeat-safe) and the `payment.paid` Audit Log row inside ONE `transaction.atomic()` with a fixed lock order (payment → order → reservation); test `test_s1_success_pays_the_order_and_commits_stock_once` asserts all of it. **The ledger entries remain BLOCKED BY Phase 5 (F-14)** — no ledger row is written or faked, so the item stays unticked until the Phase 5 posting exists
- [x] Result page reads the database, never the URL; shows successful, failed with retry, or under review — evidence 2026-12-10 (step 6): `templates/payments/result.html` renders from `payment`/`order` rows only; `test_result_page_reads_the_database_not_the_query` fires `Status=Failed` at a paid payment and still gets the success page with the **stored** `ref_id` and order number; `test_s2_decline_fails_the_payment_and_keeps_the_reservation` asserts the failed page and its retry form (`payment_retry`), `test_verify_unreachable_shows_under_review_never_success_or_failure` and `test_adapter_error_marks_unknown_and_writes_the_admin_alert` assert the under-review page contains neither the success nor the failure sentence
- [x] Unknown or foreign `authority` rejected with a security event — evidence 2026-12-10 (step 6): `handle_callback` raises `UnknownAuthority` before any write; the view appends one `security.forged_callback` Audit Log row (reason carries the rejected authority, truncated) and answers with the fixed 404 page; tests `test_t06_forged_callback_is_rejected_with_a_security_event` (no state change anywhere, `payment_event` still `['request']`) and `test_foreign_authority_is_rejected_and_logged` (an authority the gateway issued for another order — no payment row of ours — is rejected the same way)
- [x] Gateway unavailable at checkout: reservation released, order cancelled, clear message — evidence 2026-12-10 (step 5): `orders/checkout.py::_compensate` runs in one transaction (payment → `failed` + `failure_reason=gateway_unavailable`, order payment axis → `failed`, every active reservation released, `pending_payment -> cancelled` with reason `gateway_unavailable` and one `order_status_history` row) while the buyer keeps their cart; tests `test_gateway_unavailable_releases_stock_and_cancels_the_order` (stock back to 0, on-hand untouched, history row asserted) and `test_gateway_unavailable_shows_a_clear_message` (the fixed Persian message is what the buyer sees)
- [x] Tests: T-04, T-05, T-06, T-34, AC-05 — **met 2026-12-13.** `payments/tests_phase4_named.py` covers T-04/T-34 S2/S3/S4 and three AC-05 cases; Phase 5 adds T-04's ledger half, T-34's S4 TTL release and AC-05's reconciliation/ledger lines in `payments/tests_jobs.py`. T-05/T-06 keep their existing named tests. AC-05's P1 lines (amount mismatch, surplus second payment, late payment after expiry) remain future work and are not faked.

## Background jobs and double-entry ledger (F-10, F-14)

> **Status 2026-12-17: IMPLEMENTED through Phase 8 on `feat/phase8-wallet-payouts`.** The ledger
> app (`ledger/models.py`, `ledger/services.py`) posts the paid event inside
> `payments/verify.py::_commit_paid`'s transaction, the completion event
> inside `orders.services.transition_order`, the refund-before-completion
> event inside `refunds.services.confirm_refund`, and the payout
> requested/paid/rejected/returned events from `wallet/services.py` in the same
> transaction as the locked payout state change; all five jobs with real
> services are registered in `JOBS`. The suite is **347 tests** (both runners).
> Payout postings and the admin-adjustment service are real and tested; only the
> P1 admin-adjustment UI and negative-balance rules (BR-36) are not built.

**Jobs** (live / demo interval)

- [x] Reservation expiry, 1 min / 15 s: the existing `inventory.services.expire_reservations` is registered as `expire_reservations`; T-03 proves expiry frees stock, cancels the order and writes the movement.
- [x] Payment reconciliation, 5 min / 30 s: `payments/reconciliation.py::reconcile_payments` calls `inquire` for `initiated`, `verifying` and `unknown` payments older than X minutes and routes `paid` through the same `_commit_paid` path, `failed`/`abandoned` through `_mark_failed`, and leaves `pending` alone. T-07/T-32 and T-34 S4 prove it end to end.
- [x] Admin alert when a payment stays `unknown` longer than Y hours: one `payment.unknown_alert` Audit Log row per payment (no duplicate rows on repeated runs).
- [x] Seller SLA and auto-complete, 1 min / 15 s: `orders/jobs.py::{enforce_seller_sla,auto_complete_orders}` use the same locked state machine, so each overdue order changes exactly once. Tests `orders/tests_fulfilment.py::FulfilmentJobTests` prove T-14's cancellation and T-27's auto-completion, each run twice.
- [x] Every job is safe to run twice and concurrently: all five jobs lock rows with `SELECT ... FOR UPDATE`/`skip_locked` and re-check the status under lock; tests run each twice. **Concurrency proved 2026-12-15/16:** `payments/tests_jobs_concurrency.py` starts expiry and reconciliation from two barrier-synchronised threads on PostgreSQL and asserts exactly one expiry release/movement/cancellation and exactly one paid payment, ledger set (4 zero-sum entries) and order transition. `orders/tests_fulfilment_concurrency.py` does the same for the Phase 6 paths: two Received clicks, auto-complete twice, Received racing auto-complete, and the seller-SLA job twice — each yields exactly one completion/cancellation, one history row and one ledger set. `refunds/tests_concurrency.py` starts `poll_refunds` twice concurrently for a refund_pending order and for a due delayed refund on PostgreSQL, asserting one `Refund` row, one confirmation and one zero-sum ledger set. **Live scheduler run 2026-12-16 (~32 s, demo mode):** all five jobs were added; `poll_refunds` ran at 15 s, logged `refund_poll_run started=0 finished=0` and `executed successfully`, alongside the four Phase 5/6 jobs.
- [x] Payments in `unknown` show "payment under review" to the buyer (BR-20): Phase 4 `payments/views.py` result page already renders this and writes no success/failure it cannot prove.
- [x] Tests: T-03, T-07, T-14, T-27, T-32 — **met 2026-12-16:** T-03 (`inventory/tests_expiry.py`), T-07 and T-32 (`payments/tests_jobs.py`), T-14/T-27 cancellation and auto-completion (`orders/tests_fulfilment.py::FulfilmentJobTests`), and the refund money half of T-14 (`refunds/tests_flow.py::SellerAndAdminCancellationTests::test_sla_expiry_cancels_and_poll_refunds_exactly_once`).

**Ledger**

- [x] `LedgerTransaction` and `LedgerEntry` tables; entries immutable, no update or delete path (BR-29) — `ledger/models.py` (unmanaged) plus the existing DB triggers; `ledger/tests.py::test_ledger_rows_are_append_only` proves UPDATE/DELETE are rejected.
- [x] Each transaction written in the same DB transaction as its state change — `payments/verify.py::_commit_paid` calls `post_payment_paid` before its transaction closes; a `LedgerError` rolls the whole paid effect back.
- [x] Sum of entries per transaction is zero, checked in code and by automated test — `_write_transaction` rejects a non-zero sum and fewer than two lines; T-18/AC-08 assert the database sums.
- [x] Accounts: `gateway_cash`, `gateway_fee_expense`, `seller_pending`, `seller_available`, `seller_payout_hold`, `platform_fees_pending`, `platform_fees_earned`, `platform_adjustments` — enforced by `ledger.services.ACCOUNTS` and the schema CHECK.
- [x] Event postings: **paid** (PRD 5.4 exact entries, `G` from the gateway) — `post_payment_paid`; **order completed** (pending to available, fees earned) — `post_order_completed` called inside the completing transition; **refund before completion** — `post_refund_before_completion` called inside `refunds.services.confirm_refund`'s transaction; **payout requested/paid/rejected/returned** — `ledger.services.post_payout_*` called inside `wallet.services` next to the locked payout row; **admin adjustment** — `post_admin_adjustment` service only (reason mandatory, zero-sum, idempotent). Tests: `wallet/tests.py::AdminProcessingTests`, `WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`; admin-adjustment UI remains P1/not built.
- [x] Every seller entry carries `seller_id` — `LedgerEntry.seller_id` is set on `seller_pending` and validated against the account.
- [x] Wallet transactions exposed as a view over the ledger, not an editable table — `v_seller_wallet` / `v_wallet_transaction`; `ledger.services.seller_wallet` reads the view.
- [x] Corrections only by compensating entries with a reason — refunds are normal compensating postings; `ledger.services.post_admin_adjustment` writes only compensating entries with a mandatory reason and zero-sum transaction, tested by `wallet/tests.py::AdminProcessingTests::test_admin_adjustment_service_requires_reason_sums_to_zero_and_is_idempotent`. **P1 scope deliberately not built:** admin-adjustment UI and BR-36 negative-balance rules.
- [x] Automated check: per seller, pending + available + hold equals the sum of that seller's entries — `ledger.services.wallet_matches_ledger`; asserted in AC-08.
- [x] Tests: T-18 (20 boundary amounts, with and without buyer fee), AC-08 — `ledger/tests.py` (40 boundary runs across `b = 0` and `b = 100`, plus the PRD worked example).
- [x] **Gate G3:** T-04, T-05, T-06, T-07, T-18, T-32, T-34 pass — met 2026-12-13; T-04's ledger half and T-34's S4 TTL release are now proven. Every ledger transaction sums to zero.

## Fulfilment, delivery info and order timeline (F-11, F-12)

> **Status 2026-12-15: IMPLEMENTED on `feat/phase6-fulfilment`.** The order code
> was built in Phase 4; Phase 6 adds the full PRD 5.2 machine, history, seller
> dashboard, delivery info and timeline. Refund money is Phase 7, so a paid order
> rejected/cancelled before handover stops honestly at `refund_pending`.
- [x] State machine enforced on the server; any transition outside the PRD table returns 409, changes nothing and is logged (BR-12) — `orders/services.py::transition_order`; illegal edges raise `OrderTransitionError` before any write, views return 409, and `order.transition_rejected` is logged and audited.
- [x] `OrderStatusHistory` row for every transition: actor, time, reason — written in the same transaction as the status change (`orders/services.py::_write_history`).
- [x] Consistency of the three status axes holds after every transition (PRD 5.2 table) — one `save()` per transition plus the DB `axes_consistent` CHECK; completion sets `held` to `credited`.
- [x] Seller dashboard lists only paid orders of their store, with SLA countdown (BR-13) — `/sell/orders/`, filtered by `seller_id` + `payment_status='paid'`; server-rendered minutes plus a live countdown.
- [x] Seller accepts within SLA; rejects only with a mandatory reason — accept/reject endpoints; a missing reason is 400, a late accept or illegal edge is 409 with no change.
- [x] Seller marks `ready_for_handover` — sets `ready_at` and `auto_complete_at`.
- [x] Delivery instructions and optional contact visible only to that order's buyer from `accepted` (AC-06, BR-44) — `buyer_order_detail` shows `store.delivery_instructions`/`delivery_contact` only to the owning buyer and only from `accepted`.
- [x] Buyer note (room, time) visible only to that order's seller — `order.buyer_note` rendered on `/sell/orders/` for that seller only.
- [x] Buyer taps Received: order `completed`, time recorded, settlement `held` to `credited` — `/orders/<id>/received/`; completion posting releases the seller's pending balance to available exactly once.
- [x] Auto-complete after 48 h (demo 5 min) through the job, exactly once — `orders/jobs.py::auto_complete_orders`; a second run changes nothing.
- [x] Buyer order list and detail with timeline and payment, refund and settlement status — `/orders/` and `/orders/<id>/`; timeline labels the from/to states, actor and reason.
- [x] Tests: T-01, T-14, T-20, T-27, AC-06 — T-14, T-20 (both release paths), T-27, AC-06 and T-01 up to Received pass in `orders/tests_fulfilment.py` (23 tests) plus `orders/tests_fulfilment_concurrency.py` (4 concurrency tests); Phase 8 extends T-01 through payout details, admin approval, payout request, admin mark-paid and final wallet/history evidence in `wallet/tests_views.py::T01FullPurchasePayoutChainTests::test_t01_otp_cart_pay_received_payout_request_and_admin_mark_paid`, and extends T-20 with a payout hold in `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`.

## Cancellation and full refunds (F-13)

> **Status 2026-12-16: IMPLEMENTED on `feat/phase7-refunds` (tip `05f0b40`).**
> `refunds` app over the existing unmanaged `refund` table; cancellation rules
> reuse `orders.services.transition_order` and its stock-return path; refund
> confirmation writes one zero-sum ledger set in the same transaction as
> `refunded`; `poll_refunds` is registered live 60 s / demo 15 s. Evidence:
> `refunds/tests.py` (service/ledger/gateway), `refunds/tests_flow.py` (19
> HTTP/service flow tests) and `refunds/tests_concurrency.py` (2 PostgreSQL
> concurrency tests). Full suite **312 tests** (both runners).
- [x] Cancellation rule table implemented exactly as PRD 7.5: free for the buyer before payment and in `awaiting_seller`; seller only after `accepted` (mandatory reason); admin any non-terminal order (mandatory reason); no direct buyer/seller cancel in `ready_for_handover` or `completed`; system cancels on SLA expiry — `orders/services.py::{ALLOWED_TRANSITIONS,buyer_can_cancel,seller_can_cancel,admin_can_cancel}`, `orders/views.py`; tests `refunds/tests_flow.py::BuyerCancellationRuleTests` (7) and `SellerAndAdminCancellationTests` (7)
- [x] Buyer cannot cancel directly after `accepted`; the page tells them to ask the seller using the delivery contact — `test_buyer_cannot_cancel_after_accepted_or_ready_or_completed`, `test_buyer_detail_shows_cancel_only_where_allowed_and_points_to_seller_after_accept` (asserts the cancel URL is absent, the delivery contact is shown and the notice points to the seller)
- [x] Seller rejection and SLA expiry trigger a full refund — `test_seller_reject_returns_stock_then_poll_refunds_and_reverses_commission`, `test_sla_expiry_cancels_and_poll_refunds_exactly_once`, `test_phase6_refund_pending_orders_are_claimed_once` (`process_refund_pending_orders`/`poll_refunds` claim the Phase 6 `refund_pending` orders once)
- [x] Admin can cancel any non-terminal order with a mandatory reason — `/manage/orders/<id>/cancel/` rejects blank reasons with 400 and writes `order.cancelled` with actor/reason; `test_admin_cancels_non_terminal_orders_with_a_mandatory_reason`, `test_admin_cannot_cancel_terminal_orders`
- [x] `Refund` row with unique `idempotency_key` (order id + type); a second request creates no second row (T-17) — key `order:<id>:full`, UNIQUE constraint plus get-or-create race handling in `refunds/services.py::_get_or_create_refund`; `test_phase6_refund_pending_orders_are_claimed_once`, `refunds/tests_concurrency.py::test_two_concurrent_polls_start_one_refund_with_one_ledger_set`, repeated-confirmation no-op in `refunds/tests.py`
- [x] Status flow `refund_pending` to `refunded` or `refund_failed`; `refunded` set only from the adapter's confirmation or inquiry (BR-37) — `request_refund`/`confirm_refund`/`fail_refund`, mapping in `refunds/models.py::ORDER_PAYMENT_STATUS`; `test_buyer_cancels_awaiting_seller_for_a_full_refund_and_zero_commission`, `test_failed_refund_lands_in_the_admin_queue_and_the_ui_never_says_refunded`, `refunds/tests.py`
- [x] Delayed refund mode works: `refund_pending` then `refunded` after about 60 s — `payments/mock_service.py::refund` delayed mode sets `refunded_at = now() + 60 s`; `poll_refunds` inquiry confirms after the due time; `test_delayed_refund_stays_pending_until_inquiry_confirms_it` (pending and no ledger posting before due, refunded after inquiry), `test_two_concurrent_polls_confirm_a_delayed_refund_once`
- [x] Failed refund lands in the admin queue and the buyer sees a clear message, never "refund done" (T-16) — `/manage/refunds/` lists `status='failed'` rows with a retry form (mandatory reason); buyer page shows `refund_failed` wording and asserts "بازپرداخت‌شده" is absent; `test_failed_refund_lands_in_the_admin_queue_and_the_ui_never_says_refunded`
- [x] Refund before completion posts: cash out `A`, seller pending down by `S`, pending fees reversed; gateway fee expense stays — `ledger/services.py::post_refund_before_completion` (`gateway_cash -A`, `seller_pending +S`, `platform_fees_pending +(C+B)`) called in the same transaction as `refunded`; tests assert the exact entries, zero sum, unchanged `gateway_fee_expense=12000` and one ledger transaction per refund
- [x] Stock returned automatically when the order was cancelled before `ready_for_handover` — reuses `transition_order`'s `_return_stock`; `test_buyer_cancels_awaiting_seller_for_a_full_refund_and_zero_commission`, `test_seller_reject_returns_stock_then_poll_refunds_and_reverses_commission`
- [x] No commission earned on cancelled or refunded orders (BR-39) — `platform_fees_earned` sum is 0, `platform_fees_pending` net 0 and seller wallet pending/available 0 on the refunded order; asserted in the buyer-cancel and seller-reject tests (wallet matches ledger)
- [x] Notice at checkout that the gateway fee is not refunded — `templates/orders/checkout.html` summary; `test_checkout_states_the_gateway_fee_is_not_refunded` asserts both the fee-not-refunded and full-refund-only notices
- [x] Tests: T-13, T-14, T-15, T-16, T-17, AC-07 — **met 2026-12-16:** T-13/T-14/T-15/T-16/T-17 and AC-07's lines are in `refunds/tests_flow.py` (including delayed T-35 and admin retry) and `refunds/tests_concurrency.py`; AC-08's zero-sum/no-commission lines are asserted there too. Phase 8 now adds the wallet-page/payout side: AC-02 payout lines and AC-09's wallet/payout lines (except the P1 dispute line) are in `wallet/tests.py` and `wallet/tests_views.py`.

## Seller wallet and payouts (F-15)

> **Status 2026-12-17: DONE for the seven Phase 8 build steps — wallet and payouts are built and tested.**
> Earlier STEP 0 baseline re-verified 2026-12-17 on `feat/phase7-refunds` tip `e9f1d89`
> (312 tests, T-02 100/100, AC-03 20/20, clean checks); the gap noted for step 7 (no
> multi-transaction seller with a refunded order) is now closed by
> `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`.
> New in Phase 8: `wallet` app (state-only migration over existing tables/views),
> encrypted payout details, payout request/queue services and pages, ledger payout
> postings, admin-adjustment service only, and real-order demo wallet seed.
> Full Phase 8 verification on `feat/phase8-wallet-payouts`: `pytest -q -s` → **347 passed,
> 1 warning, 358 subtests passed**; `manage.py test` → **Ran 347 tests … OK**; T-02
> **100/100**, AC-03 **20/20**; ruff, `check` and `makemigrations --check --dry-run` clean.
> P1 admin-adjustment UI and negative-balance rules (BR-36) are deliberately not built.

**Wallet**

- [x] Wallet page shows pending, available, payout hold and lifetime paid out, all derived from ledger entries — `wallet/tests_views.py::WalletIsolationAndVisibilityTests::test_t23_seller_pages_show_only_that_sellers_data` and `wallet/tests.py::WalletDerivationMultiTransactionTests::test_wallet_buckets_are_derived_from_entries_not_editable_balances`; page at `/sell/wallet/`
- [x] Payment credits pending only; completion moves pending to available exactly once (AC-09) — `wallet/tests_views.py::T01FullPurchasePayoutChainTests::test_t01_otp_cart_pay_received_payout_request_and_admin_mark_paid` (paid: pending 1,140,000 / available 0; Received: pending 0 / available 1,140,000) and `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`
- [x] Cancelled or rejected order before completion reduces pending by `S`; available unchanged — `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded` (order 3 paid then rejected and refunded: pending back to 0, available stays 2,280,000, no `order_completed` for it, commission earned zero)
- [x] Seller sees commission and net per order (US-S05) — `wallet/tests_views.py::WalletIsolationAndVisibilityTests::test_t23_seller_pages_show_only_that_sellers_data` and `T01FullPurchasePayoutChainTests::test_t01_otp_cart_pay_received_payout_request_and_admin_mark_paid` assert the seller page shows `C` and `S` for that seller's order

**Payout request**

- [x] Preconditions checked: seller approved, amount at least 500,000 rials, amount no more than available, no other open request — `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_t21_request_preconditions_minimum_available_and_open_request` and `test_payout_request_rejects_unapproved_or_non_seller_accounts`
- [x] First payout form: full legal name, national ID, IBAN — `wallet/tests.py::ValidationAndCryptoTests::test_details_validation_rejects_bad_input_and_saves_nothing`; `wallet/tests_views.py::PayoutDetailsAndT28ViewTests::test_t28_ui_details_change_blocked_while_open_and_needs_reapproval`
- [x] IBAN validation: `IR` plus 24 digits with valid check digits — `wallet/tests.py::ValidationAndCryptoTests::test_iban_requires_ir_24_digits_and_iso13616_check_digits` (AC-02)
- [x] National ID and IBAN encrypted at rest and masked in the UI (PRV-03) — `wallet/tests.py::ValidationAndCryptoTests::test_details_encrypted_at_rest_masked_and_never_in_audit_or_logs`, `test_national_id_iban_and_key_never_logged_during_wallet_flow`, `test_missing_encryption_key_refuses_to_store_details`, `test_owner_and_admin_only_can_read_decrypted_details`; `PAYOUT_ENCRYPTION_KEY` documented as a placeholder in `.env.example`
- [x] Admin approves identity and IBAN before the first payout; payout without approval is rejected with a clear message (T-28) — `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_t28_payout_without_approved_iban_rejected_with_clear_message` and `wallet/tests_views.py::PayoutDetailsAndT28ViewTests::test_t28_ui_details_change_blocked_while_open_and_needs_reapproval`
- [x] IBAN change needs re-approval and is blocked while a request is open; Audit Log entry — `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_t28_iban_change_blocked_while_request_open_then_needs_reapproval`, `ValidationAndCryptoTests::test_details_change_and_approval_are_audited_with_reasons`; HTTP proof in `wallet/tests_views.py::PayoutDetailsAndT28ViewTests::test_t28_ui_details_change_blocked_while_open_and_needs_reapproval`
- [x] Request moves `X` from available to payout hold atomically; double click creates one request (T-21) — `wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t21_two_simultaneous_payout_requests_create_exactly_one`, `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_sequential_double_click_creates_one_request`

**Admin processing**

- [x] Payout queue with seller, amount, approval state and wallet totals per seller — `wallet/tests_views.py::AdminPayoutQueueViewTests::test_admin_queue_shows_required_columns_and_simulated_mark_paid` and `wallet/tests.py::AdminProcessingTests::test_admin_queue_shows_seller_amount_approval_and_wallet_totals`; page at `/manage/payouts/`
- [x] Reject with reason: `X` returns to available — `wallet/tests.py::AdminProcessingTests::test_reject_payout_requires_reason_and_returns_x_to_available`; HTTP version in `wallet/tests_views.py::AdminPayoutQueueViewTests::test_admin_queue_shows_required_columns_and_simulated_mark_paid`
- [x] Mark paid: records bank reference and date; demo button generates `DEMO-<id>` — `wallet/tests.py::AdminProcessingTests::test_t22_mark_paid_records_demo_reference_and_second_click_changes_nothing` and `test_mark_paid_live_mode_needs_bank_reference_and_rejects_wrong_states`; HTTP UI proof in `wallet/tests_views.py::AdminPayoutQueueViewTests::test_admin_queue_shows_required_columns_and_simulated_mark_paid` and `T01FullPurchasePayoutChainTests::test_t01_otp_cart_pay_received_payout_request_and_admin_mark_paid`
- [x] Mark paid is row-locked and idempotent; second click changes nothing (T-22) — `wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t22_two_simultaneous_mark_paid_clicks_record_paid_once` and the sequential/idempotency assertions above
- [x] Mark failed (bank return): `X` returns to available with a note — `wallet/tests.py::AdminProcessingTests::test_mark_failed_after_paid_returns_money_with_note`; HTTP version and failed-status note visible to seller in `wallet/tests_views.py::AdminPayoutQueueViewTests::test_admin_queue_shows_required_columns_and_simulated_mark_paid`
- [x] Unique `payout_ref` per request — per-request `PO-…` reference from `wallet.services._new_payout_ref`, DB `UNIQUE` constraint, exercised in `test_t21_request_preconditions_minimum_available_and_open_request` and the T-21 concurrency test
- [x] Every payout action in the Audit Log — `wallet/tests.py::AdminProcessingTests::test_every_payout_action_is_in_the_audit_log_with_reason` (`payout.requested`, `payout.paid`, `payout.rejected`, `payout.failed`) and `ValidationAndCryptoTests::test_details_change_and_approval_are_audited_with_reasons` (`payout_details.submitted`, `payout_details.approved`, `payout_details.changed`); reasons mandatory
- [x] Tests: T-01, T-20, T-21, T-22, T-28, AC-09 — T-01 e2e in `wallet/tests_views.py::T01FullPurchasePayoutChainTests::test_t01_otp_cart_pay_received_payout_request_and_admin_mark_paid`; T-20 release in `orders/tests_fulfilment.py`, `wallet/tests_t20.py` (dedicated Received + auto-complete tests with an open payout hold) and `test_ac09_seller_with_several_transactions_including_one_refunded`; T-21/T-22/T-28 and AC-09 tests named above; AC-02 payout lines covered by the same suite. AC-09 line-by-line table (with the P1 dispute line unticked): `AC09_EVIDENCE.md`; new line-evidence test `wallet/tests_ac09.py`; explicit AC-02 tests `wallet/tests_ac02.py`.

## Reports and demo tooling (F-16, F-17)

> **Status 2026-12-02: PARTLY DONE — only the seeded demo data exists.** The report
> pages, Demo Controls page, reset button and mock-refund switch are **NOT STARTED**
> (they are Phase 9 work); the three seed-data items below were verified by running
> `manage.py seed_demo` on a fresh database.

**Reports** — all items below unticked: no seller report pages, admin dashboard,
queues, audit-log search or orders/payments page exist. **BLOCKED BY Phase 9** (and by
Phases 4–8 for the data they would display).

- [x] Seller: orders list with status, `P`, `C`, `S` — `/sell/orders/` (`orders/views.py::seller_orders`, `templates/orders/seller_orders.html`), tested in `wallet/tests_seller_reports.py` (step 1, commit `0484c50`)
- [x] Seller: wallet summary and payout requests with status and bank reference — `/sell/wallet/` (`wallet/views.py`, `templates/wallet/seller_wallet.html`), tested in `wallet/tests_seller_reports.py` and `wallet/tests_views.py`
- [x] Seller report totals equal ledger totals for that `seller_id`; tampering with `seller_id` returns only own data (AC-10) — `wallet/tests_seller_reports.py::test_ac10_totals_match_ledger_and_tampered_seller_id_is_ignored`
- [x] Admin dashboard: completed sales volume, earned commission and fees, pending fees, gateway fees, net revenue, refunds, escrow balance — `/manage/reports/` (`reports/services.py`, `templates/reports/financial_dashboard.html`), formulas and reconciliation in `PROGRESS.md`, `reports/tests.py` (step 2, commit `7aa49d5`)
- [x] Admin queues: unknown payments, `refund_failed`, payout requests; per-seller balances — **DONE (2026-12-18):** `/manage/refunds/` lists failed refunds with reasoned retry; `/manage/payouts/` lists payout requests with per-seller wallet totals/approval state; `/manage/orders/#unknown-payments` lists unknown payments with per-payment real-inquiry retry (`orders/tests_admin.py`, step 3); `/manage/reports/` consolidates queues and per-seller balances (`reports/tests.py`)
- [x] Audit Log search and filter — **DONE (2026-12-18):** `/manage/audit/` (`reports/audit.py::audit_log_search`), actor/action/entity/Jalali date/free-text filters, 30/page, read-only and admin only, outputs redacted (no plaintext national ID/IBAN/key); `reports/tests_audit.py` (step 4, commit `0514cd0`)
- [x] Admin orders and payments page shows the three status axes and event history — `/manage/orders/` with axis/seller filters, pagination, order status history, payments and payment events; `orders/tests_admin.py` (step 3, commit `79a92e2`)

**Demo tooling (mock mode only)**

- [x] Demo Controls page: default scenario, run jobs now, timer overrides, link to Dev Inbox — **DONE (2026-12-18):** `/demo/controls/` mock+admin only (404 otherwise), scenario/refund-mode/timer switches persisted in `demo.setting`, Run jobs now calls the five real `JOBS`, S10 button calls the real callback endpoint, links to `/dev/inbox/` and `/mock-gateway/`; `core/tests_demo_controls.py` (step 5, commit `8358133`); reset button is step 6
- [x] Demo timers: TTL 3 min, SLA 5 min, auto-complete 5 min, jobs every 15 s, reconciliation every 30 s — **DONE (2026-12-18):** defaults seeded into mock-only `demo.setting` (`seed_demo`, 3/5/5 minutes) and editable from Demo Controls; `core/settings_reader.py` applies them only in mock mode; `core/tests_demo_controls.py::TimerOverrideTests` proves real deadlines and live-mode refusal; scheduler intervals unchanged (15 s / 30 s)
- [x] Buttons for forged callback (S10) and amount tamper toggle — **PARTIAL (2026-12-18):** S10 forged-callback button on `/demo/controls/` hits the real `/payment/callback/`, shows rejection and writes `security.forged_callback` (`core/tests_demo_controls.py::ForgedCallbackAndJobsTests`); S9 amount tamper is **P1 and not built** (left partial by instruction)
- [x] `MOCK_REFUND_MODE` switch: success, delayed, fail — **DONE (2026-12-18):** Demo Controls switch persists the mode in `demo.setting`; `payments/mock_service.py` consumes it (env var still wins) and `refunds` flows use the same adapter; proven end to end with real refund outcomes in `core/tests_demo_controls.py::ScenarioAndRefundModeTests`
- [x] Seed data: admin 0900 000 0000, buyers 0001 to 0003, sellers 0011 (Glow Room), 0012 (Midnight Bites), 0013 (pending) — evidence 2026-12-02: `seed_demo` on a fresh database produced `users=8` with exactly those roles/stores; pending seller `09000000013` stays `pending_review`.
- [x] Categories: Cosmetics, Food, Clothing, Handmade — evidence 2026-12-02: fresh seed produced `categories=4` with those names.
- [x] About 8 products including "Last Item Demo" with stock 1, one out of stock, one inactive — evidence 2026-12-02: fresh seed produced `products=8`; `core/tests_seed.py` asserts the stock-1, stock-0 and inactive rows.
- [x] Seller 0011 starts with available balance above the minimum payout — `core/management/commands/seed_demo.py::_ensure_demo_wallet_balance` runs a real order for buyer `09000000001` and seller `09000000011` through cart, checkout, mock gateway S1, callback verify, accept, ready and buyer completion; no ledger row is hand-inserted. Evidence: `core/tests_seed.py::SeedDemoTests::test_demo_wallet_balance_comes_from_a_real_completed_order` (available > 500,000, pending/hold/paid-out 0, ledger matches, one `payment_paid` and one `order_completed` transaction) and `test_second_run_does_not_recreate_or_move_wallet_money` (second run moves nothing, `created this run: none`, `demo_wallet=1`).
- [x] Reset restores seed data in one click - **DONE (2026-12-18):** POST `/demo/controls/reset/` (mock+admin only, typed confirmation `RESET-DEMO` + reason + CSRF) runs the transactional `core/demo_reset.py::reset_demo_data`: locks tables, temporarily disables only the three append-only tables' USER triggers inside the mock-only transaction and immediately re-enables them, plain FK-ordered DELETEs (no `TRUNCATE ... CASCADE`), restores 8 system settings, calls the real `seed_demo` (real-order wallet balance) and writes `demo.reset` Audit Log row; re-logins the same admin phone or logs out if not seeded. Evidence: `core/tests_demo_reset.py` (5 tests) dirty→fresh semantic equality, second reset no semantic change, refusal paths, rollback, triggers re-armed; commit `e631965`.
- [x] T-36: with `PAYMENT_MODE=live`, mock URLs, Demo Controls and Dev Inbox return 404 — evidence 2026-12-13: `payments/tests_phase4_named.py::test_t36_live_mode_mock_gateway_and_dev_inbox_are_404` asserts 404 for the five mock endpoints (request/pay/verify/inquire/refund) and `/dev/inbox/`; `/demo/controls/` is a 404 because the Demo Controls page does not exist before Phase 9.

## Cross-cutting: security, privacy and non-functional requirements

**Security**

*Re-checked 2026-12-02: `scripts\check_db_guards.sql` was run live and all six
immutability triggers plus `stock_bounds` and `one_paid_payment_per_order` were confirmed.*

- [x] Input validation, output encoding (XSS), parameterized queries only (SEC-04) — evidence 2026-12-02: Django forms and service-layer checks; `catalog/tests.py::test_xss_escaped`; every raw SQL statement uses `%s` parameters — the only string-built SQL fragments are two fixed column names (`p.name`, `s.name`) in `catalog/views.py:229-230`, with user input still in `%s` parameters.
- [x] HTTPS and HSTS outside local development (SEC-06) — evidence re-verified 2026-12-02: `config/settings.py:22-25` sets `SECURE_SSL_REDIRECT`, one-year HSTS (with subdomains/preload) and secure session/CSRF cookies when `DEBUG` is off; `core/tests_security.py` checks both values.
- [ ] Callback endpoint rate limited and discloses nothing (SEC-07) — **BLOCKED BY Phase 4**: no callback endpoint exists yet.
- [ ] Mock endpoints exist only when `PAYMENT_MODE=mock` (SEC-07) — **PARTIAL**: the Dev Inbox route is registered only when `DEV_INBOX_ENABLED` is on (default: mock only), and `core/startup.py` refuses to start in live mode with mock switches or demo overrides. Payment mock endpoints are **BLOCKED BY Phase 4**.
- [x] Idempotency through unique keys and DB constraints on every financial operation (SEC-08) — checkout/payment idempotency (T-04/AC-04), refund `order:<id>:full` UNIQUE key (T-17, PostgreSQL concurrency), and Phase 8 payouts: unique `payout_ref`, `one_open_payout_per_seller` partial unique index plus profile row lock for requests, and row-locked idempotent mark-paid (T-21/T-22 PostgreSQL barrier tests in `wallet/tests_concurrency.py`; sequential repeat tests in `wallet/tests.py`).
- [x] Audit Log cannot be edited or deleted from the app (SEC-09) — evidence 2026-12-02: `core/migrations/0001_initial.py` creates `audit_log_immutable`, `audit_log_no_truncate` and the `forbid_change()` trigger; `scripts\check_db_guards.sql` proved live that UPDATE and DELETE are rejected; `write_audit()` only INSERTs.
- [x] Alerts logged for repeated failed payments, frequent IBAN changes, many refunds (SEC-11) — **met 2026-12-18 (Phase 8 STEP 0b item 10):** `core/alerts.py` defines named design constants (not PRD facts): payout-details changes **> 3 in 24h per seller**, failed payments **> 3 in 24h per buyer**, refunds **> 5 in 24h platform-wide**; each writes an `audit_log` row `security.alert.*` with only counts/threshold/window and a dedupe key (no personal data). `core/tests_alerts.py` pins each strict `>` boundary, dedupe, no personal/financial data, and the admin-only list on `/manage/orders/` (the Phase 9 financial dashboard will use the same list helper).
- [ ] At least two admin accounts planned for live mode (SEC-09) — **not done as written**: `seed_demo` creates two *mock-mode demo* admins (`09000000000`, `09000000009`), verified 2026-12-02, but there is no live-mode admin bootstrap and no two-admin separation of duties. **BLOCKED BY Phase 9** for the demo tooling and by deployment work for live mode.

**Privacy**

- [x] Phone numbers, rooms and identity never on public pages (PRV-01) — evidence 2026-12-02: I searched the public templates (`templates/`, `templates/catalog/`) and found no `dorm`, `room`, `identity`, `national` or `delivery_contact` fields; the seller application status page shows status/reason/date only, and `catalog/tests.py::test_prv01_dorm_hidden` asserts the dorm value never appears on the public or non-admin responses it checks. Phone numbers appear only on admin-gated pages (e.g. admin sessions). **Caveat:** this is a code/template check, not a full penetration test.
- [x] Delivery info only to the order's parties from `accepted` (PRV-02) — `buyer_order_detail` reveals `store.delivery_instructions`/`delivery_contact` only to the owning buyer and only from `accepted`; the seller owns the values through their store. `orders/tests_fulfilment.py` proves an unrelated buyer gets 404 and the pre-accept page omits them.
- [x] Seller reports show only the buyer's display name (PRV-04) — **DONE (2026-12-18):** `/sell/orders/` and `/sell/wallet/` show buyer display name with `—` fallback and never phone/`buyer_note`; `wallet/tests_seller_reports.py::test_prv04_buyer_display_name_only_never_phone`
- [x] Rules page and plain-language notice of data collected (PRV-06, BR-41) — evidence 2026-12-02 re-check: `/rules/` renders `templates/rules.html` (data notice, cancellation/refund table, delivery/privacy text), linked from the footer in `templates/base.html`; `core/tests_rules.py` passes.

**Non-functional**

- [x] Persian RTL on every screen; Jalali dates; times stored in UTC, shown in Asia/Tehran (NFR-01) — evidence 2026-12-02: `config/settings.py` has `TIME_ZONE = 'Asia/Tehran'` and `USE_TZ = True`; every template except `base.html` extends it (checked by scanning all templates) and `base.html` declares `lang="fa" dir="rtl"`; no template prints a raw `created_at`/`updated_at` — the Jalali filter is used in home, search, product detail, seller products and admin applications.
- [ ] Works on phone width in current Chrome, Safari, Firefox (NFR-02) — **unticked 2026-12-02**: CSS media queries exist, but no real browser was used and Playwright/Selenium is not installed. Same status as the Phase 0 phone-width item.
- [ ] Keyboard-operable checkout and payment-result pages, labels and contrast (NFR-08) — **PARTIAL, updated 2026-12-13:** the checkout and payment-result pages now exist; skip link, visible `:focus-visible` outline, labels on hand-written inputs, `aria-live` messages, `role="alert"` errors and `scope="col"` table headers are in place (`core/tests_accessibility.py`, 5 tests). A real keyboard/screen-reader/contrast-tool pass has not been done.
- [x] Backup taken before each demo and restore tested once (NFR-07) — evidence re-run 2026-12-02: `scripts/backup_db.ps1` and `scripts/restore_db.ps1`; `scripts/test_restore.ps1` dumped the database, restored it into `dorm_marketplace_restore_test`, compared **39 tables and 8 `system_setting` rows**, then dropped the scratch database (`PASS: backup -> restore -> verify`). Note: run it as `& .\scripts\test_restore.ps1`; redirecting its stderr makes PowerShell treat a harmless `dropdb` NOTICE as a failure.
- [x] Logs contain no OTPs, secrets or card data (NFR-06) — evidence re-checked 2026-12-02: `core/logging_filters.py` masks phones/card numbers/OTP values in messages and exception text; `core/tests_logging.py` (8 tests) forces a failure containing a phone and code and asserts neither reaches the log.

## P0 test gate

Evidence for each test is a database, ledger or log record, not only a screen.
**Status 2026-12-17:** T-01, T-02, T-03, T-04, T-05, T-06, T-07, T-13, T-14, T-15, T-16,
T-17, T-18, T-20, T-21, T-22, T-23, T-27, T-28, T-32, T-34, T-36 and T-37 are covered
(Phases 3–8). The remaining ticks are in the AC rows/reports/Demo Controls (**Phase 9**)
and P1; none is faked.

- [x] T-01 Full purchase, from OTP login to admin marking the payout paid — **met 2026-12-17:** `wallet/tests_views.py::T01FullPurchasePayoutChainTests::test_t01_otp_cart_pay_received_payout_request_and_admin_mark_paid` drives real OTP login, cart add, checkout, mock gateway S1, callback verification, seller accept/ready, buyer Received, payout details/approval, payout request, admin mark-paid and final wallet/history/ledger/Audit Log evidence.
- [x] T-02 Concurrent last-unit purchase, 100 scripted runs — evidence 2026-12-03: `inventory/tests_concurrency.py`; actual output **`T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`** Uses two threads with a barrier racing one unit of "Last Item Demo"; each run asserts one success, one failure, `stock_reserved == 1`, `stock_reserved <= stock_on_hand`, one active reservation and one `reserve` movement. The test fails if the DB is not PostgreSQL.
- [x] T-03 Reservation expiry — evidence 2026-12-03: `inventory/tests_expiry.py::test_t03_expiry_frees_stock_cancels_order_and_writes_movement` (status `expired`, stock freed, order `cancelled`, `StockMovement`), plus idempotency, still-inside-TTL and in-flight-payment tests. Scheduler wiring added 2026-12-13: `core/tests_scheduler.py::test_phase5_and_phase6_jobs_are_registered_with_real_functions`.
- [x] T-04 Failed payment then retry — evidence 2026-12-13: `payments/tests_phase4_named.py::Phase4NamedPaymentTests::test_t04_t34_s2_decline_then_retry_pays_exactly_once` (decline keeps the one reservation, retry pays once, one commit, stock 4/0) and `payments/tests_jobs.py::LedgerPaymentEventTests::test_t04_decline_then_retry_posts_exactly_one_ledger_set` (exactly one zero-sum ledger set; the declined attempt posts nothing).
- [x] T-05 Same callback sent 5 times — evidence 2026-12-13: `payments/tests_callback.py::test_t05_same_callback_five_times_pays_exactly_once` (one `paid`, one verify, one commit, one history row, one audit row, stable page).
- [x] T-06 Forged callback — evidence 2026-12-13: `payments/tests_callback.py::test_t06_forged_callback_is_rejected_with_a_security_event` (fixed 404, one `security.forged_callback` row, zero state change).
- [x] T-07 User never returns; job sets `awaiting_seller` — evidence 2026-12-13: `payments/tests_jobs.py::ReconciliationJobTests::test_t07_user_never_returns_is_reconciled_to_awaiting_seller` (gateway paid, browser return withheld; `inquire` moves the order to `awaiting_seller` with one zero-sum ledger set, and a second pass is a no-op).
- [x] T-13 Seller rejection — **met 2026-12-16:** `refunds/tests_flow.py::SellerAndAdminCancellationTests::test_seller_reject_returns_stock_then_poll_refunds_and_reverses_commission` proves `rejected`, mandatory reason, stock returned, `refund_pending` then `poll_refunds` produces `refunded`, full `Refund` row, one zero-sum ledger set with `gateway_cash -A`, `seller_pending +S`, `platform_fees_pending +(C+B)`, gateway fee expense unchanged, zero commission earned and a second poll no-op.
- [x] T-14 Seller SLA expiry — **met 2026-12-16:** `orders/tests_fulfilment.py::FulfilmentJobTests` proves cancellation/history/stock return; `refunds/tests_flow.py::SellerAndAdminCancellationTests::test_sla_expiry_cancels_and_poll_refunds_exactly_once` proves `refund_pending` then the polling refund and one ledger set.
- [x] T-15 Buyer cancel at each stage — **met 2026-12-16:** `refunds/tests_flow.py::BuyerCancellationRuleTests` proves free cancel in `pending_payment` (no Refund row), full refund in `awaiting_seller`, 409 after `accepted`/`ready_for_handover`/`completed`, the detail page only showing the cancel form in the two allowed stages and pointing to the seller contact after `accepted`.
- [x] T-16 Failed refund — **met 2026-12-16:** `refunds/tests_flow.py::FailedRefundQueueTests::test_failed_refund_lands_in_the_admin_queue_and_the_ui_never_says_refunded` runs `MOCK_REFUND_MODE=fail`, asserts `refund_failed`, no ledger row, buyer UI shows failure and never "refunded", the admin queue lists the row, blank retry reason is 400, and a successful reasoned retry confirms through the adapter once.
- [x] T-17 Duplicate refund request — **met 2026-12-16:** unique `order:<id>:full` key in `refunds/services.py`; `refunds/tests_flow.py::FailedRefundQueueTests::test_phase6_refund_pending_orders_are_claimed_once` and `refunds/tests_concurrency.py` prove one `Refund` row and one ledger set on repeated and concurrent confirmation.
- [x] T-18 Commission math on 20 boundary amounts, ledger sums to zero — evidence 2026-12-13: `ledger/tests.py::T18CommissionLedgerTests` runs 40 boundary cases (20 amounts × `b = 0/100`), asserts `A = P + B`, `A = S + C + B`, `S = P − C`, and every ledger transaction sums to zero; `Ac08WorkedExampleTests` proves the PRD worked example.
- [x] T-20 Wallet release by Received and by auto-complete — evidence 2026-12-15: `orders/tests_fulfilment.py` proves `post_order_completed` moves `S` from `seller_pending` to `seller_available` and the fees from pending to earned exactly once on both release paths (`ledger/tests.py` and the completion tests). Phase 8 extended T-20 with a live payout hold (`wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`).
- [x] T-21 Payout request: double click, over limit, second open request — **met 2026-12-17:** `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_t21_request_preconditions_minimum_available_and_open_request` and `test_sequential_double_click_creates_one_request`; two-thread PostgreSQL barrier test `wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t21_two_simultaneous_payout_requests_create_exactly_one` (one success, one `WalletError`, one payout, one ledger set, available never negative).
- [x] T-22 Admin payout: mark paid twice, reject, bank return — **met 2026-12-17:** `wallet/tests.py::AdminProcessingTests::test_t22_mark_paid_records_demo_reference_and_second_click_changes_nothing`, `test_reject_payout_requires_reason_and_returns_x_to_available`, `test_mark_failed_after_paid_returns_money_with_note`; HTTP `wallet/tests_views.py::AdminPayoutQueueViewTests::test_admin_queue_shows_required_columns_and_simulated_mark_paid`; PostgreSQL barrier `wallet/tests_concurrency.py::WalletPayoutConcurrencyTests::test_t22_two_simultaneous_mark_paid_clicks_record_paid_once` (one paid ledger set and one audit row).
- [x] T-23 Seller A cannot read seller B's data on any endpoint — **met 2026-12-17:** `catalog/tests.py` (seller product/image endpoints), `orders/tests_fulfilment.py::EndpointIsolationTests` (seller order endpoints; wrong roles 404, dashboard excludes B), `refunds/tests_flow.py::Phase7EndpointIsolationTests` (cross-buyer cancel and admin endpoints 404), plus Phase 8 `wallet/tests_views.py::WalletIsolationAndVisibilityTests::test_t23_seller_pages_show_only_that_sellers_data` (seller A page shows only A's orders, payouts, entries, masked details; B's page and `?seller_id=A` query attempt show only B), `test_t23_other_roles_get_404_on_seller_and_admin_wallet_pages` (buyer/seller/admin separation and anonymous redirect, no state change) and `test_t23_seller_b_cannot_change_seller_a_details_or_request_for_a`; read helpers in `wallet/tests.py::WalletDerivationMultiTransactionTests::test_seller_read_helpers_return_only_that_sellers_rows`.
- [x] T-27 Auto-complete — evidence 2026-12-15: `orders/jobs.py::auto_complete_orders` completes a `ready_for_handover` order past `auto_complete_at` exactly once; `orders/tests_fulfilment.py::FulfilmentJobTests` and `orders/tests_fulfilment_concurrency.py` prove it (second run changes nothing), and the completion posting releases the wallet once.
- [x] T-28 Payout without approved IBAN; IBAN change while a request is open — **met 2026-12-17:** `wallet/tests.py::PayoutPreconditionsAndT28Tests::test_t28_payout_without_approved_iban_rejected_with_clear_message` and `test_t28_iban_change_blocked_while_request_open_then_needs_reapproval`; HTTP proof in `wallet/tests_views.py::PayoutDetailsAndT28ViewTests::test_t28_ui_details_change_blocked_while_open_and_needs_reapproval` (details form hidden/blocked while open, direct POST refused, change returns to pending approval, Audit Log entry).
- [x] T-32 Lost callback recovered by the reconciliation job — evidence 2026-12-13: `payments/tests_jobs.py::ReconciliationJobTests::test_t32_lost_callback_s5_is_found_by_inquire_and_paid` (S5 pays gateway-side with no shop callback; `inquire` sets `paid`, the order `awaiting_seller`, stock committed and one zero-sum ledger set).
- [x] T-34 Decline, cancel and abandon scenarios — evidence 2026-12-13: `test_t04_t34_s2_decline_then_retry_pays_exactly_once`, `test_t34_s3_user_cancel_fails_the_attempt_and_allows_retry` and `test_t34_s4_abandoned_payment_waits_for_the_phase5_ttl_release` prove S2/S3/S4; `payments/tests_jobs.py::ReconciliationJobTests::test_t34_s4_abandoned_payment_fails_then_ttl_releases_stock` proves the reconciliation marks S4 `failed(abandoned)` and the expiry job then releases the reservation and cancels the order.
- [x] T-36 Live-mode lockout returns 404 on mock URLs — evidence 2026-12-13: `payments/tests_phase4_named.py::test_t36_live_mode_mock_gateway_and_dev_inbox_are_404` asserts 404 for request/pay (GET+POST)/verify/inquire/refund and `/dev/inbox/` under `PAYMENT_MODE=live`, with the payment still `initiated` and no new events. (The PRD's "Demo Controls" page does not exist before Phase 9; `/demo/controls/` is a 404.)
- [x] T-37 OTP rules and identical responses — evidence 2026-12-02: `accounts/tests_flows.py` covers expired OTP, resend cooldown, five wrong attempts and identical responses for registered/unregistered numbers; `accounts/tests_auth.py` covers validation. All pass.
- [ ] AC-01 to AC-10 and AC-12 pass for all P0 items - **PARTIAL, updated 2026-12-18:** Phase 8 closes the payout lines: AC-02 seller-onboarding/payout-details lines (`wallet/tests.py::ValidationAndCryptoTests::test_iban_requires_ir_24_digits_and_iso13616_check_digits`, `wallet/tests_ac02.py` four named `test_ac02_*` tests) and AC-09 wallet/payout lines except the P1 `disputed` line (`AC09_EVIDENCE.md`; `wallet/tests_ac09.py`, `wallet/tests_t20.py`, `wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`, `AdminProcessingTests`, `wallet/tests_concurrency.py`, T-01 e2e). AC-01's security-event row for authenticated plain role mismatches is covered by `accounts/tests_role_mismatch.py` (`security.role_mismatch`, same 404, no personal data; anonymous redirects with no row). Earlier AC-04/05/07/08 lines remain covered. **Still open:** AC-05 P1 overpayment/expiry lines; AC-09 P1 dispute line; AC-10 report pages and AC-12 demo controls (**Phase 9**); AC-11 settings (**P1**).

## Demo rehearsal and definition of done

**Rehearse the script (PRD 12.7), at least twice end to end**

*Status 2026-12-17: **not yet rehearsed end to end**. Steps 2–6 and 8–10 are built and tested
(Phases 3–8); reports and Demo Controls (Phase 9) are still missing, so step 7's "run jobs now", 8's buttons and 11 stay blocked. Every step stays
unticked until the G4 end-to-end rehearsal is actually run.*

- [ ] 1 Seller login via Dev Inbox; approve seller 0013 as admin — **PARTIAL**: OTP login works for all three roles and admin seller approval exists; the full flow with the seeded pending seller has not been rehearsed end to end. **BLOCKED BY nothing** for the existing part; the interactive demo is a manual pass.
- [ ] 2 Buyer browses, adds to cart, shows the price breakdown — **BUILT (Phase 3/4):** cart and checkout pages exist and their tests pass; the item stays unticked only as part of the unrun G4 end-to-end demo.
- [ ] 3 Pay with S1; show `awaiting_seller`, wallet pending, ledger rows — **BUILT (Phase 4/5):** payment verify, state machine and the paid ledger posting exist and their tests pass; unticked only as part of the unrun G4 demo.
- [ ] 4 Accept, ready, delivery info, Received; wallet available; fees earned on dashboard — **BUILT (Phase 6):** order states, seller dashboard, completion posting and delivery info exist and their tests pass; the Phase 8 wallet page now shows the released balance and per-order commission/net (`wallet/tests_views.py::T01FullPurchasePayoutChainTests`); unticked as part of the unrun G4 demo.
- [ ] 5 Payout: identity and IBAN, admin approval, request, mark paid, reference visible — **BUILT (Phase 8):** `/sell/wallet/`, `/manage/payouts/`, encrypted details, approval, request, simulated mark-paid with `DEMO-<id>` reference, ledger/audit evidence tested in `wallet/tests_views.py::T01FullPurchasePayoutChainTests::test_t01_otp_cart_pay_received_payout_request_and_admin_mark_paid`; unticked only as part of the unrun G4 end-to-end demo.
- [ ] 6 S2 then retry; S3; S4 and wait 3 minutes for release — **BUILT (Phase 4/5):** mock scenarios, TTL and the expiry job exist and their tests pass; unticked as part of the unrun G4 demo.
- [ ] 7 S5 lost callback, "under review", run jobs now, paid — **BUILT (Phase 4/5) except "run jobs now"**, which is **BLOCKED BY Phase 9**; reconciliation is tested and the scheduler runs live.
- [ ] 8 S6 duplicate callback and S10 forged callback — **BUILT (Phase 4):** both are tested; the Demo Controls buttons remain **BLOCKED BY Phase 9**.
- [ ] 9 Two browsers buy "Last Item Demo"; one succeeds — **PROVEN by T-02/AC-03** (`inventory/tests_concurrency.py`); the item stays unticked only as part of the unrun G4 demo.
- [ ] 10 Seller rejects a paid order; refund; then `MOCK_REFUND_MODE=fail` shows `refund_failed` in the admin queue — **BUILT (Phase 7):** rejection leaves `refund_pending`, `poll_refunds`/`request_refund` refunds through the adapter, failed mode lands in `/manage/refunds/`, and the buyer UI never says refunded; tests `refunds/tests_flow.py` pass. Unticked only as part of the unrun G4 end-to-end demo.
- [ ] 11 Reports: seller wallet and admin dashboard escrow figures — **PARTIAL:** the seller wallet page and admin payout queue exist (Phase 8), but the seller/admin reports and financial dashboard are **BLOCKED BY Phase 9**.

**Before the day**

- [x] Database backup taken and restore tested — evidence re-run 2026-12-02: `scripts/test_restore.ps1` passed with **39 tables and 8 `system_setting` rows** restored into a scratch database (`PASS: backup -> restore -> verify`).
- [x] Reset demo data works from Demo Controls - **DONE (2026-12-18):** `/demo/controls/` reset form (mock+admin only, exact typed confirmation + reason + CSRF) calls the transactional mock-only `reset_demo_data` service, restores a fresh `seed_demo` semantic state, re-arms append-only triggers, writes the `demo.reset` Audit Log row, and is idempotent on a second run; `core/tests_demo_reset.py` (5 tests, commit `e631965`). No `TRUNCATE ... CASCADE`, no trigger/constraint weakened or dropped. (The unrun G4 rehearsal itself remains unticked as a manual/team item.)
- [ ] Second laptop or device tried for the two-browser step — **not done**; this is a manual device test and I could not verify it.
- [ ] Everyone on the team can explain which parts are real (verification, ledger, escrow) and which are simulated (card entry, SMS, bank transfer) — **not done**; it needs the team. OTP login, catalog, seller approval, checkout, mock payment verify, the ledger postings through completion, refunds and payouts, and the five jobs are real; bank-transfer marking is simulated (`DEMO-<id>` in mock mode, real reference required in live mode), reports and Demo Controls are not built yet.

**Done means**

- [ ] All P0 tests and acceptance criteria pass with recorded evidence — **BLOCKED BY Phase 3–9**: only T-37 is fully covered today.
- [ ] **Gate G4:** script runs with no manual database edits — **BLOCKED BY Phase 9**: the demo script cannot run yet.
- [ ] PRD and code agree; any change made while building is written back into the PRD — **not verified as a process**; one known divergence (404 vs AC-01 security-event row) is recorded in `PRD.md`.

## P1 backlog and post-project items

*Status 2026-12-02: **not started**. P1 cannot start until gate G3 (a working paid
purchase/ledger/refund path) is passed, which needs Phases 3–7. Every item below stays
unticked.*

**P1, in suggested order** (only after gate G3 and the week-9 items)

- [ ] F-20 In-app notifications: new paid order, status changes, SLA warning at 75% — **BLOCKED BY Phase 3–7** (no orders/jobs) and by P1 itself.
- [ ] F-21 Disputes while `ready_for_handover`, admin decision (T-26) — **BLOCKED BY Phase 6** (no order states).
- [ ] F-22 Admin settings UI with change history (T-19, T-38, AC-11) — **BLOCKED BY P1**; only the read-only settings reader exists.
- [ ] F-23 Sorting and "in stock only" filter — **BLOCKED BY P1**; the catalog does not have it today.
- [ ] F-24 Late-payment re-reserve and surplus payment handling (T-10, T-11, T-12) — **BLOCKED BY Phase 3–5**.
- [ ] F-25 Transaction history pages for buyer, seller and admin — **BLOCKED BY Phase 4–8**.
- [ ] F-26 Daily reconciliation report, Invariant Checker, data-health page (T-24, T-25) — **BLOCKED BY Phase 4–5**.
- [ ] F-27 CSV export for seller reports — **BLOCKED BY Phase 9**.
- [ ] F-28 Admin deactivation of stores and products (T-29) — **BLOCKED BY P1**; no admin deactivation action exists.
- [ ] Extra mock scenarios S7, S8, S9, S11 (T-08, T-09, T-33) — **BLOCKED BY Phase 4**.
- [ ] Load test with 50 concurrent checkouts (T-30) — **BLOCKED BY Phase 3–4**.

**Post-project, only if you go live**

*Status 2026-12-02: **not started** — these are business/legal/deployment actions, not code.*

- [ ] OD-14 Legal and tax owner decided with an accountant or lawyer — **outside the repo; I could not verify it.**
- [ ] OD-15 Dormitory rules and handover locations confirmed — **outside the repo; I could not verify it.**
- [ ] Written answers from 2 or 3 providers to PV-01 to PV-10, especially PV-09 on holding funds — **outside the repo; I could not verify it.**
- [ ] e-Namad, tax code, owner identity verification, settlement bank account — **outside the repo; I could not verify it.**
- [ ] Real adapter in sandbox first; mock kept for tests only — **BLOCKED BY Phase 4** (no adapter exists).
- [ ] Real SMS provider; live timers restored — **not started**: only the mock SMS/dev-inbox adapter exists.
- [ ] Minimum order and commission rechecked against the real tariff — **outside the repo; the seed uses 500 bps and 100,000 rial, which are design values, not verified market values.**
- [ ] Pilot T-31: one real payment, one refund, one payout, all matched across gateway panel, ledger and bank — **BLOCKED BY Phase 4–8**.
