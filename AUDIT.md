# AUDIT.md — Dorm Marketplace code audit

Auditor: OpenCode agent (MiMo). Original date: 19 Nov 2026.
**Re-verified and revised in place: 2–3 Dec 2026** (branch `docs/truthful-update`).
Scope: investigate, run existing tests, document. **No application code was changed — only documents.**
The original audit is kept below; every fact that changed since 19 Nov is corrected in place and marked with the 2 Dec 2026 re-check.

---

## STEP 1: Understand the project

### 1.1 Phase checklist — FOUND

The phase checklist is **`Checklist.md`** in the project root ("Dorm Marketplace Build
Checklist", dated Nov 3 2026, @Bahar). It turns **PRD v0.4** into tickable work with four
gates (G1 Login, G2 Stock, G3 Payment, G4 Demo).

Supporting documents (all in project root):

| File | What it is |
|---|---|
| `PRD.md` | Product Requirements v0.4 — 17 P0 features (F-01..F-17), 9 P1, business rules (BR-xx), acceptance criteria (AC-xx), test list (T-01..T-38) |
| `Checklist.md` | The phase checklist (this audit's "phases") |
| `architecture-dorm-marketplace-v1.md` | Architecture v1.0 — modular monolith, module boundaries, ledger, state machine |
| `database.md` | Full PostgreSQL schema DDL, constraints, triggers, views, seed data |
| `tech-stack.md` | Tech stack proposal v1.0 |
| `BRANCHING.md` | 6-line branching rule (main + feature branches + PRs) |
| `TEAM.md` | Team roles — **all three areas still say `unassigned`**; the file now lists names found in the repo but assigns no role |
| `verification-report.md` | A previous verification pass (A–H table); sections D/F/G marked NOT TESTED |
| `DEMO_RUNBOOK.md` | Demo steps and the commands that were verified on 20 Nov 2026 (added after the baseline) |
| `PROGRESS.md` | Work log; its top section is the 2 Dec 2026 re-verification |

On 2 Dec 2026 `Checklist.md` was revised phase by phase against the code and a fresh
test run. Checkboxes below refer to that revised file; the original "mixed state" note
(only Phase 0 + catalog ticked) is obsolete.

### 1.2 Tech stack (verified from code, not just docs)

| Layer | Actual (in code) | Doc says |
|---|---|---|
| Language | Python 3.13 (venv, `__pycache__` tags) | Python 3.13 ✓ |
| Framework | **Django 6.1.3** (`requirements.txt:2`) | tech-stack.md says **Django 5.2 LTS** ✗ mismatch |
| Database | **PostgreSQL** via `psycopg` 3.3.8; settings `postgresql` engine; `.env` → `dorm_marketplace` DB | PostgreSQL 17 (CI uses **postgres:18**) |
| Auth | **Updated 2026-12-22 (OD-01 reversed):** custom phone + self-created password. `AUTH_USER_MODEL = 'core.User'`, custom backend `accounts.backends.PhoneBackend`; `app_user.password` stores a salted Django hash; password validators with Persian messages; lockout/rate limits in `core/ratelimit.py`; optional mock-only OTP phone verification (own phone only); admin-issued one-time password reset. Server-side sessions (Django), 15-min cookie age. No SMS provider. | Deliberate divergence from PRD OD-01 recorded 2026-12-22; PRD updated to match |
| Frontend | Django templates + Bootstrap (RTL), self-hosted static in `static/`; Persian helpers `core/persian.py` (Jalali via `jdatetime`, digits via `persiantools`) | matches ✓ |
| Background jobs | APScheduler 3.11.3 + `core/management/commands/run_scheduler.py` | matches ✓ |
| Images | Pillow 12.1.1, `catalog/images.py` | matches ✓ |
| Testing | pytest 9.2.0 + pytest-django 4.14.0, `pytest.ini` | matches ✓ |
| Lint | ruff 0.17.3 (`.ruff_cache` present) | matches ✓ |
| Encryption | **`cryptography==51.0.1` is in `requirements.txt` since Phase 8**; national ID/IBAN use Fernet with `PAYOUT_ENCRYPTION_KEY` from the environment (placeholder in `.env.example`); missing key refuses to store details | tech-stack says use it ✓ (Phase 8) |
| HTTP client | **`httpx` NOT in requirements.txt** (gateway adapter needs it) | tech-stack says use it ✗ |
| Packaging | **No Docker / docker-compose** | tech-stack proposes Docker Compose ✗ |
| CI | `.github/workflows/ci.yml` — postgres:18 service, `ruff check`, `manage.py check`, migration drift check, migrate, `pytest`, on push/PR to `main` | workflow exists; **never executed** because there is no remote (re-verified 2026-12-02) |

Config comes from environment variables via `python-dotenv` (`config/settings.py:7-14`).
`.env` exists locally and is gitignored (`.gitignore:2`).

### 1.3 Folder structure in plain language

```
G:\E-com pr\
├── Checklist.md, PRD.md, database.md, architecture-*.md, tech-stack.md,
│   BRANCHING.md, TEAM.md, AUDIT.md, PROGRESS.md, PRESENTATION_NOTES.md,
│   DEMO_RUNBOOK.md, verification-report.md   → project documents (the plan + logs)
├── manage.py, pytest.ini, requirements.txt         → run/test entry points
├── config/        → Django project settings, URLs, WSGI/ASGI
├── core/          → cross-cutting app: custom User model, audit log, settings reader,
│                    Persian/Jalali helpers, dev inbox, scheduler command, seed command,
│                    startup guard, request context, template filters,
│                    raw-SQL schema (core/sql/schema.sql) applied by migrations
├── accounts/      → phone+OTP login, roles/permissions, seller-application mixins
├── catalog/       → categories, stores, products, images, search, seller/admin pages
├── templates/     → HTML templates (base + catalog + dev inbox + accounts + rules)
├── static/        → CSS/JS/fonts (Bootstrap RTL, self-hosted Vazirmatn)
├── scripts/       → Windows PowerShell backup/restore/test scripts + DB guard checks
├── private_uploads/   → product images (gitignored, outside static)
├── .github/workflows/ci.yml → CI
├── .env           → local secrets (gitignored)
└── OpenCodeTest/, _test_private_uploads/, .pytest_cache/, .ruff_cache/ → test artifacts
```

**Key architectural fact (superseded 2026-12-16):** the architecture doc proposes ~14
modules (`inventory`, `cart`, `orders`, `payments`, `ledger`, `refund`, `wallet`,
`reports`, `jobs`, `settings`, `audit`…). **As of the 2026-12-02 audit only three Django
apps existed: `accounts`, `catalog`, `core`.** Since then Phases 3–7 added `inventory`,
`cart`, `orders`, `payments`, `ledger` and `refunds` apps with models, services, views
and tests. Since 2026-12-17 Phase 8 also adds the `wallet` app (unmanaged models over the existing payout/wallet-view tables, state-only migration, services, views and tests). `reports` still has no app (Phase 9); jobs live in the existing apps' `jobs.py` / management command. Tables for later phases exist in
`core/sql/schema.sql` (reports…) but have **no application code** yet.

**Tables are `managed = False`** — Django does not own the schema; raw SQL in
`core/sql/schema.sql` is applied by migrations (`core/migrations/0001_initial.py`).
**Known drift (re-verified 2026-12-02):** `core/sql/schema.sql` also declares
`mock_gateway.mock_transaction`, but no migration creates it and it is absent from the live
database. Treat the migrations, not `schema.sql`, as the source of truth.
**Partly reconciled 2026-12-06 (Phase 4 step 4):** `payments/0001_create_mock_gateway`
now creates the `mock_gateway` schema and `mock_gateway.mock_transaction` (mock mode
only) and it exists on the dev DB; the migration is the source of truth.

---

## STEP 2: Audit each phase (verified in code, not checkboxes)

Status key: **DONE** = works end to end with evidence · **PARTIAL** = some
sub-items missing/half-finished · **NOT STARTED** = no code.

> Important framing (audited 2026-12-02; superseded by Phases 3–6, latest verified
> 2026-12-15): `Checklist.md` covers 14 sections. **At the audit date only the first
> three plus cross-cutting security/NFRs had application code.** The database *schema*
> for the whole project already existed (29 tables in `core/migrations/0001_initial.py`).
> **Current state (2026-12-17):** inventory, cart, orders, payments, ledger, refunds
> and wallet/payouts (Phase 8) exist with tests; reports and Demo Controls (Phase 9)
> do not exist yet.
> **Re-verified 2026-12-02:** the original framing was true on that date; the demo seed,
> auth hardening, backup/restore, rules page and accessibility markers were added on top.

### Phase 0: setup (week 1) — **PARTIAL**

| Checklist item | Status | Evidence |
|---|---|---|
| Team roles agreed | **NOT STARTED** | `TEAM.md` still says `unassigned` for all three roles. It now lists the names found in the repo (Bahar; the auditing agent) but assigns no role. Re-checked 2026-12-02 |
| Repository, branching, CI on every push | **PARTIAL — not true as written** | git repo and `.github/workflows/ci.yml` exist; the workflow now runs `ruff`, `manage.py check`, migration drift check, migrate and `pytest` against postgres:18. But it triggers only on push/PR **to `main`**, the repo has **no remote**, so CI has **never run**, and no PR has ever been opened. Feature branches now exist (good) but no PR has used them. Re-checked 2026-12-02 |
| PostgreSQL running locally, no SQLite | **DONE** | `config/settings.py` uses the `postgresql` engine; `.env` points at `dorm_marketplace`; `psql` 18.6 answered on `localhost:5432`. Unchanged, re-verified 2026-12-02 |
| First migration creates every table | **DONE** | `core/migrations/0001_initial.py` raw SQL creates 29 tables (`app_user` … `reconciliation_mismatch`); a brand-new database migrated cleanly (`core.0001`, `core.0002`, `catalog.0001`, `sessions.0001`). Unchanged, re-verified 2026-12-02 |
| DB constraints (stock CHECK, unique authority/ref_id/idempotency keys…) | **DONE** | Re-ran `scripts/check_db_guards.sql` live on 2026-12-02: `stock_bounds` rejects a bad stock update, `one_paid_payment_per_order` exists, and all six immutability triggers are present |
| Partial unique: one paid payment per order; one open payout per seller | **DONE** | `one_paid_payment_per_order` and `one_open_payout_per_seller` exist in the migration/live DB. Unchanged, re-verified 2026-12-02 |
| `SystemSetting` seeded (8 values) | **DONE** | migration inserts 8 rows; live DB and the restore test both show 8 rows; `core/tests.py::SettingsTests::test_commission_setting` asserts 500 bps |
| Settings read through one function (demo overrides) | **DONE** | `core/settings_reader.py::get_system_setting` + `DEMO_*` env overrides. Unchanged, re-verified 2026-12-02 |
| `PAYMENT_MODE` from environment only | **DONE** | `config/settings.py:115` `os.getenv`; `settings_reader.get_payment_mode()`. Unchanged, re-verified 2026-12-02 |
| Secrets from env; `.env` ignored by git | **DONE** | `.gitignore` contains `.env`; `.env.example` documents the variables; `git log --all -- .env` is empty. Unchanged, re-verified 2026-12-02 |
| One scheduler process (NFR-05) | **DONE (Phase 7, 2026-12-16)** | `core/management/commands/run_scheduler.py` runs one `BlockingScheduler` and registers five real jobs: `expire_reservations`, `reconcile_payments`, `enforce_seller_sla`, `auto_complete_orders`, `poll_refunds`. **Live demo run 2026-12-16 (~32 s):** all five added; `poll_refunds` executed successfully at 15 s (`refund_poll_run started=0 finished=0`), alongside the four earlier jobs |
| Persian RTL shell, Jalali helper, toman formatter, digit input | **DONE (was PARTIAL)** | `templates/base.html` has `lang="fa" dir="rtl"`; `core/templatetags/persian_tags.py` exposes `jalali` / `toman` / `rials`, used in home, search, product detail, seller products and admin applications; `normalize_digits` is used in the login/catalog paths; Vazirmatn is self-hosted in `static/fonts/`. Re-verified 2026-12-02 |
| Responsive base layout on phone width | **PARTIAL — automated Chrome pass added 2026-12-19 (Phase 10 step 2)** | `core/browser_checks.py::TestRealBrowserDemo::test_phone_and_desktop_layouts_labels_controls_and_console` drives installed Google Chrome 159.0.8154.108 at 375×812 and 1280×800 across 19 pages: no page-level horizontal overflow, labels present, visible controls not covered, no console errors, `dir=rtl`, viewport meta present. Safari/Firefox/WebKit and human phone-width rehearsal not done; stays unticked. Earlier marker-only status: media queries (`@media (max-width: 600px)`) + `catalog/tests.py::test_phone_layout_markers` |
| Structured logger never prints OTPs/secrets | **DONE (was PARTIAL)** | `core/logging_filters.py` now writes JSON lines with a request ID and redacts phones, card numbers, OTP/code values and exception text; `core/tests_logging.py` (8 tests) forces a failure containing a phone/code and asserts neither is logged. Re-verified 2026-12-02 |
| Seed script skeleton (PRD 12.4) | **DONE (was NOT STARTED)** | `core/management/commands/seed_demo.py` is fully implemented and mock-only. On a brand-new database it created `users=8 categories=4 seller_profiles=3 stores=2 products=8`; a second run created nothing (idempotent). `core/tests_seed.py` covers it. Re-verified 2026-12-02 |

### Auth, roles and Audit Log (F-01, F-02) — **PARTIAL** (~14 of 16 items done; unchanged status, re-verified 2026-12-02)

**DONE (verified; re-checked 2026-12-02):**
- Single sign-in screen phone → OTP (`accounts/views.py`, `accounts/templates/accounts/*`) — live flow request → Dev Inbox → verify → 302 to `/`; now also covered by `accounts/test_login_e2e.py` and `accounts/tests_flows.py::test_end_to_end_otp_login_creates_a_buyer`.
- Phone validation, one phone = one account (`accounts/validators.py`, `phone_format` CHECK, `app_user.phone UNIQUE`).
- OTP hashed (HMAC-SHA256, `accounts/otp.py`), 2 min expiry, 5 wrong attempts invalidate, 60 s resend cooldown; `accounts/tests_flows.py` covers expiry, cooldown and five wrong attempts.
- Rate limits per phone and per IP via `otp_rate_counter`; `test_per_ip_limit_blocks_the_eleventh_request` covers the IP limit.
- Identical response registered vs unregistered (`accounts/views.py`); `test_registered_and_unregistered_numbers_get_the_same_response`.
- Mock SMS → Dev Inbox at `/dev/inbox`, 404 when not mock (`core/dev_views.py`, `test_dev_inbox_only_in_mock`).
- Sessions: 15-min cookie, HttpOnly, SameSite=Lax, Secure when not DEBUG (`config/settings.py`); logout works and is POST-only. **Session expiry, logout invalidation and blocked-user login are now tested** in `accounts/tests_flows.py`; `accounts/tests_sessions.py` covers self/admin revocation with an audit row.
- CSRF on all state-changing requests (middleware + `@csrf_protect`; tested `test_csrf_required`).
- Role model checked server-side (`accounts/permissions.py::role_required` → 404 for wrong role).
- Ownership/IDOR helpers (`accounts/mixins.py`) + catalog views filter by the logged-in seller; `accounts/tests_isolation.py` covers the helpers.
- Audit Log table exists, **append-only enforced by DB triggers** (`audit_log_immutable` / `audit_log_no_truncate` — re-verified live on 2026-12-02 with `scripts/check_db_guards.sql`); `core/audit.py::write_audit` is used for login, logout, seller review, store/product create/update, image upload and session revocation.
- **"Every financial or admin action requires a reason" — contract fixed on 2026-11-28.** The old keyword-matching rule was removed. `write_audit(..., requires_reason=True)` is now an explicit per-call contract: it raises `ValueError` when the reason is missing or blank, and callers cannot accidentally skip it by choosing an unusual action name. `core/tests_audit.py` proves both sides (a `payout.approved` action no longer auto-requires a reason; `requires_reason=True` rejects missing/blank reasons). **This corrects the contradictory sentence in the original audit.**
- Server-side session revocation: `revoke_user_sessions()` is now called by the logout/admin endpoints (`accounts/views.py:101,129`), writes an audit row, and is tested in `accounts/tests_sessions.py`. **(Was listed as missing in the original audit.)**

**PARTIAL / NOT STARTED:**
- "Seller cannot buy from own store" (BR-10): enforced in `cart/services.py` and again at checkout, with DB CHECK `buyer_is_not_seller` (Phase 3/4, tested).
- Audit Log for role changes / settings / payouts / refunds / admin cancellations: **PARTIAL (2026-12-17)** — refunds (`refund.requested`/`confirmed`/`failed`), admin and seller cancellations (`order.cancelled`/`rejected`), illegal transitions, and Phase 8 payout details/actions (`payout_details.submitted`/`approved`/`changed`, `payout.requested`, `payout.paid`, `payout.rejected`, `payout.failed`) are written and tested (`wallet/tests.py`); **settings-change audit remains missing because the admin settings-change feature (P1 AC-11) is not built**.
- Security-event audit: `otp_lockout`, `blocked_user_login_attempt` and session revocation are written; forged-callback and callback-rate-limit events are written since 2026-12-10 (Phase 4 step 6: `security.forged_callback`, `security.callback_rate_limited`, `payment.verify_error`, `payment.paid`).
- Tests T-37, T-23, AC-01: **PARTIAL (updated 2026-12-17)**. T-37 is covered; the AC-01 role matrix is covered; T-23 now covers all existing seller/order/refund and Phase 8 wallet/payout endpoints (`wallet/tests_views.py::WalletIsolationAndVisibilityTests`, `wallet/tests.py`). **Only AC-01's security-event row for a plain role mismatch remains missing** (the 404-vs-403 divergence is recorded in `PRD.md`).

### Seller application, catalog, store and products (F-03 to F-05) — **DONE** (1 blocked item; unchanged, re-verified 2026-12-02)

Every ticked item in this section checks out (`catalog/tests.py`, 20 tests, all pass on 2026-12-02).
- Apply/reapply flow with dorm hidden from seller & public (`catalog/views.py:46-86`, `services.py:26-84`) — tests `test_ac02…`, `test_prv01_dorm_hidden`.
- Admin approve/reject **with mandatory reason + audit row** (`services.py:87-127`) — test `test_reject_requires_reason_and_audit`.
- Categories admin CRUD (`catalog/views.py:122-155`); homepage, category page, search, product detail (`views.py:180-261`) with Persian/Arabic digit normalization and LIKE-escaping (`catalog/search.py`) — tests `test_search_rules`, `test_inactive_and_empty_categories_hidden`, `test_category_lists_only_stores_with_active_instock`.
- One store per seller (DB UNIQUE `store_seller_id_key` + service check) — `test_one_store_per_seller`.
- Product form with integer-rial price validation (`services.py:177-187`) — `test_price_validation`.
- Image upload: 5 MB / 25 MP limits, content verified with Pillow, re-encoded, random 32-hex name, stored in gitignored `private_uploads/` outside static (`catalog/images.py`) — `ImageTests` (3 tests).
- Stock floor vs reserved with `select_for_update` + DB CHECK (`services.py:251-253`) — `test_ac03_stock_floor`.
- Every stock edit writes `StockMovement` (`services.py:218-228, 266-276`) — `test_stock_movement_atomic`.
- Seller sees on_hand and reserved separately (`seller_products.html`, `views.py:309-312`).
- **DONE in Phase 6 (2026-12-15):** "Price change affects only later orders" — `order_item` snapshots are written by checkout, and the Phase 6 tests read them back.

**Half-finished / placeholder flags in this phase:**
- Add-to-cart button is hard-coded `disabled` with text "سبد خرید در بخش بعدی" (`templates/catalog/product_detail.html:14-15`) — intentional placeholder, covered by `test_product_detail_cart_disabled`.
- `catalog/admin.py`, `core/admin.py`, `accounts/admin.py` are empty ("Register your models here") — Django admin is unused; custom admin pages under `/manage/*` exist only for seller applications and categories.

### Inventory reservation and cart (F-06, F-07) — **PHASE 3 DONE; checkout-side items remain Phase 4**

Phase 3 was built on `feat/phase3-inventory-cart`. **Reservation service (step 1) is built
and tested:** `inventory/services.py` reserves every line with one atomic conditional
`UPDATE product … WHERE stock_on_hand - stock_reserved >= :q` and rolls the whole
transaction back if any line affects zero rows. Lines are sorted by `(product_id,
order_item_id)` to avoid deadlocks. `release_reservation` is idempotent and writes exactly
one movement; `commit_reservation` is implemented but has **no payment caller yet** (that
is Phase 4). `inventory/tests.py` has 7 passing tests for these behaviours.

**Expiry service (step 2) is built and tested:** `inventory/services.py::expire_reservations`
locks active reservations past `expires_at`, releases each exactly once, writes an
`expire` `StockMovement`, and cancels the still-unpaid order. `inventory/tests_expiry.py`
has 4 passing tests, including T-03 and an idempotency test. It deliberately refuses to
cancel an order whose payment is already `initiated`/`verifying`, because Phase 4 owns
that decision. **The scheduler job is not wired; that is Phase 5.**

**T-02 is now proven:** `inventory/tests_concurrency.py` ran 100 scripted two-thread
races on PostgreSQL and printed **`T-02 result: 100/100 runs had exactly one winner
(PostgreSQL).`** Each run creates a fresh one-unit "Last Item Demo", two buyers and two
orders, starts both threads on a barrier, and asserts one success, one `ReservationError`,
`stock_reserved == 1`, `reserved <= on_hand`, exactly one active reservation and exactly
one `reserve` movement. The test fails if the database is not PostgreSQL. **Gate G2 is
met** together with the passing T-03 expiry tests.

**Cart (step 4) is built and tested:** `cart/` now has unmanaged `Cart`/`CartItem`
models, a service (`add_to_cart`, `remove_from_cart`, `cart_summary`), views/URLs and a
Persian cart page. It is server-side and single-store; a second store raises
`StoreConflict` and only an explicit confirmation may replace the cart (AC-04). It never
reserves stock (BR-02), recomputes current prices/availability on every display, and shows
subtotal / optional buyer fee / total with integer-rial rounding. `cart/tests.py` has 13
passing tests. The product-detail add-to-cart placeholder is now a real form.

**AC-03's exact concurrency case is now proven (step 5):** with `on_hand = 3` and two
buyers each checking out 2 units, `inventory/tests_concurrency.py::test_ac03_two_buyers_each_want_two_of_three_units`
ran 20 scripted two-thread races and printed **`AC-03 result: 20/20 runs had exactly one
order for 2 of 3 units.`** Every run asserts one reservation and one `sold_out`, `on_hand`
stays 3, `reserved` is 2, `reserved <= on_hand`, and exactly one active reservation exists.
While adding this test I found a real test-isolation bug: Django's `TransactionTestCase`
flush ignores this project's unmanaged project tables, so the previous test's committed
`Category` collided with the next test. `tearDown` now deletes the committed domain rows in
foreign-key order (it cannot `TRUNCATE ... CASCADE` because `audit_log` and the ledger
tables are append-only). Both concurrency tests now pass in the same run.

Final Phase 3 checks (2026-12-03): `pytest` **117 passed**; `manage.py test` **Ran 117
tests, OK** and printed both `T-02 result: 100/100 …` and `AC-03 result: 20/20 …`;
`ruff check .` All checks passed; `manage.py check` no issues; `makemigrations --check
--dry-run` No changes detected.

Still missing from the checkout side: the paid-order commit caller (step 6)
and the named payment tests (step 7). The price-change **warning** and the
checkout half of AC-04 (minimum order, idempotency key, displayed = stored =
adapter amount) were built on 2026-12-10 (Phase 4 step 5). The checkout/order
tables remain the only source of `order_item` rows outside checkout; Phase 3
tests create those fixtures directly. **Cart done; checkout built in Phase 4
step 5; verify remains Phase 4.**

### Checkout, gateway adapter, mock gateway, payment verify (F-08, F-09) — **IN PROGRESS** (step 6 of 7 done, 2026-12-10)

Step 1 (2026-12-05, branch `feat/phase4-checkout-payment`): the `orders` app now exists with
unmanaged `Order`, `OrderItem` and `Payment` models over the pre-created `shop_order`,
`order_item` and `payment` tables, plus `orders/services.py::transition_order` which allows
**only** `pending_payment -> awaiting_seller` and `pending_payment -> cancelled`; every other
transition raises `OrderTransitionError` (the full PRD 5.2 machine is Phase 6, built 2026-12-15). Accepted
transitions write one `order_status_history` row. The raw-SQL `make_order` /
`make_order_item` fixtures in the Phase 3 tests (`inventory/tests.py`,
`inventory/tests_concurrency.py`) now go through these models; the tests and their
assertions are unchanged and still pass (T-02 100/100, AC-03 20/20).

Step 2 (2026-12-05): `core/money.py` is the single implementation of the PRD 3.2
formulas — integer rials, bps, round half up `(x*y + 5000) // 10000`,
`S = P - C`, `C` clamped to `C <= P`, invariant `A = S + C + B` via
`invariant_holds`, and `breakdown()` returning the snapshot `P b B A r C S`.
`cart/services.py::_money_breakdown` now delegates to it, so the cart display and
the stored order cannot disagree. `core/tests_money.py` proves the PRD worked
example (`P = 1,200,000`, `r = 500` ⇒ `C = 60,000`, `b = 100` ⇒ `B = 12,000`,
`A = 1,212,000`, `S = 1,140,000`) and sweeps the invariant over 216
price/rate combinations. 135 tests pass in both runners.

Step 3 (2026-12-05): the `payments` app now holds the `PaymentGateway`
interface — four abstract methods (`create_payment`, `verify`, `inquire`,
`refund`, keyword-only inputs matching PRD 12.2) plus frozen result dataclasses
limited to `authority`, `pay_url`, `ref_id`, `fee`, `status`, `refund_ref`.
`get_gateway()` picks the adapter from `PAYMENT_MODE`; an unknown mode raises
`GatewayUnavailable` instead of silently falling back. A source-scanning test
proves no module in `orders`/`cart`/`inventory`/`catalog`/`accounts`/`core`/
`config` names a concrete adapter (BR-24). **Honest state:** in this step both
`mock` and `live` return the refusing `UnavailableGateway` — the mock adapter is
step 4, and no live adapter exists in this repository (Appendix A
prerequisites unmet), so neither pretends to take a payment. 144 tests pass in
both runners.

Step 4 (2026-12-06): the mock gateway now exists.
`payments/migrations/0001_create_mock_gateway.py` creates
`mock_gateway.mock_transaction` (mock mode only, `CREATE TABLE IF NOT EXISTS`
with the exact `core/sql/schema.sql` DDL) — this closes AUDIT finding #2
(schema drift: no migration ever created that table; `manage.py migrate`
applied it on the dev DB and a `SELECT count(*)` returns 0). Only
`payments/mock_service.py` touches that gateway-side table (raw SQL, because
Django cannot model a schema-qualified `db_table`). `MockGateway` implements
the `PaymentGateway` interface in-process (no `httpx`; PRD 12.6 lists gateway
network behaviour as the simulated part) with the PRD 12.3 rules: an authority
can be paid once, `verify` returns `not_paid` / `paid` / `already_verified` /
`error` (wrong amount never returns paid), fee `min(round(amount × 1%), 60000)`
reusing `core.money`, refunds honour `MOCK_REFUND_MODE=success|delayed|fail`
(one refund_ref, idempotent). The five endpoints (`POST /mock-gateway/request`,
`GET|POST /mock-gateway/pay/{authority}`, `POST .../verify`, `.../inquire`,
`.../refund`) are registered in `config/urls.py` only when `PAYMENT_MODE=mock`
**and** re-checked per view, so every one of them 404s under
`override_settings(PAYMENT_MODE='live')` (tested). The pay page
(`templates/payments/mock_pay.html`) has scenario buttons S1-S6/S10 (S12 via
refund mode) and **no card fields** — every `<input>` is a hidden csrf token.
Browser returns append `Authority` + `Status` like a real gateway; S10 instead
delivers `Status=OK` for a non-existent `FORGED-*` authority and changes
nothing. 178 tests pass in both runners (T-02 100/100, AC-03 20/20).

Step 5 (2026-12-10): the checkout page and service exist. `orders/checkout.py`
validates each line again at order time (active store/product, available
stock, buyer != seller — BR-10), detects a price change between display and
submission by comparing the `P`/`A` the form carried with what the server
computes now (PRD 5.7; the carried numbers are never used to compute money —
BR-17, and omitting them is rejected so the check cannot be skipped), enforces
the `min_order_amount` setting (BR-11, applied to the items subtotal `P`), and
snapshots `P b B A r C S` through `core.money.breakdown` with an
`invariant_holds` re-check **before** any row exists. Order + lines +
`reserve_order_lines` + the `created` payment attempt are then written in one
`transaction.atomic()` (a failed reservation rolls all of it back), the
gateway is called **after** that commit through `payments.gateway` only, and
the returned `authority` + `initiated` status are stored in a second locked
transaction that also moves the order's payment axis. On `GatewayUnavailable`
`_compensate` fails the attempt, releases every reservation and cancels the
order (`pending_payment -> cancelled`, reason `gateway_unavailable`, one
`order_status_history` row) in one transaction, while the buyer keeps their
cart (PRD 5.3.3). The cart is cleared only when the payment session actually
starts. `orders/views.py` + `templates/orders/checkout.html` provide
`/checkout/` (breakdown, rules summary per BR-41 with a link to `/rules/`,
delivery note, pay button that disables itself on submit per PRD 5.3.2) and
`/checkout/start/`; an idempotency key per page load makes a double submit
answer with the same order, payment and pay URL (AC-04). `orders/tests_checkout.py`
adds 28 tests; 206 pass in both runners (T-02 100/100, AC-03 20/20). Design
choices recorded honestly: BR-11's minimum applies to `P` (a buyer fee cannot
push a small order over the line), `raw_response` stores only the gateway's
`pay_url` (no card data), and `CALLBACK_PATH` (`/payment/callback/`) is
referenced by checkout but registered by step 6.

Step 6 (2026-12-10): the callback + verify endpoint exists.
`payments/urls.py` registers `CALLBACK_PATH` (`/payment/callback/`, the same
constant checkout hands the adapter) as `payment_callback`, so the route
cannot drift from the callback URL; a test asserts `reverse('payment_callback')
== CALLBACK_PATH`. The view (`payments/views.py`) rate limits **before** any
lookup — `core/ratelimit.py` is the OTP windowed counter moved out of
`accounts.otp` unchanged and re-keyed as `callback:ip:` (30/h) and
`callback:authority:` (10/h) on the schema's `otp_rate_counter` — then calls
`payments/verify.py::handle_callback`, which looks the payment up by
`authority` alone and hands `Status` to the event row for forensics only.
Verify runs server-to-server through `payments.gateway` with
`expected_amount = payment.amount` (BR-16); the outcome transaction locks the
payment `FOR UPDATE` again and applies `paid` — payment row with `ref_id`/
`gateway_fee`/`paid_at`, `transition_order(..., 'awaiting_seller')` moving all
three axes in one UPDATE, every active `commit_reservation` (repeat-safe) and
the `payment.paid` Audit Log row — in **one** transaction with a fixed lock
order (payment → order → reservation). The ledger entries PRD 5.3.1 step 7
pairs with that transaction are **BLOCKED BY Phase 5 (F-14)** and are not
faked. Declines end `failed` with the reservation still held for retry;
verify errors and amount mismatches end `unknown` (never a fabricated success
or failure) with a `payment.verify_error` audit row standing in for the PRD's
admin alert (real alerting is Phase 5/7); a verified payment whose order is
no longer `pending_payment` ends `unknown(order_not_accepting)` with an audit
row instead of violating the `axes_consistent` CHECK (the surplus refund is
P1 F-24). Repeated callbacks (BR-19/T-05) return the stored result with no
second verify call; unknown or foreign authorities get one
`security.forged_callback` audit row, a fixed 404 page that reflects nothing,
and zero state change. The result page (`templates/payments/result.html`)
reads only the database — successful / failed with retry / under review — and
the retry button starts a **new** payment attempt for the same order
(`orders/checkout.py::retry_payment`: own row + authority, decline evidence
kept, reservation untouched, refused for non-buyers, non-failed states and
past the TTL; a `created` row older than 120 s from a crash is failed so it
cannot lock the buyer out). `payments/tests_callback.py` adds 22 tests
including T-05 (five identical callbacks → one `paid`, one commit, one
history row), T-06 (forged → no state change + security event), the S2 →
retry → S1 → `paid` core of T-04, S5/S6, the rate-limit flood and the
no-card-data sweep; 228 pass in both runners (T-02 100/100, AC-03 20/20).

**Step 7 (2026-12-13) closed the named-test gap.** `payments/tests_phase4_named.py`
adds the PRD-numbered P0 tests T-04 + T-34 S2, T-34 S3, T-34 S4 (Phase 4
half), T-36, and three AC-05 tests; `orders/tests_checkout.py` adds the AC-04
cross-store/idempotency/amount-chain test. T-05/T-06 already had named tests.
**Phase 5 (2026-12-13)** then added the ledger and jobs: T-04's ledger half,
T-34's S4 TTL release, T-07/T-32 reconciliation, T-18 and AC-08 now pass in
`payments/tests_jobs.py` and `ledger/tests.py`. **Phase 6 (2026-12-15)** adds the
full PRD 5.2 machine, `order_status_history` writing, the completion posting and
the seller-SLA/auto-complete jobs and the concurrency/T-23 evidence; the suite is now **285 tests** (both runners),
with T-02 **100/100** and AC-03 **20/20**.
`PAYMENT_MODE` also gates the mock payment URLs; `httpx` is **not installed**
(and is not needed - the mock gateway runs in-process).

### Background jobs and double-entry ledger (F-10, F-14) — **DONE (Phase 5, 2026-12-13; five jobs since Phase 7, 2026-12-16)**

- Jobs: `run_scheduler.py` registers one `JOBS` tuple with five real services now — `expire_reservations`, `reconcile_payments`, `enforce_seller_sla`, `auto_complete_orders` and `poll_refunds` (added with Phase 7 at 60 s live / 15 s demo).
- Ledger: `ledger_transaction` / `ledger_entry` have models and posting functions (`post_payment_paid` inside `_commit_paid`, `post_order_completed` inside the completing transition, `post_refund_before_completion` inside `refunds.services.confirm_refund`); every transaction is zero-sum and append-only by DB trigger and test.

### Fulfilment, delivery info, order timeline (F-11, F-12) — **DONE (Phase 6, 2026-12-15)**

`orders/services.py::transition_order` now implements the full PRD 5.2 table with
row locks, one `order_status_history` row per change, three-axis consistency and
409/logging for illegal edges. `/sell/orders/` is the BR-13 dashboard with an SLA
countdown; `/orders/` and `/orders/<id>/` give the buyer the timeline, payment,
settlement and (from `accepted`) delivery info. `orders/jobs.py` enforces SLA and
auto-completion. Disputes (P1) and refund money stay out of scope.

### Cancellation and full refunds (F-13) — **DONE (Phase 7, 2026-12-16)**

`refunds` app over the existing unmanaged `refund` table (state-only migration).
`orders.services.transition_order` reuses the PRD 7.5 cancellation table and
stock-return path, audits every cancel/reject (`order.cancelled`/`order.rejected`)
and allows the buyer's optional cancel reason (a non-null stored value satisfies
the DB CHECK). `refunds.services` requests the full refund only through the
`PaymentGateway` adapter (`refund`/`inquire_refund`, `MOCK_REFUND_MODE`
success/delayed ~60 s/fail), writes one `order:<id>:full` Refund row, and sets
`refunded` only from a confirmed adapter answer, posting the zero-sum
refund-before-completion ledger entries in the same transaction (gateway fee
expense unchanged, no commission earned). Failed refunds land in
`/manage/refunds/` with a reasoned retry; buyer detail shows allowed cancel
buttons and honest refund status; checkout states the gateway fee is not
refunded. `poll_refunds` is registered live 60 s / demo 15 s and safe twice or
concurrently. Evidence: `refunds/tests.py`, `refunds/tests_flow.py` (19 tests),
`refunds/tests_concurrency.py` (2 PostgreSQL tests); suite **312 tests**.

### Seller wallet and payouts (F-15) — **DONE (Phase 8, 2026-12-17)**; P1 adjustment UI/BR-36 deliberately not built

`wallet` is an unmanaged-models app with a state-only migration over the existing
`payout_request`, `seller_profile`, `v_seller_wallet` and `v_wallet_transaction`
tables/views; there is no editable balance table. The seller wallet page `/sell/wallet/`
shows pending, available, payout hold and lifetime paid out from the ledger view, plus
per-order commission and net, masked payout details, payout requests and ledger history.
Seller views derive the seller id from `request.user.id`; every seller read helper
requires an explicit `seller_id` and filters on it (SEC-12/BR-34). Payout details (full
legal name, 10-digit national ID, `IR` + 24 digits with ISO 13616 mod-97 check digits)
are encrypted with Fernet using `PAYOUT_ENCRYPTION_KEY` from the environment (only a
placeholder is in `.env.example`; missing key refuses to save), masked in UI and Audit
Log, visible only to the owner and admins. Admin approval is required before the first
payout; changing details needs fresh approval and is blocked while a payout request is
open; every change/approval is Audit-Logged. A payout request checks approved seller
details, `amount >= min_payout_amount` (500,000) and `<= available`, and no other open
request; it locks the seller profile, creates one unique `PO-…` `payout_ref` and posts
available `+X` / payout hold `-X` in the same transaction with an Audit Log row.
`/manage/payouts/` lists payouts with seller, amount, approval state, wallet totals,
masked details and actions: approve details; reject with mandatory reason and post hold
`+X` / available `-X`; mark paid (row-locked, idempotent; mock generates `DEMO-<id>`,
live requires a bank reference; records `paid_at`; posts hold `+X` / gateway cash `-X`);
mark failed after bank return with mandatory reason/note and post gateway cash `+X` /
seller available `-X`. Every action has a reason where required and an Audit Log row.
`ledger.services.post_admin_adjustment` exists as a service only (mandatory reason,
zero-sum, idempotent) with unit tests; its admin UI and negative-balance rules (BR-36)
are P1 and were not built. `seed_demo` creates seller 0011's starting balance via a real
buyer order through cart, checkout, mock S1 payment, callback verification, accept,
ready and completion; a second run moves nothing and live mode is refused.
**Evidence:** `wallet/tests.py` (25 tests), `wallet/tests_views.py` (6 tests),
`wallet/tests_concurrency.py` (2 PostgreSQL barrier tests), `core/tests_seed.py`
(5 tests). Full suite **347 tests, 358 subtests**, T-02 100/100, AC-03 20/20. Covered:
T-01 (OTP login through admin mark-paid), T-20 (extended with payout hold), T-21, T-22,
T-23 wallet/payout isolation, T-28, AC-02 payout lines, and AC-09 all lines except the
P1 `disputed` line. STEP 0 on `feat/phase7-refunds` tip `e9f1d89` recorded 312 tests;
its multi-transaction/refunded-order gap is now closed by
`wallet/tests.py::WalletDerivationMultiTransactionTests::test_ac09_seller_with_several_transactions_including_one_refunded`.
**Still open (not claimed):** reports, financial dashboard, Demo Controls/reset and the
actual G4 end-to-end rehearsal (Phase 9); settings-change UI/audit and AC-11 (P1).
**Phase 8 STEP 0b fixes (2026-12-18, branch `feat/phase9-reports-demo-tools`,
commits `a1ac9c7..7984825` + `bed924b`):** added named AC-02 tests
(`wallet/tests_ac02.py`), T-20 hold tests (`wallet/tests_t20.py`), AC-09 line-by-line
evidence (`AC09_EVIDENCE.md`, `wallet/tests_ac09.py`); missing/invalid
`PAYOUT_ENCRYPTION_KEY` now shows a safe message on seller/admin pages (never 500/leak,
`core.W001` system check + key-free startup warning, `wallet/tests_missing_key.py`);
live-mode simulated payout button hidden and `DEMO-…`/empty references rejected
(`wallet/tests_live_sim.py`); unused `_require_approved_seller` removed; UTF-8 BOMs
stripped with `scripts/check_encoding.py` + `core/tests_encoding.py`; authenticated
wrong-role requests write `security.role_mismatch` with no personal data and the same
404 (`accounts/tests_role_mismatch.py`); SEC-11 alerts implemented with named design
thresholds (`core/alerts.py`, `core/tests_alerts.py`) and listed admin-only. Full suite
at this point: **377 tests, 370 subtests** (Django 377 OK).

### Reports and demo tooling (F-16, F-17) - **DONE, mock mode only (Phase 9, 2026-12-18)**

- Reports: seller order/wallet reports (`/sell/orders/`, `/sell/wallet/`) with
  ledger-equal totals, buyer display-name only (PRV-04) and seller-isolation
  tests; ledger-derived admin financial dashboard `/manage/reports/`; admin
  orders/payments page `/manage/orders/` with the three status axes, history
  and per-payment real-inquiry retry for unknown payments; admin Audit Log
  search/filter `/manage/audit/` with redaction. Tests:
  `wallet/tests_seller_reports.py`, `reports/tests.py`, `reports/tests_audit.py`,
  `orders/tests_admin.py`. P1 report items (CSV export F-27, data-health page)
  deliberately not built.
- Demo tooling (mock mode + active admin only; 404 in live mode and to every
  non-admin even with enabling query/header/cookie inputs):
  `/demo/controls/` with default scenario selector, refund-mode switch
  (`success`/`delayed`/`fail`, `MOCK_REFUND_MODE` env precedence), real timer
  overrides persisted in mock-only `demo.setting`, "Run jobs now" calling all
  five real scheduler jobs, forged-callback button hitting the real
  `/payment/callback/` and recording `security.forged_callback`, links to Dev
  Inbox and Mock Gateway, and one-click reset (`RESET-DEMO` + reason, POST-only,
  CSRF) running transactional `core/demo_reset.py::reset_demo_data`: locks
  tables, briefly disables USER triggers only on the three append-only tables
  inside the mock-only transaction and re-enables them, FK-ordered DELETEs (no
  `TRUNCATE ... CASCADE`), restores 8 system settings, runs real `seed_demo`,
  writes `demo.reset` audit. Evidence: `core/tests_demo_controls.py` (12 tests
  incl. T-36/T-23), `core/tests_demo_reset.py` (5 tests),
  `payments/tests_ac12.py` (scenario matrix S1-S6/S10 and S12 refund modes),
  `core/tests_demo_walkthrough.py` (automated PRD 12.7 walk-through).
- **Seed data: DONE.** `manage.py seed_demo` on a fresh database created
  `users=8 categories=4 seller_profiles=3 stores=2 products=8`, refused to run
  in live mode, and a second run created nothing (idempotent).
  `core/tests_seed.py` covers it; seller `0011`'s starting balance comes from a
  real completed mock-mode order (no hand-written ledger row).
- **Not built by instruction:** P1 items (CSV export F-27, notifications,
  disputes, admin settings UI, transaction-history pages, data-health page,
  S7/S8/S9/S11, admin adjustment UI/BR-36), Phase 10, and the live gateway
  adapter. **Not run:** the manual two-pass G4 rehearsal on a real browser/
  device; G4 therefore stays unticked.

### Cross-cutting: security, privacy, NFRs — **PARTIAL** (several items fixed; re-verified 2026-12-02)

| Area | Status | Evidence |
|---|---|---|
| Input validation / XSS / parameterized queries / CSRF | **DONE (existing surface)** | Django forms validate; templates auto-escape (tested `test_xss_escaped`); all raw SQL uses `%s` params; CSRF tested. Unchanged, re-verified 2026-12-02 |
| HTTPS / HSTS | **DONE (was NOT STARTED)** | `config/settings.py:22-25` sets `SECURE_SSL_REDIRECT`, one-year HSTS (subdomains/preload) and secure cookies when `DEBUG` is off; `core/tests_security.py` checks it. Re-verified 2026-12-02 |
| Callback rate limiting / disclosure | **DONE (2026-12-10)** | Phase 4 step 6: `/payment/callback/` rate limits per IP (30/h) and per authority (10/h) **before** any lookup via `core/ratelimit.py` (the OTP windowed counter, moved unchanged out of `accounts.otp`), rejects unknown/foreign authorities with one fixed 404 sentence that reflects nothing, and logs `security.callback_rate_limited` / `security.forged_callback`; tests `test_rate_limit_blocks_a_callback_flood_before_any_lookup`, `test_rejection_discloses_nothing` |
| Mock endpoints only in mock mode | **DONE through Phase 9 (2026-12-18)** | Dev Inbox, Demo Controls/reset and the five `/mock-gateway/*` routes are 404 in live mode (even with enabling query/header/cookie inputs, admin and anonymous); the startup guard (`core/startup.py`) refuses to start live with mock switches/demo overrides; `test_every_mock_endpoint_is_404_in_live_mode` sweeps all five endpoints and `core/tests_demo_controls.py::AccessControlTests` covers the Phase 9 routes |
| Idempotency via unique keys | **DONE through Phase 8 (2026-12-17)** | checkout/payment idempotency, refund `order:<id>:full` UNIQUE key, and Phase 8 payouts (unique `payout_ref`, `one_open_payout_per_seller` partial unique index + profile row lock for requests, row-locked idempotent mark-paid) are tested, including PostgreSQL barrier tests in `wallet/tests_concurrency.py` |
| Audit Log cannot be edited/deleted | **DONE** | DB triggers verified live again with `scripts/check_db_guards.sql` (UPDATE/DELETE rejected) |
| Alerts for suspicious patterns (SEC-11) | **DONE (2026-12-18)** | Unknown-payment alerts and refund failure/confirmation logs exist. `core/alerts.py` now writes deterministic `security.alert.*` Audit Log rows with named design constants (not PRD facts): payout-details changes > 3 / 24h per seller, failed payments > 3 / 24h per buyer, refunds > 5 / 24h platform-wide; rows carry only counts/threshold/window/dedupe key (no personal data) and are listed admin-only. `core/tests_alerts.py` covers each strict boundary, dedupe and admin list. |
| Two admin accounts planned | **PARTIAL / not done as written (re-checked Phase 10 step 4, 2026-12-19)** | `seed_demo` creates two **mock-mode demo** admins (`09000000000`, `09000000009`) and refuses to run outside mock mode; there is no live-mode two-admin bootstrap or separation-of-duties mechanism. Reported to the user; no bootstrap built pending a decision. |
| PRV-01 dorm hidden | **DONE** | tested by `test_prv01_dorm_hidden`; a 2026-12-02 template scan found no dorm/room/identity fields on public pages |
| PRV-02 delivery info, PRV-04 buyer display name | **DONE (Phase 9 for PRV-04)** | delivery info/contact shows only to the owning buyer from `accepted` (`orders/tests_fulfilment.py`); seller reports `/sell/wallet/` and `/sell/orders/` show buyer display name with `—` fallback and never phone/`buyer_note` (`wallet/tests_seller_reports.py`) |
| PRV-06 rules page | **DONE (was NOT STARTED)** | `/rules/` renders `templates/rules.html` and is linked from the footer; `core/tests_rules.py` passes |
| NFR-01 Persian RTL on every screen | **DONE (was PARTIAL)** | base layout `lang="fa" dir="rtl"`; Jalali/toman/rial template filters wired into catalog/admin templates; `TIME_ZONE='Asia/Tehran'`; no raw datetimes found in templates |
| NFR-02 phone width | **PARTIAL — automated Chrome pass added 2026-12-19** | `core/browser_checks.py` (real Chrome 159, Playwright, 375×812 phone + 1280×800 desktop, 19 pages each): no page-level horizontal overflow, labels present, controls not covered, no console errors, RTL and viewport present; Safari/Firefox/WebKit and human phone-width check not done |
| NFR-07 backup/restore | **DONE (was NOT STARTED; deepened 2026-12-19)** | `scripts/backup_db.ps1`, `restore_db.ps1`, `test_restore.ps1` and Phase 10 `scripts/test_backup_restore.ps1` + `core/tests_backup_restore.py`; the deep round trip compares 38 tables / 277 rows / ledger invariants / `v_seller_wallet` + `v_platform_summary` / 8 triggers / 384 constraints / encrypted payout bytes and scans the dump for key + plaintext (PASS on 2026-12-19) |
| NFR-08 accessibility | **PARTIAL — automated keyboard/name pass added 2026-12-19** | skip link, visible focus, keyboard-only OTP login, search (Tab+Enter) and add-to-cart (Tab+Space) verified in real Chrome; 9 pages checked for accessible control names/no positive tabindex (`core/browser_checks.py`); no screen-reader or contrast-tool pass; remains unticked |
| NFR-06 logs without OTPs | **DONE (was PARTIAL)** | JSON logs with request IDs; phone/card/OTP redaction in messages and exception text; `core/tests_logging.py` (8 tests) proves it |

### P0 test gate / demo rehearsal / P1 — **PARTIAL (tests) / NOT STARTED (demo, P1)** — *2026-12-02 snapshot; superseded by the 2026-12-16 status below*

Of the **23** P0 tests in `PRD.md` (T-01…T-37), **T-37 is now fully covered**, **T-23 and T-36 are
partial**, and the AC-01 role matrix is covered. Every other gate test needs
cart/payment/order/refund/payout/report code that does not exist. No demo rehearsal
evidence beyond the backup/restore test. P1 backlog correctly untouched (it is gated on
G3). Re-checked 2026-12-02.

### Gate status

| Gate | Required | Actual (re-verified 2026-12-02) |
|---|---|---|
| **G1 Login** (week 1) | All three roles sign in with OTP from Dev Inbox | **MET for all three roles.** On a fresh database: admin `09000000000`, seller `09000000011` and buyer `09000000001` all requested an OTP, read it from `/dev/inbox/`, verified (302 → `/`), and reached their role pages (admin 200 / seller 404; seller 200 / admin 404; buyer home 200 / admin 404) |
| **G2 Stock** (week 4) | T-02 passes 100/100 | **MET 2026-12-03** — `inventory/tests_concurrency.py` printed `T-02 result: 100/100 runs had exactly one winner (PostgreSQL).` T-03 expiry also passes |
| **G3 Payment** (week 6) | T-04…T-34 pass, ledger sums to zero | **Met 2026-12-13.** T-04 (incl. its ledger half), T-05, T-06, T-07, T-18, T-32 and T-34 (incl. S4 TTL release) pass; the paid event posts the PRD 5.4 entries in the same DB transaction and every transaction sums to zero (`ledger/tests.py`, `payments/tests_jobs.py`) |
| **G4 Demo** (week 10) | Demo script end to end | **Not met (updated 2026-12-19)** - code through Phase 9 and Phase 10 automated hardening/live-safety/real-Chrome checks exist and are tested, and an automated mock-mode PRD 12.7 walk-through passes (`core/tests_demo_walkthrough.py`, ten repeats in `core/tests_demo_hardening.py`), but the manual two-pass rehearsal on a real browser/device has not been recorded on `REHEARSAL_SHEET.md`, so G4 stays unticked. |

**Updated 2026-12-17:** G1, G2 and G3 are met. G1 was verified 2026-12-02; G2 2026-12-03 (re-confirmed by the 2026-12-17 run: `T-02 result: 100/100 …`, `AC-03 result: 20/20 …`). Phase 4 step 7 added the PRD-named tests. Phase 5 added the double-entry ledger, paid-event posting inside `payments/verify.py::_commit_paid`, reservation expiry + payment reconciliation in `JOBS`, and T-04/T-07/T-18/T-32/T-34/AC-05/AC-08 evidence. Phase 6 added the full order machine, history, completion posting, seller dashboard, delivery info/timeline and SLA/auto-complete jobs. Phase 7 (`feat/phase7-refunds`, tip `e9f1d89`) added cancellation/refund rules, the refund service and ledger posting, the failed-refund admin queue and `poll_refunds`. Phase 8 (`feat/phase8-wallet-payouts`) adds the wallet page, encrypted payout details and approval, payout request/hold, admin payout queue and simulated mark-paid/bank-return flows, admin-adjustment service only, and real-order demo wallet seed: **347 tests**, T-01/T-21/T-22/T-28/T-23 wallet and AC-02/AC-09 payout lines covered. Phase 9 (`feat/phase9-reports-demo-tools`) adds seller reports, the ledger-derived admin dashboard, admin orders/payments, audit-log search, mock-only Demo Controls and the one-click reset, with named AC-10/AC-12/T-23/T-36 tests and an automated PRD 12.7 walk-through: **417 tests** (both runners, 2026-12-19). G4 still needs the manual two-pass end-to-end rehearsal; the code and automated walk-through are in place.

---

## STEP 3: Run and test

### 3.1 How to install and run (verified)

```powershell
# install (I did NOT need to change requirements.txt; venv already existed)
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# database: PostgreSQL must be running locally with a database named dorm_marketplace
# (settings come from .env: DB_USER=postgres, DB_PASSWORD=…)

# apply schema
.venv\Scripts\python.exe manage.py migrate

# run the app
.venv\Scripts\python.exe manage.py runserver

# background jobs (separate terminal) - registers five real jobs
.venv\Scripts\python.exe manage.py run_scheduler
```

**I tried it (original audit):** `manage.py check` → no issues; `makemigrations --check` →
*No changes detected*; `runserver 127.0.0.1:8765` → `/`, `/accounts/otp/request/`,
`/dev/inbox/` all returned **200**; full OTP login flow returned **302 to `/`** with a
session cookie. **Re-checked 2026-12-02:** `manage.py check` still reports no issues,
`makemigrations --check` still reports no changes, and the full suite passes; the app is
startable and the OTP flow is also covered by an automated test.

### 3.2 Test commands (exact)

```powershell
# primary (what CI runs)
.venv\Scripts\python.exe -m pytest            # 92 passed
# alternative (what Checklist evidence cites)
.venv\Scripts\python.exe manage.py test       # Ran 92 tests, OK
# lint (now green)
.venv\Scripts\python.exe -m ruff check .      # All checks passed!
# other checks
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

### 3.3 Results (fresh run, 2026-12-02)

> **Historical snapshot.** These counts are from 2026-12-02 (before Phases 6–8). Later
> phases added test files and tests; see `PROGRESS.md` for current results. In particular
> `core/tests_seed.py` had 3 tests here and has **5** after Phase 8 added
> `test_demo_wallet_balance_comes_from_a_real_completed_order` and
> `test_second_run_does_not_recreate_or_move_wallet_money` (real runner: 3 → 5, +2).

**`pytest` → 92 passed, 0 failed, 1 warning.** The warning is the expected
`PIL DecompressionBombWarning` from `catalog/tests.py::ImageTests::test_reject_bad_images`
(the test deliberately uploads a 6000×6000 image). Exit code 0.

**`manage.py test` → Found 92 test(s), Ran 92 tests, OK.** Exit code 0. **Both runners now
collect the same 92 tests** — the old mismatch (pytest 23 / Django 30) is fixed by
`pytest.ini` collecting `tests_*.py`.

Full test inventory (pytest collection on 2026-12-02):

| File | Tests |
|---|---|
| `accounts/test_login_e2e.py` | 1 |
| `accounts/tests_auth.py` | 4 |
| `accounts/tests_flows.py` | 14 |
| `accounts/tests_isolation.py` | 3 |
| `accounts/tests_sessions.py` | 6 |
| `catalog/tests.py` | 20 |
| `core/tests.py` | 7 |
| `core/tests_accessibility.py` | 5 |
| `core/tests_audit.py` | 4 |
| `core/tests_logging.py` | 8 |
| `core/tests_rules.py` | 2 |
| `core/tests_scheduler.py` | 3 |
| `core/tests_security.py` | 2 |
| `core/tests_seed.py` | 3 (historical; 5 after Phase 8) |
| `core/tests_startup.py` | 10 |
| **Total** | **92** |

**`ruff check .` → All checks passed! (0 errors).** Exit code 0. CI now runs ruff on every
push/PR **to `main`**, but no CI run has actually happened because the repo has no remote.

**Extra evidence run on 2026-12-02:**
- `manage.py check` → `System check identified no issues (0 silenced)`.
- `manage.py makemigrations --check --dry-run` → `No changes detected`.
- Fresh database: `migrate` applied all migrations; `seed_demo` created
  `users=8 categories=4 seller_profiles=3 stores=2 products=8`; a second run created nothing.
- OTP login on that fresh DB: admin, seller and buyer all reached their role pages (G1 met).
- `scripts/check_db_guards.sql` confirmed `stock_bounds`, `one_paid_payment_per_order`,
  six immutability triggers and live rejection checks.
- `scripts/test_restore.ps1` → `PASS: backup -> restore -> verify (39 tables, 8 system_setting rows)`.

### 3.4 Missing tests (for completed phases — listed, NOT written, per instructions)

**Added since the original audit (now present and passing):**
- End-to-end OTP login (`accounts/test_login_e2e.py`, `accounts/tests_flows.py`).
- Session expiry, logout invalidation, blocked-user login, per-IP limit, resend
  cooldown, expired OTP and five-wrong-attempts (`accounts/tests_flows.py`).
- Self/admin session revocation with audit reason (`accounts/tests_sessions.py`).
- T-37, the AC-01 role matrix and the existing T-23 endpoints (`accounts/tests_flows.py`,
  `catalog/tests.py`).
- Audit reason contract, append-only app behaviour (`core/tests_audit.py`).
- HTTPS/HSTS values, startup guard, JSON logging, rules page, accessibility markers,
  scheduler registry, seed idempotency/live refusal (`core/tests_*.py`).

**Still missing / partial:**
- **AC-01:** no security-event audit row for a plain role mismatch (the 404-vs-403
  divergence is recorded in `PRD.md`).
- **T-23:** now covers the seller/order/refund and Phase 8 wallet/payout endpoints
  (`wallet/tests_views.py::WalletIsolationAndVisibilityTests`).
- **Catalog F-03–F-05:** store image field does not exist (documented as out of scope);
  no concurrency test on the stock floor; `escape_like` is only tested through
  `test_search_rules`.
- **Phase 0:** no standalone test asserting environment-based DB config; scheduler
  registration now has real jobs behind it (Phase 5/6) and each is exercised by its
  service tests.
- **All later phases (corrected 2026-12-17):** the money/order tests now exist for
  T-01…T-07, T-13…T-18, T-20, T-21, T-22, T-27, T-28, T-32, T-34, T-36, T-37,
  AC-02 payout lines, AC-03…AC-08 and AC-09 except the P1 dispute line; remaining
  report/Demo Controls tests are **Phase 9**, and P1 lines stay open.

### 3.5 Bugs found (ranked)

#### Fixed on 2026-12-02 (previously reported, verified fixed)

1. **7 auth tests never run in CI — FIXED.** `pytest.ini` now sets
   `python_files = tests.py test_*.py tests_*.py`; both runners collect the same 92 tests.
2. **`seed_demo` was a stub — FIXED.** `core/management/commands/seed_demo.py` now seeds
   the demo data and is mock-only; verified on a fresh database (8 users, 4 categories,
   2 stores, 8 products) and idempotent on a second run.
3. **Keyword-based audit-reason rule — FIXED.** `core/audit.py` now uses an explicit
   `requires_reason=True` contract and raises `ValueError` on a missing/blank reason.
   `core/tests_audit.py` proves the old keyword behaviour no longer applies.
4. **15 ruff errors / CI didn't lint — FIXED.** `ruff check .` reports **0 errors** and
   `.github/workflows/ci.yml` now runs it.
5. **Uncommitted work in the tree — FIXED.** The tree was clean at the start of this pass;
   the earlier work is committed on feature branches.
6. **Dead `CSRFMiddlewareFix` and root `templates/home.html` — FIXED.** Both were removed
   in commit `824e50c`.
7. **Missing self-hosted Vazirmatn font — FIXED.** Font files and `static/css/fonts.css`
   now exist.
8. **Missing `.env.example`, backup/restore scripts, HTTPS/HSTS, rules page — FIXED.**
   Each was added and verified on 2026-12-02 (see the checklist evidence).
9. **`revoke_user_sessions` was never called — FIXED.** Logout and the admin revocation
   endpoint call it; `accounts/tests_sessions.py` covers it.
10. **Secret rotation (original audit finding) — recorded as resolved on 2026-11-20.**
    The audit recorded that the DB password was rotated and `DJANGO_SECRET_KEY`
    regenerated. I did **not** re-read `.env` values during this pass, so I cannot
    independently re-confirm the current values — only that `.env` is still gitignored and
    was never committed.

#### Still open (real remaining issues)

1. **MEDIUM — role mismatch returns 404, while PRD AC-01 asks for 403**
   (`accounts/permissions.py:13` raises `Http404`). This is deliberate (hides endpoint
   existence) and the tests accept `(403, 404)`, but it is still a documented divergence
   from the PRD and should be written back into AC-01 or changed in code.
2. **MEDIUM — schema drift for the mock gateway. — RESOLVED 2026-12-06 (Phase 4 step 4).**
   `core/sql/schema.sql:539-542` declares `mock_gateway` / `mock_gateway.mock_transaction`,
   but no migration created either. `payments/0001_create_mock_gateway.py` now creates both
   (mock mode only, `CREATE TABLE IF NOT EXISTS` with the same DDL) and the table exists on
   the dev DB. See the checkout section above for evidence.
3. **LOW — no real background jobs yet. — RESOLVED 2026-12-16 (Phases 5–7).**
   `JOBS` now registers `expire_reservations`, `reconcile_payments`,
   `enforce_seller_sla`, `auto_complete_orders` and `poll_refunds`, each with a
   real service and tests; the live demo-mode scheduler added and ran all five.
4. **LOW — `accounts` app has no migrations** while being in `INSTALLED_APPS` (only
   `accounts/migrations/__init__.py`). It works because `AUTH_USER_MODEL` lives in `core`.
   Confusing, not broken.
5. **LOW — Dev Inbox shows plain-text OTPs by design** in mock mode. The live-mode 404
   guard is tested; this is a demo-only risk, not a production bug.
6. **LOW — phone-width and accessibility are only marker-tested.** Media-query text and
   labels/skip-link/focus styles are asserted in tests, but no real browser, keyboard,
   screen reader or contrast tool was used. Not a code bug, but the claims must stay
   qualified.

---

## Follow-up changes since the audit baseline

Baseline: `5e5436a 2026-11-20 docs: add audit, architecture, presentation and verification reports`.
At the tip inherited from `feat/security-ops-a11y` (`169a33b`) there were **31 commits**
after the baseline. This documentation pass adds its own documentation commits on top.
`git diff --name-only 5e5436a..HEAD` now lists **70 changed files** (taken from git, not
from memory).

**Documents and repo config (10):** `.env.example`, `.github/workflows/ci.yml`,
`.gitignore`, `AUDIT.md`, `Checklist.md`, `DEMO_RUNBOOK.md`, `PRESENTATION_NOTES.md`,
`PRD.md`, `PROGRESS.md`, `TEAM.md`.

**Accounts (9):** `accounts/backends.py`, `accounts/mixins.py`, `accounts/otp.py`,
`accounts/templates/accounts/request_otp.html`,
`accounts/templates/accounts/verify_otp.html`, `accounts/test_login_e2e.py`,
`accounts/tests_flows.py`, `accounts/tests_sessions.py`, `accounts/views.py`.

**Catalog (4):** `catalog/migrations/0001_initial.py`, `catalog/models.py`,
`catalog/services.py`, `catalog/tests.py`.

**Config (2):** `config/settings.py`, `config/urls.py`.

**Core (20):** `core/apps.py`, `core/audit.py`, `core/logging_filters.py`,
`core/management/commands/run_scheduler.py`, `core/management/commands/seed_demo.py`,
`core/middleware.py`, `core/request_context.py`, `core/startup.py`,
`core/templatetags/__init__.py`, `core/templatetags/persian_tags.py`, `core/tests.py`,
`core/tests_accessibility.py`, `core/tests_audit.py`, `core/tests_logging.py`,
`core/tests_rules.py`, `core/tests_scheduler.py`, `core/tests_security.py`,
`core/tests_seed.py`, `core/tests_startup.py`, `core/views.py` (deleted).

**Tooling and static assets (11):** `pytest.ini`, `scripts/_db_common.ps1`,
`scripts/backup_db.ps1`, `scripts/check_db_guards.sql`, `scripts/restore_db.ps1`,
`scripts/test_restore.ps1`, `static/css/fonts.css`, `static/fonts/LICENSE.txt`,
`static/fonts/Vazirmatn-Bold.woff2`, `static/fonts/Vazirmatn-Medium.woff2`,
`static/fonts/Vazirmatn-Regular.woff2`.

**Templates (14):** `templates/base.html`, `templates/catalog/admin_categories.html`,
`templates/catalog/admin_seller_applications.html`, `templates/catalog/admin_sessions.html`,
`templates/catalog/category_detail.html`, `templates/catalog/home.html`,
`templates/catalog/product_detail.html`, `templates/catalog/search.html`,
`templates/catalog/seller_application_status.html`,
`templates/catalog/seller_product_form.html`, `templates/catalog/seller_products.html`,
`templates/dev/inbox.html`, `templates/home.html` (deleted), `templates/rules.html`.

**Grouped by what they did:** auth hardening and tests; explicit audit-reason contract;
HTTPS/HSTS and startup guard; JSON logging + redaction; backup/restore scripts;
self-hosted Vazirmatn + Jalali/toman filters; phone-width CSS; accessibility markers;
rules/privacy page; idempotent demo seed; scheduler registry without a fake heartbeat;
lint cleanup; CI additions; documentation/progress logs.

---

## STEP 4: Engineering practices check

### Version control
- **Git repo: yes.** **42 commits and 6 local branches at the 2026-12-02 check**, plus the
  documentation commits from this pass, and **no remote** (`git remote -v` is empty).
  Branches: `main`, `docs/truthful-update`,
  `feat/demo-seed-runbook`, `feat/phase0-1-hardening`, `feat/repo-hygiene-ci-secrets`,
  `feat/security-ops-a11y`. The feature branches are ancestors of
  `docs/truthful-update`, so nothing is "open" on a hosting service; there is no hosting.
- **CI status:** `.github/workflows/ci.yml` exists and now runs ruff, Django checks,
  migration drift, migrate and pytest. It triggers only on push/PR **to `main`**, and
  because there is **no remote it has never run**. **I could not verify CI on GitHub.
  No PR exists and none could be opened without a remote.**
- **Branching rule:** `BRANCHING.md` says feature branches + PRs + no direct pushes to
  main. **Reality improved:** feature branches now exist and this work is on its own
  branch, but there is still **no remote and no PR**, and the branch has not been merged.
  At the start of this pass `main` was **38 commits behind** this branch (36 behind
  the inherited tip at `169a33b`) and did not contain `AUDIT.md`, `PROGRESS.md` or
  `PRESENTATION_NOTES.md`. The rule is still not fully followed.
- **Commit history quality:** 33 commits existed after the audit baseline at the start of
  this pass; the documentation commits add to that. Each is a focused phase-sized change
  (`feat(auth)`, `fix(logging)`, `test(auth)`, `ci:`, `docs:`). No sign-off/review trail
  (no PRs), but messages are clear.
- **`.gitignore`:** now covers `.venv/`, `.env`, `__pycache__/`, `*.pyc`, `db.sqlite3`,
  `private_uploads/`, `.pytest_cache/`, `.ruff_cache/`, `OpenCodeTest/`,
  `_test_private_uploads/`, `.vscode/`, `backups/`. Re-verified 2026-12-02; the earlier
  "incomplete" finding is fixed.
- **Secrets committed: none.** `git log --all -- .env` is empty — `.env` was never
  tracked. `.env.example` now documents the variables. ✅ (The original audit's note
  about rotating the local DB password is recorded as done on 2026-11-20; I did not
  re-read `.env` values during this pass.)
- **Uncommitted work:** the tree was clean at the start of this pass; only documentation
  edits were made here. No application code was changed.

### How to run tests (exact commands)
```powershell
.venv\Scripts\python.exe -m pytest                 # what CI runs: 92 passed (2026-12-02)
.venv\Scripts\python.exe -m pytest -v              # verbose
.venv\Scripts\python.exe manage.py test            # Django runner: Ran 92 tests, OK
.venv\Scripts\python.exe -m ruff check .           # lint: All checks passed! (0 errors)
```

### How to run the project locally (exact commands)
```powershell
# 1. Python 3.13 + PostgreSQL running, database "dorm_marketplace" created
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python.exe manage.py migrate         # applies raw-SQL schema (verified: no pending changes)
.venv\Scripts\python.exe manage.py seed_demo       # mock mode only; demo accounts/products
.venv\Scripts\python.exe manage.py runserver       # http://127.0.0.1:8000
# optional, separate terminal (five real jobs since Phase 7):
.venv\Scripts\python.exe manage.py run_scheduler
```
Verified working end to end on 2026-12-02, including OTP login via `/dev/inbox/` and the
seed on a fresh database. There is **no Makefile / docker compose / `npm`-style single
command** — the steps are manual.

### Environment variables and configuration
- Read via `python-dotenv` in `config/settings.py:7-10` from `.env` in the project root.
- Variables used: `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`,
  `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `LOG_LEVEL`,
  `PAYMENT_MODE`, `TRUSTED_PROXY_COUNT`, `PRIVATE_UPLOADS_ROOT`, plus optional
  `DEMO_RESERVATION_TTL_MIN`, `DEMO_SELLER_SLA_MIN`, `DEMO_AUTO_COMPLETE_MIN`
  (demo timer overrides, read in `core/settings_reader.py`).
- Good: `PAYMENT_MODE` never touches the DB; the app refuses to start with the default
  SECRET_KEY or mock/demo switches when DEBUG is off (`config/settings.py`,
  `core/startup.py`).
- **`.env.example` now exists** and lists the variables (was missing in the original
  audit). `SECRET_KEY` still falls back to a hard-coded dev value when unset, but that
  value is refused outside DEBUG.

### Database setup, migrations, seed data
- **Setup:** create a PostgreSQL database `dorm_marketplace`, set `.env`, run
  `manage.py migrate`. That's it — no separate SQL to run (the full schema is inside
  `core/migrations/0001_initial.py` as raw SQL; `core/sql/schema.sql` is the readable
  copy).
- **Migrations:** four migrations are applied on a fresh DB: `core.0001`, `core.0002`
  (demo inbox), `catalog.0001` and `sessions.0001`. `makemigrations --check` → *No
  changes detected* on 2026-12-02. Models are `managed = False`, so Django never
  generates schema changes — constraints live in the raw SQL. Verified the key
  constraints/triggers again with `scripts/check_db_guards.sql`.
- **Seed data:** `system_setting` (8 rows) + `demo.dev_inbox` come from migrations.
  **The demo seed is now implemented** (was a stub): `manage.py seed_demo` on a fresh
  database created `users=8 categories=4 seller_profiles=3 stores=2 products=8`, and a
  second run created nothing. It refuses to run unless `PAYMENT_MODE=mock`.
- **Reset:** one-click reset now exists (Phase 9, 2026-12-18): mock-mode admin
  POST `/demo/controls/reset/` with typed `RESET-DEMO` + reason runs
  `core/demo_reset.py::reset_demo_data` transactionally and restores fresh
  `seed_demo` semantics; five tests in `core/tests_demo_reset.py`.
  Backup/restore and `.env.example` are present.

### Security basics
| Area | Status | Where |
|---|---|---|
| Password hashing | **N/A by design** — there are no passwords; `core/models.py:8` sets `password = None`. Auth is phone + OTP (HMAC-SHA256 hashed, `accounts/otp.py:23`) | OTP instead of passwords |
| Input validation | **Good** on existing surfaces: Django forms, service-layer checks, Iranian phone regex, integer-rial price check, 100-char dorm limit | `accounts/validators.py`, `catalog/forms.py`, `catalog/services.py` |
| Auth (who are you) | **Working** — sessions, 15-min expiry, HttpOnly/SameSite cookies, POST-only logout | `settings.py:95-102` |
| Authorization (what may you do) | **Working** for existing pages — `role_required` (404 on wrong role), ownership filters `seller_id=request.user.id` in every seller view; helpers tested | `accounts/permissions.py`, `catalog/views.py` |
| SQL injection | **Parameterized everywhere** — all raw SQL uses `%s` placeholders; ORM elsewhere; I found no string-built user input in SQL (the search query interpolates only a fixed `translate` expression, user input stays in `%s` params) | `accounts/otp.py`, `catalog/views.py:226-233` |
| XSS | **Auto-escaped** templates; explicit `|escape` on product fields; test `test_xss_escaped` | `templates/*`, `catalog/tests.py:437` |
| CSRF | **On** — middleware + `@csrf_protect` + test | `settings.py:34` |
| File upload safety | **Strong** — 5 MB/25 MP limits, real content check via Pillow, re-encode (strips metadata), random hex filename, stored outside `static/`, served through a view with owner/admin checks for inactive items | `catalog/images.py`, `views.py:420-438` |
| Secrets in logs | **Strong** — JSON logs with request IDs; redaction filter covers phone numbers, card numbers, OTP/code values and exception text; tested in `core/tests_logging.py` (8 tests) | `core/logging_filters.py`, `core/request_context.py` |
| HTTPS/HSTS | **Configured (was NOT STARTED)** — `SECURE_SSL_REDIRECT`, one-year HSTS (subdomains/preload) and secure session/CSRF cookies when `DEBUG` is off; tested | `config/settings.py:22-25`, `core/tests_security.py` |
| Encryption of national ID/IBAN | **Implemented (Phase 8, 2026-12-17)** — Fernet via `cryptography==51.0.1`, key from `PAYOUT_ENCRYPTION_KEY` env var, ciphertext in `seller_profile.national_id_enc` / `iban_enc`, masked in UI/audit, owner/admin only, missing key refuses save | `wallet/crypto.py`, `wallet/services.py`; `wallet/tests.py::ValidationAndCryptoTests` (encryption-at-rest, key-required, logging/audit exclusion, visibility) |
| Rate limiting | **Implemented** for OTP request/verify per phone+IP (DB-backed, survives restart) | `accounts/otp.py` |

### Deployment
- **Nothing exists for hosting:** no Docker, no docker-compose, no Procfile, no
  hosting config (Render/Fly/Railway), no Nginx/Caddy. `.env.example` **now exists**;
  the earlier "no .env.example" finding is fixed.
- **What does exist:** GitHub Actions CI (`.github/workflows/ci.yml`) — spins up
  postgres:18, installs requirements, runs ruff + Django checks + migration drift,
  migrates, runs pytest. Correctly written, but with no git remote it has **never
  executed**; **I couldn't verify it passes on GitHub.**
- **Recommendation (simplest realistic option for a student demo):**
  1. *Zero-cost, demo-day:* keep running on one laptop — `runserver` + `run_scheduler`
     + local PostgreSQL, exactly as verified above. This is what the PRD's "demo mode"
     is designed for.
  2. *Next step up:* push the repo to GitHub (makes the existing CI actually run), and
     add a **single `docker-compose.yml`** with `web`, `scheduler`, `db` — the tech
     stack doc already sketches it (tech-stack.md §7.1). This makes "clone → up" work
     on any machine and is the smallest real deployment.
  3. Only if going live later: one small VM (or Render/Railway) + Caddy for HTTPS.
  I recommend **option 2** as the first deployment task; nothing in the code blocks it.

---

## STEP 5: PRESENTATION_NOTES.md — REVISED

**`PRESENTATION_NOTES.md`** was created by the original audit and **revised on
2026-12-03** to match the repository. It now covers:
the current 1-minute pitch and status · tech stack + the Django 6.1.3-vs-5.2-LTS note ·
architecture in plain words · answers on version control (6 branches, no remote, CI never
run), tests (92/92), deployment, security, scaling, database design, done-vs-planned and
risks · **15 hard investor questions with honest answers** (no first-person "I can
explain every line" claim) · a **Business and market questions** section with
`[YOU MUST FILL IN]` blanks · a **Live demo script** with exact commands and clicks that
work today (and an explicit list of what cannot be shown yet) · an updated closing line.

Every "done" claim maps to evidence in Step 2/3; gaps are stated as gaps.

---

## STEP 6: Final report (snapshot of 2 Dec 2026 — superseded by the Phase 3/4 sections above)

> **Read this table as a historical snapshot, not current status.** It was written on
> 2026-12-02, before Phase 3 and Phase 4. Since then G2 was met on 2026-12-03, Phase 3
> was completed (`7816ea7`) and Phase 4 steps 1–6 were committed
> (`d2aa3aa..8f4c046`, 2026-12-05..11). The table therefore contradicts the later
> sections and git history on Phases 3–5 and on G2; the later sections win.

### Phase status table

| # | Checklist phase | Status (2 Dec 2026) |
|---|---|---|
| 0 | Setup (week 1) | **PARTIAL** — DB, config, settings reader, seed, structured logging and Jalali/toman filters work; team roles, remote/CI, real jobs and phone-width browser test remain |
| 1 | Auth, roles, audit log (F-01, F-02) | **PARTIAL** — OTP login, rate limits, roles, CSRF, session revocation, audit log + append-only triggers and T-37/AC-01 role matrix are real; financial/role-change audit and AC-01 security-event row remain |
| 2 | Seller application, catalog, store, products (F-03–F-05) | **DONE** — with one correctly-unticked blocked item (price-change/order snapshots) |
| 3 | Inventory reservation + cart (F-06, F-07) | **DONE (2026-12-03)** — reservation/release/commit services, expiry, T-02 (100/100), AC-03 (20/20) and the single-store cart are built and tested; checkout arrived in Phase 4 and scheduler wiring in Phase 5 |
| 4 | Checkout, gateway adapter, mock gateway, verify (F-08, F-09) | **DONE (Phase 4, steps 1–7; corrected 2026-12-15)** — checkout, mock/live gateway selection, callback/verify, retry and the PRD-named tests are built |
| 5 | Background jobs + double-entry ledger (F-10, F-14) | **DONE (2026-12-16)** — ledger postings (paid, completed, refund), five real jobs, zero-sum and append-only proven |
| 6 | Fulfilment, delivery info, timeline (F-11, F-12) | **DONE (2026-12-15)** — full state machine, history, seller dashboard/SLA, delivery info, timeline, jobs; refund money added in Phase 7 |
| 7 | Cancellation and refunds (F-13) | **DONE (2026-12-16)** — PRD 7.5 cancellation table, full refund service and ledger posting, admin refund_failed queue, delayed/failed modes, `poll_refunds` job; see the F-13 section above |
| 8 | Seller wallet and payouts (F-15) | **DONE (2026-12-17)** — wallet page, encrypted details/approval, payout request/hold, admin queue, mark-paid/reject/bank-return, adjustment service only, real-order seed; P1 adjustment UI/BR-36 not built |
| 9 | Reports and demo tooling (F-16, F-17) | **DONE, mock mode only (updated 2026-12-18)** - seller reports, admin financial dashboard, admin orders/payments, audit-log search, Demo Controls and one-click reset are built and tested; P1 report items and the manual G4 rehearsal remain open |
| 10 | Cross-cutting security/privacy/NFR | **PARTIAL** — HTTPS/HSTS, backups, rules page, logging, Jalali filters, accessibility markers and Phase 8 IBAN/national-ID encryption are in place; real-browser/keyboard pass, SEC-11 frequency alerts and the AC-01 security-event row remain open |
| 11 | P0 test gate (T-01…T-37) | **PARTIAL (updated 2026-12-17)** — T-01…T-07, T-13…T-18, T-20, T-21, T-22, T-23, T-27, T-28, T-32, T-34, T-36, T-37, AC-01, AC-03…AC-08, AC-02 payout lines and AC-09 except its P1 dispute line are covered (347 tests); Phase 9 report/Demo Controls tests and P1 lines remain |
| 12 | Demo rehearsal / definition of done | **NOT STARTED** — backup/restore only |
| 13 | P1 backlog | **NOT STARTED** (correctly gated on G3) |

**Gates (updated 2026-12-17):** **G1, G2 and G3 are MET**; G4 is not, because Phase 9
reports/Demo Controls and the actual end-to-end rehearsal are still missing (Phase 8
wallet/payout code is built and tested).

### Top 5 problems

1. **The money flow is built through payouts — corrected 2026-12-17.** Cart,
   checkout, payments, ledger postings, jobs, fulfilment, refunds and wallet/payouts
   exist and are tested; reports and demo tooling (Phase 9) remain the schedule risk.
2. **No git remote, so CI has never run and no PR can be opened or merged** — at the start
   of this pass `main` was 38 commits behind this branch (36 behind the inherited tip) and
   lacked `AUDIT.md`, `PROGRESS.md` and `PRESENTATION_NOTES.md`. The branching rule is only
   partly followed: feature branches exist, but there is no hosting/PR/CI step.
3. **The demo cannot run end to end — corrected 2026-12-17.** Steps through payment,
   seller acceptance, handover, completion, cancellation, refund and payout are now
   built and automated-tested; the reports, reset, "run jobs now" and Demo Controls
   steps are still **BLOCKED BY Phase 9**, and no real rehearsal has been run.
4. **Background jobs and ledger posting — RESOLVED through Phase 8 (2026-12-17).**
   The scheduler runs five real jobs (including `poll_refunds`) and the ledger posts
   paid, completion, refund-before-completion and payout events; reports remain absent
   (Phase 9).
5. **Remaining correctness/documentation gaps** — role mismatch returns 404 while AC-01
   asks for 403 (`accounts/permissions.py:13`); `core/sql/schema.sql` declares a
   `mock_gateway` drift was reconciled in Phase 4; T-23 now covers the existing endpoints
   through Phase 8, but SEC-11 frequency alerts and AC-01's security-event row remain
   open; phone-width, keyboard and screen-reader behaviour have not been tested in a real
   browser.

### Recommended fix order (do NOT start now — this is the plan)

1. **Unblock delivery (hours):** add a git remote, push `docs/truthful-update`, open one
   PR, let CI run for real, then merge. This is the only way to satisfy the original
   "one PR, merge after green CI" rule. *(Blocked in this environment: no remote, no gh.)*
2. **Close the small correctness gaps (hours):** decide whether AC-01 accepts 404 or must
   return 403 and write the decision into the PRD; reconcile `mock_gateway` in
   `core/sql/schema.sql` with the migrations when Phase 4 starts.
3. **Build the stock/cart gate (Phase 3):** server-side cart + atomic reservation, then
   T-02 (100 runs) and T-03 to pass G2.
4. **Then the money flow in PRD dependency order:** checkout + mock gateway + verify
   (Phase 4) → ledger postings + the 5 jobs (Phase 5) → fulfilment (Phase 6) → refunds
   (Phase 7) → wallet/payouts (Phase 8) → reports + Demo Controls (Phase 9), then G3 and
   the demo rehearsal (G4).
5. **Before presenting:** real-browser phone-width check, keyboard/screen-reader pass,
   live-mode lockout drill, backup/restore drill, and a full rehearsal of
   `DEMO_RUNBOOK.md` on a fresh seeded database.

### What I changed (per your rules)

- **No application code was modified.** Only `PROGRESS.md`, `Checklist.md`, `AUDIT.md`,
  `PRESENTATION_NOTES.md` and `DEMO_RUNBOOK.md` were edited; the app and tests ran as-is.
- **Files created by the original audit:** `AUDIT.md` and `PRESENTATION_NOTES.md`.
- **Temporary file from the original audit:** `_audit_db_check.py` (read-only DB
  inspection) was created and **deleted** afterwards.
- **Processes:** a temporary dev server on port 8765 was started for the original smoke
  test and stopped.
- **2026-12-02/03 documentation pass:** added the current verified facts to
  `PROGRESS.md`, re-checked every checklist phase, and revised this audit in place. No
  secrets were printed and no code was changed.

---

## Phase 9 final verification addendum (2026-12-19, branch `feat/phase9-reports-demo-tools`)

Five checks run sequentially on the final tree (exit 0 for each; logs under
`%TEMP%\phase9_step8_final`):

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q -s` | **417 passed, 1 warning, 434 subtests passed in 87.25s** (warning: expected Pillow `DecompressionBombWarning` test) |
| `.venv\Scripts\python.exe manage.py test` | **Ran 417 tests in 81.248s, OK**; `T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`; `AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.` |
| `.venv\Scripts\ruff.exe check .` | **All checks passed!** |
| `.venv\Scripts\python.exe manage.py check` | exit 0; only the intentional `core.W001` warning when `PAYOUT_ENCRYPTION_KEY` is unset in the operator shell (tests generate their own test key) |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | **No changes detected** |

Phase 9 scope delivered: seller reports (F-16), admin financial dashboard,
admin orders/payments, audit-log search, mock-only Demo Controls and one-click
reset (F-17), rewritten `DEMO_RUNBOOK.md` / corrected `PRESENTATION_NOTES.md`,
and named tests (`core/tests_demo_controls.py`, `core/tests_demo_reset.py`,
`wallet/tests_seller_reports.py`, `reports/tests.py`, `reports/tests_audit.py`,
`orders/tests_admin.py`, `payments/tests_ac12.py`, `core/tests_phase9_named.py`,
`core/tests_demo_walkthrough.py`).

Deliberately not built: P1 items (CSV export F-27, notifications, disputes,
settings UI, transaction-history pages, data-health page, S7/S8/S9/S11,
admin adjustment UI/BR-36), Phase 10, live gateway adapter. `Checklist.md`
G4 rehearsal items, real-browser/keyboard/team items and P1/Phase 10 remain
unticked. No push, PR or `gh` was performed.

### Phase 10 step 6 — final verification and docs (2026-12-19)

Docs corrected where stale: `DEMO_RUNBOOK.md` (Phase 10 automation/live safety
done, manual G4 open, `REHEARSAL_SHEET.md`, latest Chrome rerun/quick
checklist), `PRESENTATION_NOTES.md` (19 Dec status, Phase 10 automated vs
manual distinction, 375×812/1280×800 viewport, remaining gaps accurate),
`Checklist.md` (439-test status and sheet reference, no human ticks). Real vs
simulated split unchanged. Named rerun: **47 passed, 79 deselected, 129
subtests passed in 27.80s** covering AC-10, T-23, T-36, T-37, AC-12, reset,
PRD 12.7 walkthrough/ten-repeat, stale/concurrent reset and live safety.
Three sequential full-suite runs all passed: **439 passed, 1 warning, 494
subtests passed** in 128.39s / 126.27s / 126.75s (no flakes). Real-Chrome
browser rerun: **5 passed in 59.15s**. Final five checks, sequential, exit 0
each (logs `%TEMP%\p10_step6_checks`): `pytest` **439 passed, 1 warning, 494
subtests passed in 124.12s**; `manage.py test` **Found 439 / Ran 439 in
122.272s, OK** (T-02 100/100, AC-03 20/20, cold start total 18.58s); `ruff`
**All checks passed!**; `manage.py check` exit 0 (only intentional `core.W001`);
`makemigrations --check --dry-run` **No changes detected**. Human/G4 items
remain unticked; SEC-09 live two-admin bootstrap not built, awaiting user
decision.

### Phase 10 step 5 — human rehearsal sheet (2026-12-19)

Created `REHEARSAL_SHEET.md` in Persian with exact URLs, seed logins, expected
results, unticked pass/fail boxes, what-I-saw and tester/device/date fields for
every PRD 12.7 step, the pre-flight list, human/device/team Checklist items,
strict two-run G4 sign-off, and an "if it breaks on stage" recovery page.
P1 steps are marked not built; all boxes stay unticked and `Checklist.md` was
not changed because no real user rehearsal results were provided.
`scripts/check_encoding.py` passed (`OK: 238 tracked text files have no BOM or
mojibake`).

### Phase 10 step 4 — live-mode safety verification (2026-12-19)

Commit `61ab1de`. Fixed a real doc/code gap: `MOCK_REFUND_MODE` was missing
from `core/startup.py::DEMO_ONLY_ENV_VARS`, and
`core/settings_reader.py::get_mock_refund_mode` read the env override and
`demo.setting` row outside mock mode despite its docstring. Now live startup
refuses `MOCK_REFUND_MODE` and the getter returns the default immediately in
live mode. No live gateway adapter or admin bootstrap was built.

Evidence: `core/tests_live_safety.py` (4 tests, 40 subtests) proves safe live
startup/refusal of every mock setting and demo override, 404 with unchanged
state for every mock gateway / Dev Inbox / Demo Controls / reset route under
admin and anonymous clients with enabling query/header/cookie inputs, zero
`demo.setting` SQL across live readers/control state and live admin/buyer
pages even with sentinel rows and env overrides; `core/tests_startup.py`
includes `MOCK_REFUND_MODE`; `wallet/tests_live_sim.py` proves live payout
HTML has no simulated label and service/HTTP reject blank or `DEMO-<id>`
references without changing status, reference, hold, ledger or audit. SEC-09:
`seed_demo` creates two mock-mode demo admins, but no live-mode two-admin
bootstrap exists; reported and awaiting user decision.

Actual final five checks (sequential, exit 0 each, logs
`%TEMP%\p10_step4_checks`): `pytest` **439 passed, 1 warning, 494 subtests
passed in 129.24s**; `manage.py test` **Ran 439, OK** in 122.204s (T-02
100/100, AC-03 20/20, cold start total 18.22s); `ruff` **All checks passed!**;
`manage.py check` exit 0 (only intentional `core.W001`);
`makemigrations --check --dry-run` **No changes detected**. One fix loop: first
ruff run failed on two SIM117 nested-`with` statements in the new test file.

### Phase 10 step 3 — demo hardening automation and failure cases (2026-12-19)

Commit `52e1a22` adds `core/tests_demo_hardening.py` (15 tests, 13 subtests)
and fixes the real defects found: retry double-click replay in
`orders/checkout.py::retry_payment`, deleted-actor foreign-key 500 in
`core/audit.py::write_audit`, same-store cart replace duplication in
`cart/services.py::add_to_cart`, duplicate category-name 500 and seller-store
second-click 403 in `catalog/views.py`, plus one-shot tokens for simple create
forms (`core/form_tokens.py`, cart/product/image/category templates) and a
browser submit guard in `templates/base.html`.

New evidence: ten consecutive fresh-reset PRD 12.7 walk-throughs with every run
named by `walkthrough_run=1..10`; every `MOCK_REFUND_MODE` (`success`,
`delayed`, `fail`) through rejection, `poll_refunds`, admin queue/retry and
reset; scheduler-not-running honesty plus documented Run jobs now recovery;
missing `PAYOUT_ENCRYPTION_KEY` clear message/no crash/no stored data; stale
session after another admin resets (clean 404/redirect, fresh login works) and
deleted-actor audit regression; two concurrent admin resets behind a PostgreSQL
barrier leaving one consistent fresh seed; browser Back after payment in HTTP
and real Chrome; double-click POST coverage for every POST form/button
(`DoubleClickEveryPostButtonTests`, 6 tests); and an HTTP-only cold start that
creates a scratch PostgreSQL database, runs real migrate/seed, starts real
`runserver`/`run_scheduler` subprocesses and drives the whole demo with stdlib
HTTP only.

Actual outputs (2026-12-19): `pytest -q -s core/tests_demo_hardening.py`
**15 passed, 13 subtests passed in 39.39s**; cold start
`COLD START (HTTP-only): migrate=3.06s seed=2.43s server+scheduler=3.14s
demo_flow=8.67s total=17.65s` (and `18.68s` in the `manage.py test` run);
`pytest -q -s core/browser_checks.py` **5 passed in 58.53s** with the new
`test_browser_back_after_payment_cannot_pay_twice` in Chrome 159.0.8154.108.
Five checks after step 3, sequential, exit 0 each (logs
`%TEMP%\p10_step3_checks`): `pytest -q -s` **434 passed, 1 warning, 447
subtests passed in 130.64s**; `manage.py test` **Found 434 / Ran 434, OK** in
123.221s (`T-02 result: 100/100 ...`, `AC-03 result: 20/20 ...`); `ruff check .`
**All checks passed!**; `manage.py check` exit 0 (only intentional `core.W001`);
`makemigrations --check --dry-run` **No changes detected**. `DEMO_RUNBOOK.md`
sections 8.12 and 8.13 document cold start and every failure/recovery case.
Manual G4/human/hardware/team/keyboard/live-mode items stay unticked.

### Phase 10 step 2 — real-browser Playwright checks (2026-12-19)

Added `playwright==1.66.1` to `requirements.txt` and `core/browser_checks.py`
(4 tests using a real `StaticLiveServerTestCase`, real seeded test database and
installed Google Chrome 159.0.8154.108 via Playwright; Playwright's bundled
Chromium download returned HTTP 403 here, Edge 158 is an installed fallback;
system Firefox/WebKit were not driven). The file/class stay outside default
pytest and `manage.py test` discovery so the normal five checks need no browser;
run separately with `pytest -q -s core/browser_checks.py`. Covered in real
browser: OTP UI login via Dev Inbox, seller-application approval,
browse/cart/checkout, mock S1, seller accept/ready, buyer Received, fake
encrypted payout details/approval/request/mark-paid/masked display, reports,
Audit Log, forged callback security event, S5 + Run jobs now (only payment
`created_at` backdated past the 5-minute threshold), S6 duplicate callback
(one credit), 375×812 phone and 1280×800 desktop layouts over 19 pages
(overflow, RTL, labels, uncovered controls, console errors) saving 38
screenshots to gitignored `browser_screenshots/`, and skip link + keyboard-only
OTP login/search/add-to-cart + visible focus + accessible control names/no
positive tabindex over 9 pages. Also fixed missing favicon link in
`templates/base.html` (console 404). Run: `pytest -q -s core/browser_checks.py`
**4 passed in 58.67s** (separate browser command; excluded from the normal
five checks). Five checks after step 2, sequential, exit 0 each: `pytest`
**419 passed, 1 warning, 434 subtests**; `manage.py test` **Found 419 / Ran
419, OK** (T-02 100/100, AC-03 20/20); `ruff` **All checks passed!**;
`manage.py check` exit 0 (only intentional `core.W001`);
`makemigrations --check --dry-run` **No changes detected**. Manual
Safari/Firefox/WebKit, screen-reader, contrast and second-device checks remain
unticked.

### Phase 10 step 1 — deep backup/restore round trip (2026-12-19)

Added `scripts/test_backup_restore.ps1` and `core/tests_backup_restore.py`. The
script creates two throw-away databases, migrates/seeds the source through the
real commands, stores fake encrypted payout details through the real wallet
services, takes a real custom-format `pg_dump` with `backup_db.ps1`, restores it
with `restore_db.ps1`, and compares 38 table row counts (277 rows), ledger
counts/totals/zero-sum (8 entries, 2 transactions), `v_seller_wallet` and
`v_platform_summary`, all 8 user triggers on the append-only tables (enabled and
named), 384 constraints, and encrypted payout bytes; it scans the dump for the
key and fake plaintext identity values and confirms the dump is ignored and
untracked. Real run: `PASS: backup -> restore -> verify (38 tables, 277 rows,
8 ledger entries, 2 ledger transactions, 8 triggers, 384 constraints,
1 encrypted payout fixture)`. Five checks after step 1, sequential, exit 0 each:
`pytest` **419 passed, 1 warning, 434 subtests**; `manage.py test` **Found 419 /
Ran 419, OK** (T-02 100/100, AC-03 20/20); `ruff` **All checks passed!**;
`manage.py check` exit 0 (only intentional `core.W001`);
`makemigrations --check --dry-run` **No changes detected**.

### STEP 0 / STEP 1 verification addendum (2026-12-19)

STEP 0 re-verified the tip `8aa331a` with all five checks and named tests; the
STEP 0b item files gave **30 passed, 12 subtests passed**, AC-12 **5 passed** and
the exact AC-09 cited set **14 passed, 5 subtests passed**. STEP 1 fixed three
test-only defects in commit `2d5e4c3`: duplicate `demo_reset` action, the
order-dependent live-mode `NoReverseMatch` in two Demo Controls tests when run
alone, and the CSRF-token false-positive risk in the pay-page no-card scan. Run
jobs now, forged callback/timer/refund-mode live isolation and reset trigger
re-arming were verified (the reset test asserts all eight user triggers on the
three append-only tables are enabled after normal, refused and failed paths). The
full 11-item STEP 0b table, AC-09 line-by-line table, fix-loop record and exact
commands/URLs/env-var names are in `PHASE9_REPORT_ADDENDUM.md`. Final five checks
after the fix (2026-12-19, sequential): `pytest` **417 passed, 434 subtests**;
`manage.py test` **Ran 417, OK** (T-02 100/100, AC-03 20/20); `ruff` all checks
passed; `check` exit 0 (only the intentional `core.W001`); `makemigrations
--check --dry-run` no changes.

---

## Auth, form-error, "My account" change audit — 2026-12-22 (OD-01 reversed)

**Scope actually changed:** only accounts/auth/profile code and their tests plus the
new `password_reset_token` table and `app_user.password` column; payments, ledger,
refunds, wallet logic and existing business services were not modified. Branch
`feat/accounts-profile-password`.

### What was found and fixed

1. **Invalid phone errors were swallowed (CHANGE 1).** The old
   `accounts/views.py::RequestOtpView.post` computed `PhoneForm` errors, then
   ignored them and always rendered `{'sent': True}`; the template had no error
   block. `accounts/validators.py` now returns Persian messages for empty, wrong
   length, non-Iranian mobile and non-digits, normalizes Persian/Arabic digits and
   accepts `+98`/`0098`/`98` prefixes; `request_otp.html`/`verify_otp.html` and
   the password templates render field errors next to the input with
   `role="alert"`.
2. **Form audit findings (honest):** seller application, store, product and admin
   category screens already used `form.as_p` and therefore rendered Django field
   errors next to inputs (Django's Persian locale gives "این فیلد لازم است.");
   checkout and payout-details views use the shared `messages.error` block in
   `templates/base.html`. These were not broken, but were untested at the
   response-text level; `core/tests_form_error_display.py` now pins each one.
   `accounts/tests_flows.py` pins the phone/password error text in responses.
3. **OTP login replaced by phone + password (CHANGE 2, OD-01 reversed).**
   Signup creates a buyer with a hashed password and writes `account.signup`;
   duplicate signup returns the same generic message and never overwrites the
   existing password. Login uses `PhoneBackend` with per-IP (30/60 min) and
   per-phone (10/15 min) limits plus lockout after 5 wrong passwords/15 min;
   unknown phone and wrong password return the identical Persian error; blocked
   users are audited. Password validators (min 8, not all digits, not common,
   not equal to phone) show Persian errors. Change-password checks the current
   password, revokes other sessions, audits `password_changed` with no secret,
   and updates the current session. Hashes are salted Django hashes; passwords,
   hashes and OTP codes are checked absent from logs/audit/HTML. A test-only
   faster PBKDF2 hasher (`accounts.hashers.FastPBKDF2PasswordHasher`, real
   PBKDF2-SHA256, 1000 iterations) is selected only under pytest/`manage.py test`.
4. **Optional phone ownership.** OTP request/verify now require an authenticated
   user and mock mode; they verify only `request.user.phone`, never create users
   or log anyone in, audit `phone_verified`, and return 404 outside mock mode.
5. **Forgot-password (approved design, implemented).** Admin issues a one-time
   link from `/manage/users/` with a mandatory reason (audit
   `password_reset.issued`, no token stored in audit). Only the SHA-256 hash of
   the token is stored in `password_reset_token`; it expires after 30 minutes,
   is single-use, invalidates older unused links and is consumed on success.
   Completion validates the new password, revokes all sessions of that user,
   audits `password_reset.completed` with no secret, and works in live mode
   without SMS. New issue invalidates earlier links; changing password
   invalidates an outstanding link. `core/demo_reset.py` now includes the new
   table in its table list/delete order.
6. **Seeded demo accounts.** Mock-only `seed_demo` assigns the obviously fake
   password `DemoPass-2026!` (hash only) to seeded users missing a password; it
   is idempotent and still refuses non-mock mode. `core/tests_seed.py` asserts
   hashes, no plaintext storage and the updated instructions.
7. **"My account" (CHANGE 3).** `/account/` is owner-only, accepts no user id in
   the URL; `/account/<id>/` 404s for any other id (including admin looking at
   another user), own id redirects to `/account/`. Buyers see phone (own only),
   editable display name (audited `profile.display_name_updated`), roles,
   Jalali join date, change-password link and own orders with a link to
   `/orders/`. Sellers additionally see application status/rejection reason,
   store details (name, description, category, delivery instructions/contact),
   product count, wallet link and payout-details status with **masked** national
   ID/IBAN (PRV-03). Dorm/building is never rendered (PRV-01); password hashes
   are never rendered. Pending/rejected applicants see status/reason only, no
   store or wallet/payout section. Nav shows "حساب من" for authenticated users.

### Replaced OTP tests (none deleted; reasons)

- `accounts/tests_flows.py`: `test_end_to_end_otp_login_creates_a_buyer` →
  `test_end_to_end_signup_then_login_creates_a_buyer` (new signup/login flow);
  `test_per_ip_limit_blocks_the_eleventh_request` →
  `test_per_ip_limit_blocks_the_31st_login_attempt` (login limit is 30/60 min);
  `test_registered_and_unregistered_numbers_get_the_same_response` →
  `test_registered_and_unregistered_numbers_get_the_same_login_response`;
  OTP lockout/resend/expired tests replaced by password lockout tests and
  optional-OTP verification tests (`OptionalPhoneVerificationTests`), plus new
  password-validator, duplicate-signup, change-password and Persian phone-error
  tests.
- `accounts/tests_auth.py`, `accounts/test_login_e2e.py`,
  `accounts/tests_role_mismatch.py`: adapted to signup/login and optional
  mock-only OTP semantics (live 404, no auto-login/account creation).
- `core/tests_logging.py`: `PasswordAndOtpLoggingTests`
  (`test_password_never_appears_in_logs_or_audit`, `test_otp_code_never_appears_in_logs`);
  OTP request-failure test signs in first because OTP now requires auth.
- `core/tests_demo_hardening.py`: double-click OTP-login test replaced by a
  double-click password-login test; walkthrough helper now logs in with phone +
  password.
- `core/tests_seed.py`: Dev Inbox login instruction assertions replaced by
  `/accounts/login/` + demo-password hash assertions.
- `core/browser_checks.py`: keyboard login uses phone + password.
- Untouched: session expiry/logout tests, blocked-user login audit, cooldown
  helper checks still used by OTP, role-matrix tests.

### New tests and observed results

- `accounts/tests_flows.py` (password login, rate limits, validators, duplicate
  signup, change password, optional phone verification, role matrix).
- `accounts/tests_password_reset.py` (7 tests: hashed one-time token, single
  use, expiry, re-issue invalidation, admin-only/reason, live mode, password
  change invalidates link).
- `accounts/tests_profile.py` (8 tests: anonymous redirect, cross-profile 404,
  buyer minimal data/no hash/other phones, own orders, seller masked payout/no
  dorm, rejected applicant sees reason only, audited display name, mock-only
  verification link).
- `core/tests_form_error_display.py` (6 tests for seller application, store,
  product, admin category, checkout and payout details).
- `core/tests_seed.py` updated password hash/demo password assertions.

Final five checks run sequentially on 2026-12-22 (final tree):
`pytest -q -s` → **475 passed, 1 warning, 494 subtests passed in 172.05s**
(expected Pillow `DecompressionBombWarning`); `manage.py test` → **Ran 475
tests in 222.091s, OK** (T-02 **100/100**, AC-03 **20/20**, COLD START total
68.96s); `ruff check .` → **All checks passed!**; `manage.py check` → **System
check identified no issues (0 silenced).**; `makemigrations --check --dry-run` →
**No changes detected**. `scripts/sandbox_smoke.py` → **SANDBOX SMOKE: PASS**
(new buyer signup/login + new seller + admin; refund modes fail→success; final
ledger balanced). Browser Playwright checks **were rerun after the change** on
2026-12-22: `pytest -q -s core/browser_checks.py` → **5 passed in 53.77s**
(Google Chrome; covers phone + password login via the UI, keyboard-only login,
search/add-to-cart, 19 pages at phone/desktop widths).

### Fix loops (root-cause fixes, no test weakening)

- Form-error test initially used the wrong Persian wording; live response showed
  Django's Persian locale text "این فیلد لازم است." — test corrected.
- Seller-store error test posted as a seller who already had a store (view
  correctly redirects); test now creates a fresh approved seller without a store.
- `demo_reset` table list/delete order extended for `password_reset_token`
  (otherwise plain DELETE of `app_user` would violate the new FK).
- Signup and reset completion wrapped in `transaction.atomic()` after review.

### Remaining limits/blockers

- No real SMS provider or real phone-ownership verification; OTP is mock-only
  and optional. Forgot-password is admin-issued only (no self-service SMS/email).
- Manual G4 rehearsal still unrun/unticked; existing environment/settings gaps
  (SEC-09 live two-admin bootstrap, live payment adapter) are unchanged.
- `get_session_auth_hash` intentionally remains `pk:status` so the existing
  demo-reset test (second admin tab stays signed in after reset) keeps its
  documented behavior; explicit revocation handles other-session logout on
  password change/reset.

---

## UI redesign, opt-in room label and in-app notifications audit - 2026-12-23 (branch `feat/ui-redesign-notifications`)

### What was built

- **Schema (unmanaged tables):** `core/migrations/0006_store_product_ui_fields.py`
  added `store.public_room_label`, `show_public_room` (default false),
  `room_consent_prompted`, `product.unit` and `product.badge`;
  `core/migrations/0007_notification_in_app_fields.py` added
  `notification.event_key`, `message`, `link` and the unique index on
  `(user_id, event_key)`; matching definitions are in `core/sql/schema.sql`.
  `core/demo_reset.py` includes `notification` in its reset/delete order.
- **Features 1–6:** `catalog/discovery.py` computes completed-order counts,
  weekly best sellers, badges/stock labels and a cached privacy-safe live feed;
  `catalog/views.py`/`urls.py` implement one-row home pagination, the
  `/products/more/` HTML fragment with `X-Has-More`/`X-Next-Page`, `?page=N`
  fallback and the seller consent endpoint; `catalog/services.py`/`forms.py`
  save unit/badge/consent and audit every consent change. Templates:
  `_product_card.html`, `_product_cards_fragment.html`, `home.html`,
  `product_detail.html`, `category_detail.html`, `search.html`,
  `seller_store.html`, `accounts/profile.html`.
- **Feature 7:** `core/notifications.py` provides one idempotent `notify` service
  (`ON CONFLICT (user_id, event_key) DO NOTHING`, nested transaction/savepoint
  so notification failures never break money/order flows), reminder/SLA
  helpers, and event hooks only call that service from existing paths.
  `core/notification_messages.py` holds every wording; `core/notification_views.py`
  and `templates/notifications.html` provide own-only list/mark-read/open
  actions; `core/context_processors.py` supplies header counts/roles/nav chips.
  The legacy payout-details INSERT in `wallet/services.py` is unchanged and
  keeps NULL `event_key`; tested.
- **Feature 8:** `static/css/theme.css` is the single variable-based stylesheet
  (self-hosted Vazirmatn kept, no CDN/new package); `static/js/site.js` adds
  progressive enhancements (double-submit guard, fetch show-more, modal
  Escape/close→anonymous); `templates/base.html` has the specified header/CTA
  and accessible labels. Login, signup, change password, reset, OTP, My account,
  notifications and all existing catalog/cart/checkout/payment/order/seller/
  wallet/admin pages extend the shared base theme.
- **Seed/demo:** `seed_demo` is idempotent, reuses one password hash per run,
  adds fake units/badges, one consenting seller (`09000000011`, `اتاق ۳۰۲`) and
  one unprompted/non-consenting seller (`09000000012`), and creates the sample
  order/notifications/live-feed data.
- **New tests:** `catalog/tests_ui_features.py` (features 1–6) and
  `core/tests_notifications.py` (feature 7, event hooks, DB unique index,
  ownership 404s, reminders/SLA, safe wording/XSS).

### Existing test changes (none deleted/weakened; reasons)

1. `orders/tests_checkout.py`, `payments/tests_callback.py`,
   `payments/tests_mock_gateway.py`: "no card fields / only hidden inputs" tests
   now ignore exactly the new visible site-wide header search input
   `id="home-search"`; every other input must still be `type="hidden"` and all
   no-card markers remain enforced. This is a legitimate expected UI change
   (the redesigned header has a visible search box on every page).
2. `core/tests_demo_hardening.py`: the cold-start HTTP demo test fetches
   `/?page=2` instead of `/` to reach the older seeded moisturizer because the
   redesigned home intentionally shows one row first; timeout/retry/reset logic
   was not changed.
3. `orders/tests_fulfilment_concurrency.py`, `payments/tests_jobs_concurrency.py`,
   `refunds/tests_concurrency.py`, `wallet/tests_concurrency.py`,
   `inventory/tests_concurrency.py`: cleanup table lists now include
   `notification` before `app_user`, because committed notification rows now
   reference `app_user`; without this the concurrency suites failed at cleanup
   with a foreign-key error. No assertions or concurrency behavior were changed.
4. `core/browser_checks.py`: login helper now clicks the login form's submit
   button specifically (`form[action="/accounts/login/"] button[type=submit]`)
   because the new header adds an earlier search submit button on the same page;
   keyboard login assertions still prove Enter submits the password form. The
   new redesign browser test was added; existing browser checks were not removed.

### Security/privacy review

- All new user text (product/store names, unit, badge, room label, notification
  messages) is escaped in templates; tests cover `<b>`/`<script>`/`javascript:`
  payloads. Notification links are validated server-side (only local paths
  allowed for `next` and `open` redirects).
- Public surfaces never read buyer name/phone/room; the live feed caches only
  completed order ids/product names/store ids/times and reads seller consent
  fresh on every render. The private dorm/building field remains admin-only.
- Notification pages/actions are login-required and owner-filtered; cross-user
  mark-read/open returns 404 and does not mutate the row. No phone numbers,
  IBANs, amounts of other people, passwords or reset links are in notification
  texts (asserted by tests).
- No authentication, payment, ledger, refund, wallet, reservation or order-state
  logic was changed; hooks only call `core.notifications`.

### Fix loops (root-cause fixes, no test weakening)

- First full pytest after backend/UI work: 11 failures (3 new header search
  assertions, 1 home pagination cold-start, 6 concurrency cleanup FK errors).
  Fixed the legitimate test expectations above and added `notification` to
  cleanup lists; rerun passed.
- New feature tests initially failed on: a missing `cancel_reason`/`cancelled_by`
  check constraint in test order rows, Persian-digit unread count rendering,
  and a payout failure test using the wrong transition order; fixed test data
  and moved unread counts to integer + `|rials` template rendering (also fixes
  the "0 unread" truthiness bug for mark-all-read).
- Ruff failures in new tests/browser checks were fixed (imports/unused/f-string).
- Browser login failed because the broad submit-button selector picked the new
  header search button; scoped it to the login form.
- Browser layout checks found a header overlap/covered-search-button problem on
  phone and dense seller/admin headers; fixed by constraining the nav grid
  column (`minmax(0, 420px)`) and stacking logo/search/nav in a single column
  with horizontally scrollable nav pills below 900px.
- New redesign browser test initially expected 7 seeded cards but only 6 are
  active; now computes the active in-stock total. It also expected 1 unread but
  the seeded completed order already creates buyer notifications; now compares
  to the real DB unread count.
- Sandbox smoke initially expected the old home markup/seed summary; updated to
  check show-more, unit/badge, consent pop-up/label, notifications and consent
  live-feed wording; final run printed `SANDBOX SMOKE: PASS`.
- Existing browser checks: after the selector fix, 5/5 passed; then the new
  redesign browser test passed; final combined run 6/6 passed.

### Assets / mockup honesty

- `docs/design/mockup.png` is missing; only `docs/design/mockup.jpeg` exists.
- `static/img/brand/logo.png`, `mascot.png`, `wordmark.png` and
  `static/img/favicon.png` are RGBA images with transparent corners and no
  opaque white halo/checkerboard pixels on pixel inspection. The favicon exists
  and is served from `static/img/favicon.png`.
- Mockup claims not true for this system: star ratings (not built) and the
  "۷٬۰۰۰ دانشجو" social-proof number (not implemented). The hero pill
  "پرداخت امن آنلاین از طریق سایت" was originally kept as required, but
  **superseded 2026-12-24**: the hero now states «پرداخت آزمایشی با درگاه
  نمایشی (بدون پول واقعی)» and `/rules/` explains that payment/refund/payout are
  mock-demo only with no real money transfer; no real payment provider is
  connected.

### Verification and remaining limits

- Five checks and browser/smoke results are recorded with real output in
  `PROGRESS.md`; screenshots are in `docs/design/screens/`.
- No git remote/gh: no push/PR possible. Manual G4 rehearsal, real SMS/OTP
  provider, live payment adapter, public store page/new store URL and ratings
  remain not built/blocked as documented.

## UX usability fixes Phases A–E (2026-12-24, branch `feat/ux-fixes`)

Audit focus: usability problems 1–13, role/privacy visibility, honest demo
wording, and real-browser layout. No payment, ledger, refund, wallet,
reservation, order-state or authentication logic was changed; all URLs kept.

### What changed and how it was tested

- **Persian categories:** migration `catalog/0002_persian_categories.py` renames
  only the four old English seed names; `seed_demo` seeds four Persian
  categories plus `سایر`; seller description is optional with a hint. Tests:
  `core/tests_ux_phase_a.py::PersianCategoryMigrationTests`,
  `OtherCategoryApplicationTests`; seed count updates 4→5 in seed/demo tests.
- **One account menu / logout / button hierarchy:** header has one
  keyboard-accessible account dropdown and one «خروج» POST; «خروج از همه
  دستگاه‌ها» moved to `/account/#account-security`; filled orange primary,
  outlined secondary, quiet actions. Tests: `SingleLogoutAndSecurityTests`,
  `core/tests_ux_phase_b.py::HeaderMenuTests`, browser layout/accessibility
  checks.
- **Room prompt:** only sellers with no stored choice see it; all close/Escape/
  anonymous/dismiss paths persist prompt state; explicit «دیگه نشون نده»
  (`action=dismiss`). Test: `RoomConsentDismissTests`.
- **Role panels and visibility audit:** new `/sell/` seller panel (counts,
  first-seller-oriented tiles, rebuilt product list with cover thumbnails) and
  `/manage/` admin panel with live todo counts; cart hidden for admin-only.
  `RolePanelTests` and `B4VisibilityAuditTests` request every header/menu/panel
  link for anonymous/buyer/seller/admin and require 200; POST logout, admin
  mutation endpoints, data links and fragments are documented exclusions.
- **Product images:** cap 3→5 via `catalog/0003_five_product_images.py`; create
  upload, edit multi-upload, reorder/delete keeping contiguous slots, cover
  first; detail slideshow with thumbnails, prev/next, keyboard arrows and touch
  swipe; `seed_demo` fake Pillow card images idempotent and mock-only. Tests:
  `core/tests_ux_phase_c.py` (6 tests) and legitimate updated
  `catalog/tests.py` (`test_sixth_image_refused`, gallery class marker).
- **Admin notifications:** five events call `notify_admins` (idempotent per
  event per active admin, never raises): seller application submitted, payout
  details submitted, payout requested, refund failed, unknown payment (hashed
  authority key). No phone, amount, IBAN, legal name, room or raw authority.
  Tests: `core/tests_ux_phase_d.py::AdminNotificationTests`.
- **Telegram ID and admin user detail:** optional `User.telegram_id`
  (`@username` 5–32 chars or 5–15 digits, empty clears), separate `form_type`
  POST on profile, audit `profile.telegram_id_updated`; privacy sentence beside
  field and on `/rules/`. Admin-only `/manage/users/<id>/` shows phone,
  Telegram, roles, status, store/application and recent orders, audits
  `admin.user_contact_viewed` with section names only. Tests:
  `TelegramProfileAndAdminDetailTests` and isolation assertions.
- **Order progress and guidance:** `orders/views.py` presentation helpers
  compute five steps, current step, viewer/status «حالا چه کار کنم؟» guidance,
  alerts for cancelled/rejected/refund/disputed, and real remaining-time
  countdowns (server fallback + `site.js` one-second tick). Buyer detail and
  seller cards show progress; buyer/seller lists use colored `.status-badge`.
  Tests: `core/tests_ux_phase_e.py::OrderProgressTests`.
- **Seller sales history:** seller-only `/sell/sales/` uses
  `wallet.services.seller_orders(request.user.id)` (ignores spoofed seller_id),
  shows Jalali date, product names × quantities, buyer display name only,
  subtotal/commission/net, status badge, status filter (invalid ignored) and
  20/page pagination preserving filter. No other seller's order/product/store
  and no buyer phone, Telegram ID or private note. Linked from `/sell/`,
  `/sell/wallet/#sales-history`, account menu and wallet history. Tests:
  `SellerSalesHistoryTests`, `wallet/tests_seller_reports.py`.
- **Honest wording:** home hero pill now «پرداخت آزمایشی با درگاه نمایشی (بدون
  پول واقعی)»; checkout button «پرداخت آزمایشی» with mock/no-real-money note;
  `/rules/` explains mock payment/refund/payout, removes stale “not active”
  claims, replaces OTP wording with hashed-password sign-in and documents
  display-name-only seller reports. Tests:
  `test_honest_mock_wording_on_rules_home_and_checkout`,
  `test_rules_page_states_telegram_privacy`.

### Real-browser verification and fix loops

- Added
  `core/browser_checks.py::TestRealBrowserDemo::test_ux_fixes_header_panels_slideshow_order_progress_and_sales`:
  logs in buyer/seller/admin at 1280×800 and 390×844, opens each account menu
  and checks it stays inside the viewport with no document overflow, checks
  `/sell/` and `/manage/`, exercises slideshow next/thumbnail/keyboard, buyer
  order progress + live countdown ticking, seller order-card progress, and
  `/sell/sales/`, and captures screenshots in `docs/design/screens/`. It also
  asserts no console errors and no horizontal overflow.
- Fix loop 1: the new slideshow test could not click the next arrow. Root cause
  was real CSS: global `button:active { transform: translate(2px, 2px) }`
  overrode `.slide-nav { transform: translateY(-50%) }` on mousedown, so the
  button jumped ~19px and mouseup landed on the image. Fixed with
  `.slide-nav:active { transform: translateY(-50%) translate(2px, 2px); }`;
  the real click then advances the slide.
- Fix loop 2: existing browser accessibility/layout tests flagged the closed
  account dropdown links as covered/unnamed because Chrome kept layout boxes
  for `<details>` hidden content. Added
  `.account-menu:not([open]) > .account-menu-panel { display: none; }` and
  updated the accessibility scanner to skip non-rendered controls (hidden
  dropdown links are not in the accessibility tree); the UX test opens the menu
  and verifies visible links/box. All 7 browser tests pass.
- Fix loop 3: full pytest flaked once in
  `accounts/tests_profile.py::...test_seller_sees_persisted_store_payout_masked_and_no_dorm`
  because a random CSRF hidden value contained `D1` (the private dorm-building
  marker). The test now removes only random CSRF hidden values before privacy
  assertions; all displayed HTML is still checked.
- Excluded/unmodified content: `reports/tests.py` pinned escrow labels were
  kept unchanged; admin audit log, refund/payout queue business wording, mock
  gateway/dev-inbox internals and live-mode-only pages were not redesigned.
  Global header/button CSS applies to all pages; no URL was removed.

### Observed results (2026-12-24, final tree)

- `pytest -q -s` → **544 passed, 1 warning, 494 subtests passed in 194.48s**
  (the one warning is Pillow `DecompressionBombWarning` in
  `catalog/tests.py::ImageTests::test_reject_bad_images`).
- `manage.py test --noinput` → **Ran 544 tests in 184.037s, OK**; T-02 100/100,
  AC-03 20/20, cold start total 31.56s.
- `ruff check .` → **All checks passed!**
- `manage.py check` → **System check identified no issues (0 silenced).**
- `manage.py makemigrations --check --dry-run` → **No changes detected**.
- `pytest -q -s core/browser_checks.py` → **7 passed in 114.49s**.
- `scripts/sandbox_smoke.py` → **`SANDBOX SMOKE: PASS`**.
- Open: manual G4 rehearsal, live gateway/SMS adapter and ratings/public store
  page remain outside this work as previously documented; no new open bug in
  the implemented UX fixes.

## Seller store settings, permanent soft delete and strict stock/price — 2026-12-25 (branch `feat/seller-store-settings`)

### What was implemented (user-approved)

- **Store settings / visibility:** edit form on `/sell/store/`; first-visit
  room-consent pop-up followed by a real «ایجاد فروشگاه» form for an approved
  seller with no store; seller can deactivate/reactivate the store with an
  inline confirmation. Inactive stores and their products are hidden from
  home/categories/search, product detail returns 404 for buyers/anonymous, and
  cart/checkout/server reject new purchases (`line_unavailable`). Paid orders
  placed before deactivation continue accept → ready → received.
- **Store name rules:** `store.name` has no unique constraint (duplicate names
  across sellers are allowed); one seller can still own only one store and a
  second `create_store` raises `ServiceError`.
- **Permanent soft delete:** `Store.deleted_at` + `status='deleted'`
  (`core/migrations/0009_store_deleted_at.py`, mirrored in
  `core/sql/schema.sql`). Server requires an explicit POST `confirm=1` plus a
  `typed_name` matching the exact current store name. Blockers computed by
  `store_delete_blockers`: any order in `pending_payment`, `paid`, `accepted`,
  `ready_for_handover`; any pending/failed refund; any requested payout; a
  positive wallet balance; any active `StockReservation`. The UI lists the
  blockers with a short Persian explanation before the typed-name step. On
  success `delete_store` marks the store deleted, deactivates its products in
  the same transaction and writes an audit row. Seller history (orders, wallet,
  sales, products list) stays readable but read-only; the same account cannot
  create a new store; deleted products 404 for non-owner/non-admin.
- **Stock/price validation:** «موجودی فیزیکی» only non-negative whole numbers
  (`parse_whole_number` accepts Persian digits, rejects empty/decimals/
  negatives/mixed text such as `5 بسته`); unit goes in «واحد». «قیمت (ریال)»
  only positive whole numbers. Both `ProductForm` server-side and
  `static/js/site.js` client-side (`data-whole-number`).
- **Reserved-stock note/error:** product edit shows a note with the reserved
  number only when `stock_reserved > 0`; setting `stock_on_hand` below the
  reserved amount is rejected on the server with a Persian error that names the
  reserved number.
- **Real-browser checks** added to `core/browser_checks.py`: store settings +
  product form at desktop/phone (including reserved note/error, delete
  blockers/panel, deleted read-only store, room-consent modal) and a full
  two-account buyer → seller → admin journey using only visible UI controls
  (happy path, seller reject + refund via jobs, S4 unpaid, SLA timeout after
  timer set in Demo Controls and test-only deadline backdating, deactivation
  midway). 31 journey screenshots in `docs/design/screens/journey/`.

### Issues found while working and how they were handled

- Journey attempt 1: the first visit to `/sell/store/` after the room-consent
  pop-up rendered only the submit button because `create_form` was not passed
  in `GET` when `store is None`. Fixed in `catalog/views.py` to supply
  `StoreForm()` (UI-only fix, no protected logic touched).
- Journey attempt 2: the S4 assertion expected `payment_status='none'`, but
  the gateway transaction sets `initiated` on the order's payment once the
  payment session starts. Corrected the test expectation to `initiated`
  (the protected payment logic was not changed).
- Journey attempt 3: `StockReservation` is keyed by `order_item_id` (not a
  reverse `order_item` relation); the test now checks active reservations via
  `OrderItem.objects.filter(order_id=...)`.
- Browser test count grew from 7 to 10 (all pass); all five checks were rerun
  sequentially and results are below.
- Doc encoding: an intermediate PowerShell `Set-Content -Encoding UTF8` pass
  added a UTF-8 BOM to `PROGRESS.md` and `AUDIT.md`. `pytest` failed in
  `core/tests_encoding.py::EncodingHygieneTests::
  test_all_project_text_files_have_no_bom_or_mojibake` (the test was not
  weakened). The BOM was removed from both files, the encoding test passed
  again (`2 passed in 2.11s`), and all five checks were rerun on the final tree.

### Not changed (protected scope)

No changes to payment, ledger, refund, wallet, reservation, order-state or
authentication logic; no URL removed or renamed; no new packages; all
user-provided text escaped in templates; only fake data used. The only
non-UI step in the journey is test-only ORM backdating of one order's
`sla_deadline_at` after the seller SLA timer was changed through Demo
Controls, then restored through the UI.

### Observed results (final tree, five checks run sequentially)

- `pytest -q -s` → **566 passed, 1 warning, 494 subtests passed in 214.43s
  (0:03:34)** (the one warning is the expected Pillow
  `DecompressionBombWarning` in `catalog/tests.py::ImageTests::test_reject_bad_images`).
- `manage.py test --noinput` → **Ran 566 tests in 204.695s, OK**; AC-03
  **20/20**; T-02 **100/100**; cold start
  `migrate=3.99s seed=5.51s server+scheduler=3.85s demo_flow=23.59s total=37.46s`.
- `ruff check .` → **All checks passed!**
- `manage.py check` → **System check identified no issues (0 silenced).**
- `manage.py makemigrations --check --dry-run` → **No changes detected**.
- `pytest -q -s core/browser_checks.py` → **10 passed in 257.89s (0:04:17)**;
  screenshots in `docs/design/screens/` (new store/product/reserved/delete
  desktop+phone images) and `docs/design/screens/journey/` (31 images).
- `scripts/sandbox_smoke.py` reviewed unchanged (its store-create post uses
  stock `5` and existing URLs, still valid); it was not rerun for this entry.
- Not available: `git remote`/`gh` (no remote exists). Manual G4 rehearsal,
  live gateway/SMS adapter and any live-mode pages remain outside this work.
- Open/flaky found and fixed in the new journey test: the three items in
  "Issues found while working" above (one real UI dead end in
  `catalog/views.py`, two wrong test expectations/relations); no protected
  logic was changed.
