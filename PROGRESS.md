# PROGRESS

## Seller store settings, permanent soft delete, strict stock/price and browser journey — 2026-12-25 (branch `feat/seller-store-settings`)

### STEP 0 verification

- Branch `feat/seller-store-settings`, HEAD `85ebd3c`.
- Pre-work baseline on 2026-12-25: `pytest -q -s` **566 passed, 494 subtests
  passed in 240.68s**; `manage.py test` **Ran 566 tests in 209.214s, OK**;
  `ruff check .` **All checks passed!**; `manage.py check` **System check
  identified no issues (0 silenced).**; `manage.py makemigrations --check
  --dry-run` **No changes detected**. AC-03 20/20, T-02 100/100.

### Approved decisions implemented

- Store edit/deactivate/reactivate on `/sell/store/`; inactive store hidden from
  home/categories/search/404 detail; cart/checkout/server block new purchases
  while paid orders continue to completion.
- Store name not globally unique (no unique constraint); one store per seller
  account (second `create_store` → `ServiceError`).
- Permanent soft delete: `Store.deleted_at` (`core/migrations/
  0009_store_deleted_at.py`, `core/sql/schema.sql`), `status='deleted'`,
  read-only seller history, no reactivation and no new store for the same
  account; products deactivated in the same transaction and hidden everywhere.
  Blockers: pending_payment/paid/accepted/ready orders, pending/failed
  refunds, requested payouts, positive wallet balance, active stock
  reservations. Server requires `confirm=1` and exact typed store name; short
  Persian explanation before the typed-name step.
- «موجودی فیزیکی» non-negative whole number only (Persian digits accepted;
  rejects empty/decimals/negatives/`5 بسته`); unit in «واحد»; «قیمت (ریال)»
  positive whole number; client + server validation. Reserved-stock note on
  edit only when `stock_reserved > 0`; below-reserved server error names the
  reserved number.
- No changes to payment, ledger, refund, wallet, reservation, order-state or
  authentication logic; no URL changes; no new packages; all text escaped.

### Work log (uncommitted working tree on the branch)

1. `core/tests_store_settings.py` (22 tests) + migration 0009: store
   edit/visibility, soft delete/blockers/permissions/read-only, duplicate-name
   and one-store rules, whole-number parsing, reserved note/error; all green
   in targeted runs.
2. `core/browser_checks.py`: Test A
   `test_store_settings_and_product_form_real_browser` (desktop 1280×800 and
   phone ~390×844; store edit, validation, reserved note/error, delete
   panel/blockers, deleted read-only store) → targeted **1 passed in 33.95s**;
   Test B `test_store_soft_delete_and_room_consent_modal_real_browser` →
   targeted **1 passed in 18.96s**. Screenshots added under
   `docs/design/screens/` (`desktop-`/`phone-` `seller-store*.png`,
   `store-deleted.png`, `store-room-consent-modal.png`, `product-form*.png`,
   `product-reserved-*.png`).
3. Journey test `test_two_account_buyer_seller_admin_journey_real_browser`
   written and fixed over four targeted attempts:
   - Attempt 1 found a real UI dead end: after the room-consent pop-up, the
     first `/sell/store/` GET showed only the submit button because
     `create_form` was not supplied when `store is None`. Fixed in
     `catalog/views.py` (UI-only).
   - Attempt 2: S4 payment status is `initiated` after the gateway session
     starts, not `none`; test expectation corrected (no payment logic change).
   - Attempt 3: active-reservation assertion now filters via
     `OrderItem.objects.filter(order_id=...)` (`StockReservation` is keyed by
     `order_item_id`).
   - Attempt 4: **1 passed in 74.71s**; all 31 journey screenshots generated in
     `docs/design/screens/journey/01-buyer-home.png` …
     `31-seller-wallet-final.png`.
4. Full browser file: `pytest -q -s core/browser_checks.py` →
   **10 passed in 257.89s (0:04:17)**.
5. Docs: `SANDBOX_WALKTHROUGH.md` section 11 (store settings, delete, strict
   stock/price, manual journey, restart commands, checks), `PRD.md` addendum,
   `Checklist.md` section and `AUDIT.md` section (2026-12-25). Journey/UI
   screenshots listed there. `scripts/sandbox_smoke.py` reviewed: its store
   create post uses stock `5` and the existing routes, so it remains valid
   unchanged under the new validation.
6. Doc-encoding fix: an intermediate PowerShell `Set-Content -Encoding UTF8`
   pass added a UTF-8 BOM to `PROGRESS.md` and `AUDIT.md`; the full pytest run
   caught it in `core/tests_encoding.py::EncodingHygieneTests::
   test_all_project_text_files_have_no_bom_or_mojibake`. The BOM was removed
   (both files verified UTF-8 without BOM) and all five checks were rerun
   sequentially on the final tree.

### Final check results (five checks run sequentially on the final tree, never pytest and `manage.py test` in parallel)

- `pytest -q -s` → **566 passed, 1 warning, 494 subtests passed in 214.43s
  (0:03:34)**. The one warning is the expected Pillow
  `DecompressionBombWarning` in `catalog/tests.py::ImageTests::test_reject_bad_images`.
- `manage.py test --noinput` → **Ran 566 tests in 204.695s, OK**; AC-03
  **20/20**; T-02 **100/100**; cold start
  `migrate=3.99s seed=5.51s server+scheduler=3.85s demo_flow=23.59s total=37.46s`.
- `ruff check .` → **All checks passed!**
- `manage.py check` → **System check identified no issues (0 silenced).**
- `manage.py makemigrations --check --dry-run` → **No changes detected**.
- `pytest -q -s core/browser_checks.py` → **10 passed in 257.89s (0:04:17)**
  (includes the store settings/product form test, the soft-delete/room-consent
  modal test and the full buyer → seller → admin journey).
- Not run / not available: `git remote`/`gh` (no remote exists); manual G4
  rehearsal and live-mode pages remain outside scope; `scripts/sandbox_smoke.py`
  was reviewed, not rerun against a throw-away database for this entry.
- Open items: none in the implemented scope; manual G4 rehearsal, live
  gateway/SMS adapter and ratings/public store page remain as previously
  documented outside this work.

## UI redesign and in-app notifications — 2026-12-23 (branch `feat/ui-redesign-notifications`)

### Approved plan (user-approved 2026-12-23)

Work on the existing `feat/ui-redesign-notifications` branch in small commits,
only when all five checks are green, updating this file after each step. No new
external packages/CDNs; keep self-hosted Vazirmatn; do not change payment,
ledger, refund, wallet, reservation, order-state or authentication logic; do not
weaken/skip/delete tests. Run the five checks one at a time, never pytest and
`manage.py test` in parallel.

1. **Schema/Step 0 repair:** add an unmanaged-table migration for the Store/Product
   fields, apply it, fix the baseline failures, rerun all five checks and report
   real counts, T-02 100/100 and AC-03 20/20.
2. **Features 4–5 foundations:** Product `unit` (max 15) and `badge` (max 20) in
   form/service/UI with escaped text and automatic low-stock badge; consent-gated
   optional public store label (max 30, normalized digits, default OFF), first-visit
   keyboard-accessible seller modal with the two required Persian buttons, editing
   on the store page and My account, audit every change, default anonymous on close.
3. **Features 1–3 and 6:** home one-row pagination with no-reload “نمایش بیشتر”
   plus normal `?page=` fallback and disappearance at end; real completed-order
   count per store (hidden at 0, no ratings/stars); best sellers by completed
   orders in last 7 days (hidden when empty); cached live completed-orders feed
   with Persian relative time, consent-gated room label/anonymous fallback, no
   buyer information, brief cache.
4. **Feature 7 notifications:** Notification model/migration, all Persian messages
   in one module, one idempotent service called from existing event paths, bell
   unread count, own-only list page (404 otherwise), mark-read/all-read, reminders
   and SLA warning via existing scheduler, and DB-level `UNIQUE(user_id, event_key)`
   so duplicates are blocked by PostgreSQL, not only Python. `wallet/services.py`'s
   existing notification insert must keep working; if routed through the service,
   change only notification code and show the diff. Include all event types listed
   in the task and never put sensitive data in notifications.
5. **Feature 8 restyle:** one static CSS stylesheet with variables; restyle every
   listed page including phone+password login, signup, change password, reset, OTP
   verification, My account and notifications, preserving URLs, field names, CSRF
   tokens and behaviour; existing test expectation changes only when legitimate and
   documented.
6. **Demo and browser evidence:** update `seed_demo` with fake units, badges, one
   consenting seller, one non-consenting seller and sample notifications; keep
   `core/browser_checks.py` passing; run real desktop and ~390px Playwright checks
   for home, show more, room pop-up, bell, login and My account; save screenshots
   to `docs/design/screens/`.
7. **Docs/report:** update `PRD.md` (dated divergences), `Checklist.md`, `AUDIT.md`,
   `PROGRESS.md`, `SANDBOX_WALKTHROUGH.md`, `scripts/sandbox_smoke.py`; report real
   five-check outputs, proving tests, full notification text list, screenshots,
   mockup claims that are not true, fix loops, blockers and restart commands.

### User decisions/additions recorded

- **Store surfaces decision (2026-12-23): Option A — no new public store page or
  URL.** Show the store name, completed-order count and consent-gated public room
  label on existing surfaces: product cards, product detail next to the store name,
  and category/search store listings where names already appear. `/sell/store/`
  and `/account/` remain seller management/consent pages, not public store pages.
  Recorded in `PRD.md` with today's date.
- **Duplicate notifications:** must be blocked by a DB unique constraint per
  `(user_id, event_key)`, not only a Python check.
- **Consent OFF:** turning room consent OFF must hide the label immediately,
  including from the cached live feed; add a test for this.
- **Wallet compatibility:** new notification columns must not break the existing
  `wallet/services.py` insert; if changed, only notification code changes and the
  diff is shown.
- **Cold-start test rule:** if it fails again, diagnose before fixing; do not raise
  the timeout, skip/change the test or change reset behaviour without approval.
- **Commits/PROGRESS:** small commits only when all five checks are green; update
  this file each time so another session can resume.

### Step 0/seed fix — completed and committed (2026-12-23)

- Added `core/migrations/0006_store_product_ui_fields.py` (separate DB/state
  operations, `ADD COLUMN IF NOT EXISTS` + reverse drops) for `store.public_room_label`,
  `store.show_public_room`, `store.room_consent_prompted`, `product.unit`,
  `product.badge`; added the same columns to `core/sql/schema.sql`. Applied
  `core.0006_store_product_ui_fields` locally: **OK**.
- Cold-start failure diagnosed: the test's fixed 20s reset POST timed out because
  `seed_demo` ran the full-strength PBKDF2 hasher once per seeded user (~2.98s
  each, ~24s total). The reset connection held table locks while the scheduler
  waited; it was not a lock wait/deadlock.
- Approved fix (only `seed_demo`, no timeout/reset/hasher/test change): compute
  `make_password(DEMO_PASSWORD)` once per seed run and reuse the hash for all
  seeded users (including existing users with empty password). Fresh scratch DB
  `seed_demo`: **5.91s** (was 24.86s); demo logins for buyer/seller/admin through
  the real login view verified. Cold-start test passed (`migrate=4.33s seed=6.08s
  server+scheduler=3.91s demo_flow=23.09s total=37.93s`).
- Final five checks on this step (sequential, 2026-12-23):
  - `pytest -q -s` → **475 passed, 1 warning, 494 subtests passed in 177.10s**;
    `T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`;
    `AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.`
  - `manage.py test` → **Ran 475 tests in 207.388s, OK**; cold start HTTP-only
    `migrate=7.00s seed=6.21s server+scheduler=8.18s demo_flow=26.11s total=48.16s`;
    `AC-03 result: 20/20`; `T-02 result: 100/100`.
  - `ruff check .` → **All checks passed!**
  - `manage.py check` → **System check identified no issues (0 silenced).**
  - `makemigrations --check --dry-run` → **No changes detected**
### Implementation completed — 2026-12-23 (final tree)

All features 1–8, schema/migrations, seed, tests, browser checks, sandbox smoke
and docs were implemented. Final five checks were run sequentially on the final
tree:

- `.venv\Scripts\python.exe -m pytest -q -s` → **509 passed, 1 warning, 494
  subtests passed in 179.68s (0:02:59)**. The one warning is the expected
  Pillow `DecompressionBombWarning` in `catalog/tests.py::ImageTests::test_reject_bad_images`.
  `manage.py test` output included `AC-03 result: 20/20` and `T-02 result:
  100/100 runs had exactly one winner (PostgreSQL).`
- `.venv\Scripts\python.exe manage.py test` → **Ran 509 tests in 164.942s,
  OK**; cold start `migrate=3.58s seed=5.46s server+scheduler=3.21s
  demo_flow=23.10s total=35.76s`; `AC-03 result: 20/20`; `T-02 result:
  100/100`.
- `.venv\Scripts\python.exe -m ruff check .` → **All checks passed!**
- `.venv\Scripts\python.exe manage.py check` → **System check identified no
  issues (0 silenced).**
- `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` →
  **No changes detected**
- Real browser checks: `.venv\Scripts\python.exe -m pytest -q -s
  core/browser_checks.py` → **6 passed in 108.23s** (Chrome via Playwright;
  includes the new redesign test at 1280×800 and 390×844 for home/show more,
  login, notifications bell/page, My account, and the consent pop-up with
  Escape→anonymous). Screenshots saved under `docs/design/screens/`:
  `desktop-home.png`, `desktop-home-more.png`, `desktop-login.png`,
  `desktop-notifications.png`, `desktop-account.png`,
  `desktop-account-seller.png`, `desktop-room-popup.png` and the matching
  `phone-*.png` files (13 screenshots total).
- Sandbox smoke: `.venv\Scripts\python.exe scripts/sandbox_smoke.py` →
  **SANDBOX SMOKE: PASS** (scratch DB dropped; exercises show-more, unit/badge,
  consent pop-up + label, notifications after payment/completion, live feed and
  privacy).
- Focused proving tests added (34 new tests total): `catalog/tests_ui_features.py`
  (`HomeShowMoreTests`, `StoreStatsAndBestSellersTests`,
  `ProductUnitBadgeTests`, `PublicRoomConsentTests`, `LiveOrdersFeedTests`) and
  `core/tests_notifications.py` (events, idempotency/unique DB index,
  ownership 404s, mark-read, reminders/SLA, safe wording/XSS). Combined focused
  run: **34 passed in 6.42s**; final full suite 509 passed includes all of them.
- Existing test updates (no test deleted/weakened; details in `AUDIT.md`):
  header search input ignored by no-card-input checks; cold-start test uses
  `/?page=2` for the older seeded product; concurrency cleanup lists include
  `notification`; browser login selector scoped to the login form.
- Assets: all brand PNGs + `static/img/favicon.png` exist with transparent
  corners, no opaque white halo/checkerboard pixels. `docs/design/mockup.png`
  is missing; only `mockup.jpeg` exists. Mockup ratings/stars and the
  "۷٬۰۰۰ دانشجو" claim are not implemented; the mock gateway means the
  "پرداخت امن آنلاین از طریق سایت" pill describes demo-only mock payment.
- Blockers: no git remote/gh (no push/PR); manual G4 rehearsal, real SMS/OTP
  delivery, live payment adapter, public store page/new store URL and ratings
  remain not built by decision/documented. Restart commands are in
  `SANDBOX_WALKTHROUGH.md` section 9.4.

## Accounts / profile / password change — 2026-12-22 (branch `feat/accounts-profile-password`)

**OD-01 reversed on 2026-12-22 by user request:** phone + OTP sign-in was replaced
by phone + self-created password. This is a deliberate divergence from PRD v0.4
OD-01 and is documented in `PRD.md` (auth, decisions, demo accounts/script),
`Checklist.md`, `AUDIT.md`, this log, `SANDBOX_WALKTHROUGH.md`, `DEMO_RUNBOOK.md`
and `REHEARSAL_SHEET.md`.

### Three changes

1. **Phone/form error display:** root cause was old `RequestOtpView.post`
   discarding `form.errors` and always rendering `sent=True`. `accounts/validators.py`
   now gives Persian messages for empty/wrong length/non-Iranian/non-digit input,
   accepts Persian/Arabic digits and `+98`/`0098`/`98` prefixes; the OTP and
   password templates render errors next to the field (`role="alert"`). Audit of
   other forms: seller application, store, product and admin category already
   render errors via `form.as_p`; checkout/payout use `messages.error` in the
   shared base template; `core/tests_form_error_display.py` pins all six.
2. **Phone + password accounts:** `app_user.password` column
   (`core/migrations/0004_app_user_password.py`, unmanaged-model
   `SeparateDatabaseAndState` + `ADD COLUMN IF NOT EXISTS`), salted Django
   hashes only, `PhoneBackend` login with per-IP 30/60 min + per-phone 10/15 min
   limits and 5-wrong-password/15-min lockout, identical error for unknown phone
   vs wrong password and identical duplicate-signup response. Persian password
   validators (min 8, not all digits, not common, not equal to phone). Signup
   creates a buyer; login/change-password (revokes other sessions, audits
   `password_changed`); optional mock-only OTP phone verification (signed-in user,
   own phone only, never logs in, 404 in live mode); admin-issued one-time
   password reset from `/manage/users/` with a mandatory reason, SHA-256-hashed
   token in the new `password_reset_token` table (`0005_password_reset_token.py`),
   30-min expiry, single use, all sessions revoked, works in all modes, no SMS,
   audit contains no token/password. Mock-mode `seed_demo` sets the obviously fake
   `DemoPass-2026!` hash for seeded users; idempotent and refuses live mode.
   `core/demo_reset.py` updated for the new table.
3. **"My account" (`/account/`):** owner-only phone, editable audited display
   name, roles, Jalali join date, change-password link, own orders + link to
   `/orders/`; sellers also see application status/rejection reason, store
   details, product count, wallet link and payout status with masked national
   ID/IBAN (PRV-03); buyers see only orders + display name; dorm/building never
   rendered (PRV-01); password hashes never rendered; `/account/<other_id>/` is
   404; nav link "حساب من".

### Replaced OTP tests (never deleted)

`accounts/tests_flows.py` end-to-end OTP login → signup-then-login; 11th OTP
request IP test → 31st login-attempt test; identical registration response →
identical login response; OTP lockout/resend/expired → password lockout +
optional-OTP verification tests; new password-validator, duplicate-signup,
change-password, phone-error and role-matrix tests kept/added. `tests_auth.py`,
`test_login_e2e.py`, `tests_role_mismatch.py`, `core/tests_logging.py`
(`PasswordAndOtpLoggingTests`), `core/tests_demo_hardening.py` (double-click
password login), `core/tests_seed.py` (demo password/hash + `/accounts/login/`),
`wallet/support.py`, `wallet/tests_views.py`, `wallet/tests_live_sim.py`,
`core/tests_phase9_named.py`, `reports/tests.py`, `core/tests_demo_walkthrough.py`,
`core/browser_checks.py`, `scripts/sandbox_smoke.py` were converted to phone +
password. Full reasons are in `AUDIT.md`.

### Final five checks (sequential, 2026-12-22, final tree)

- `pytest -q -s` → **475 passed, 1 warning, 494 subtests passed in 172.05s**
  (expected Pillow `DecompressionBombWarning`).
- `manage.py test` → **Ran 475 tests in 222.091s, OK**; `T-02 result: 100/100`;
  `AC-03 result: 20/20`; `COLD START (HTTP-only): migrate=4.27s seed=28.04s
  server+scheduler=2.70s demo_flow=33.57s total=68.96s`.
- `ruff check .` → **All checks passed!**
- `manage.py check` → **System check identified no issues (0 silenced).**
- `makemigrations --check --dry-run` → **No changes detected**
- Extra: `scripts/sandbox_smoke.py` → **SANDBOX SMOKE: PASS** (scratch DB dropped;
  new buyer signup/login, new seller, admin; refund fail→success; ledger
  balanced; final wallet available 70,000 / paid out 500,000 rials).
- Browser Playwright checks updated for password login were rerun on 2026-12-22:
  `pytest -q -s core/browser_checks.py` → **5 passed in 53.77s** (Google Chrome).

### Still open

Manual G4 rehearsal remains unticked; no real SMS provider/self-service
forgot-password; SEC-09 live two-admin bootstrap and live gateway adapter remain
unchanged; no remote/gh so no push/PR. Test-only fast PBKDF2 hasher activates
only under pytest/`manage.py test`; production/demo runs keep the full hasher.

## Phase 10 - demo hardening - work log

### Step 6 - final verification, docs and honest report

Docs updated on 2026-12-19: `DEMO_RUNBOOK.md` (current Phase 10 automation/
safety status, `REHEARSAL_SHEET.md`, latest browser rerun, quick-checklist
items for rehearsal/live safety), `PRESENTATION_NOTES.md` only where stale
(19 Dec status, Phase 10 automated hardening/live safety done vs manual G4
open, Chrome viewport corrected to 375×812 and 1280×800, P1/live/listened
gaps accurate), `Checklist.md` (439-test status and sheet reference; no human
or G4 item ticked), `AUDIT.md`, and this log. Real vs simulated statements
remain accurate: external card/SMS/live gateway and bank transfer are
simulated/manual; app logic, ledger, escrow, reports, audit and DB guards are
real.

Named rerun (actual log `%TEMP%\p10_step6_named_tests.txt`, exit 0):
**47 passed, 79 deselected, 129 subtests passed in 27.80s**. Included exact
tests: AC-10 `wallet/tests_seller_reports.py::SellerReportTests::test_ac10_seller_report_totals_equal_ledger_and_tampering_ignored`
and `reports/tests.py::AdminFinancialDashboardTests::test_ac10_dashboard_figures_reconcile_with_ledger_in_multi_seller_scenario`;
T-23 `catalog/tests.py::IsolationTests::test_t23_seller_cannot_access_other_seller_resources`,
`orders/tests_fulfilment.py::EndpointIsolationTests::test_t23_seller_a_cannot_read_or_change_seller_bs_order`
and `test_t23_buyers_and_anonymous_users_cannot_use_seller_endpoints`,
`wallet/tests_views.py::WalletIsolationAndVisibilityTests::test_t23_seller_pages_show_only_that_sellers_data`,
`test_t23_other_roles_get_404_on_seller_and_admin_wallet_pages`,
`test_t23_seller_b_cannot_change_seller_a_details_or_request_for_a`,
`core/tests_phase9_named.py::T23Phase9NamedTests::test_t23_phase9_reports_admin_tools_and_cross_seller_ids_are_isolated`,
`core/tests_demo_controls.py::AccessControlTests::test_t23_demo_tools_404_for_non_admins_and_enabling_inputs_change_nothing`;
T-36 `payments/tests_phase4_named.py::Phase4NamedPaymentTests::test_t36_live_mode_mock_gateway_and_dev_inbox_are_404`
and `core/tests_demo_controls.py::AccessControlTests::test_t36_live_mode_all_mock_and_demo_routes_404_even_with_enabling_inputs`;
T-37 `accounts/tests_auth.py` OTP tests and `accounts/tests_flows.py` expired,
five-wrong, resend cooldown, identical-response and rate-limit tests; AC-12
all 5 tests in `payments/tests_ac12.py`; reset all 5 tests in
`core/tests_demo_reset.py`; PRD 12.7 walkthrough
`core/tests_demo_walkthrough.py::Prd127DemoWalkthroughTests::test_prd_12_7_full_demo_walkthrough_real_services_and_reset`
plus the ten-run repeated walkthrough `core/tests_demo_hardening.py::RepeatedDemoWalkthroughTests::test_prd_12_7_walkthrough_ten_consecutive_fresh_reset_runs`,
stale-session and concurrent-reset tests; live-safety tests in
`core/tests_live_safety.py` and `wallet/tests_live_sim.py`.

Flaky report: three full `pytest -q -s` runs sequentially (logs
`%TEMP%\p10_step6_flaky\run1..3.log`) all exit 0:
**439 passed, 1 warning, 494 subtests passed** in **128.39s**, **126.27s**,
**126.75s**; no flakes, no failures, only the expected Pillow
`DecompressionBombWarning`. Browser rerun
`pytest -q -s core/browser_checks.py` (log `%TEMP%\p10_browser_step6.txt`)
exit 0: **5 passed in 59.15s** (Google Chrome 159.0.8154.108; separate from
the normal five checks).

Final five checks on the final tree, sequential, exit 0 each, logs
`%TEMP%\p10_step6_checks`:
- `pytest -q -s` **439 passed, 1 warning, 494 subtests passed in 124.12s**
  (warning: expected Pillow DecompressionBombWarning)
- `manage.py test` **Found 439 / Ran 439 tests in 122.272s, OK**;
  `T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`;
  `AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.`;
  `COLD START (HTTP-only): migrate=3.37s seed=2.55s server+scheduler=3.25s
  demo_flow=9.05s total=18.58s`
- `ruff check .` **All checks passed!**
- `manage.py check` exit 0, only the intentional `core.W001` missing
  `PAYOUT_ENCRYPTION_KEY` warning in this shell
- `makemigrations --check --dry-run` **No changes detected**

Manual/human items remain unticked; SEC-09 live two-admin bootstrap remains
missing and is awaiting the user's decision before any build. No push, PR or
`gh` was performed.

### Step 5 - human rehearsal sheet

Created `REHEARSAL_SHEET.md` (Persian worksheet) from PRD sections 12.4–12.7,
the Checklist demo rehearsal section and `DEMO_RUNBOOK.md` sections 8/8.13.
It contains session identity and two complete run columns, a P1–P16
pre-flight table, seed accounts/data, all PRD 12.7 steps with exact URLs,
seed logins, expected results, pass/fail boxes, what-I-saw fields and
tester/device/date fields, P1-not-built markers for dispute/CSV/data-health,
the remaining human/device/team Checklist items (responsive Safari/Firefox/
phone, keyboard/contrast/screen-reader, second device, team real-vs-simulated
explanation, backup confirmation, SEC-09 gap), a strict G4 two-run signature
condition, and an "if it breaks on stage" recovery page with stage-safe
actions and commands. Every box is unticked; `Checklist.md` was not changed
because no real user rehearsal results exist. Encoding check:
`OK: 238 tracked text files have no BOM or mojibake`.

### Step 4 - live-mode safety verification

Verified only; no live gateway adapter, P1 item or live admin bootstrap was built.

Real defect found and fixed in commit `61ab1de`: `core/settings_reader.py`
documented that `MOCK_REFUND_MODE` is refused in live mode, but
`core/startup.py::DEMO_ONLY_ENV_VARS` omitted it and `get_mock_refund_mode()`
still read the environment variable and `demo.setting` row outside mock mode.
`MOCK_REFUND_MODE` is now a refused live-mode override, and
`get_mock_refund_mode()` returns its default immediately outside mock mode.

New/updated automated proof:

- `core/tests_live_safety.py` (4 tests, 40 subtests): live startup refuses
  `DEV_INBOX_ENABLED`, `MOCK_PAYMENT_GATEWAY_ENABLED`, all three
  `DEMO_*` timer variables and `MOCK_REFUND_MODE`, while a safe live
  configuration passes; every mock gateway, Dev Inbox, Demo Controls and reset
  route (GET/POST) returns 404 in live mode for admin and anonymous clients
  even with enabling query strings, headers and cookies, leaving audit,
  `demo.setting`, mock-transaction and inbox rows unchanged; live readers and
  control state never execute a `demo.setting` query even with sentinel rows
  and demo env overrides present; live admin/buyer pages do not query
  `demo.setting` at all.
- `core/tests_startup.py::LiveModeStartupGuardTests::test_live_mode_refuses_demo_timer_and_refund_mode_overrides`
  explicitly includes `MOCK_REFUND_MODE`.
- `wallet/tests_live_sim.py::LiveModeSimulatedPayoutTests::test_live_mode_never_generates_or_stores_a_simulated_reference`:
  live payout HTML has no simulated mark-paid label or `DEMO-` reference;
  service and HTTP attempts with blank or `DEMO-<id>` references are rejected,
  leaving status, reference, wallet hold, ledger transactions and audit count
  unchanged.
- Existing live-mode coverage remains green: `core/tests_demo_controls.py`,
  `core/tests_demo_reset.py`, `payments/tests_phase4_named.py`,
  `payments/tests_mock_gateway.py`, `wallet/tests_live_sim.py`.

SEC-09 status reported honestly: `seed_demo` creates two mock-mode demo admins
(`09000000000`, `09000000009`), but there is no live-mode two-admin bootstrap
and no separation-of-duties enforcement. No bootstrap was built; the user must
decide whether one is wanted.

Five checks after step 4 (sequential, exit 0 each, 2026-12-19, logs under
`%TEMP%\p10_step4_checks`): `pytest -q -s` **439 passed, 1 warning, 494
subtests passed in 129.24s**; `manage.py test` **Found 439 / Ran 439, OK** in
122.204s (`T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`,
`AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.`, cold start
`COLD START (HTTP-only): migrate=3.17s seed=2.45s server+scheduler=3.16s
demo_flow=9.08s total=18.22s`); `ruff check .` **All checks passed!**;
`manage.py check` exit 0 with only the intentional `core.W001` missing-key
warning; `makemigrations --check --dry-run` **No changes detected**. Fix loop:
the first step-4 run had ruff exit 1 with two SIM117 nested-`with` errors in
`core/tests_live_safety.py`; both were combined and all five checks then passed.

### Step 3 - demo hardening automation and failure cases

Commit `52e1a22` adds `core/tests_demo_hardening.py` (15 tests, 13 subtests)
and fixes the real defects those tests found. No new feature or P1 item was
built; all money still moves only through the existing services and test
identities/IBANs/keys are obviously fake.

Coverage added:

- `RepeatedDemoWalkthroughTests::test_prd_12_7_walkthrough_ten_consecutive_fresh_reset_runs`:
  reuses the real Phase 9 PRD 12.7 walk-through ten consecutive times, each
  ending in the real one-click reset, with the run number in every subtest name
  (`walkthrough_run=1..10`), then asserts the fresh seed state. No failures in
  any of the ten runs.
- `RefundModeDemoRunsTests::test_refund_demo_runs_for_every_mock_refund_mode`:
  each `MOCK_REFUND_MODE` (`success`, `delayed`, `fail`) through a paid order,
  seller rejection, `poll_refunds`, the admin failed-refund queue/retry and a
  real reset at the end; delayed mode moves only the mock gateway due time.
- `SchedulerNotRunningTests::test_s5_page_stays_honest_and_runbook_has_recovery_steps`:
  S5 with no scheduler stays `initiated`/`pending_payment` with no paid ledger
  row; `DEMO_RUNBOOK.md` names the scheduler, `/demo/controls/` and Run jobs now,
  and the real Run jobs now button recovers it after the threshold.
- `MissingPayoutKeyFailureTests::test_missing_key_shows_clear_message_and_never_crashes`:
  empty `PAYOUT_ENCRYPTION_KEY` shows the clear key/encryption message on the
  seller wallet, admin payouts and submit response (200, no crash, no stored
  details, no plaintext IBAN/national ID).
- `StaleSessionAfterResetTests::test_old_admin_session_after_another_admin_resets`:
  after a second admin resets, the first tab's stale pre-reset session gets a
  clean 404/redirect, changes nothing, and a fresh Dev Inbox login works.
  `test_audit_write_for_deleted_actor_records_event_with_null_actor` covers
  the deleted-actor audit path.
- `ConcurrentAdminResetTests::test_two_admins_reset_at_the_same_time_one_consistent_seed`:
  two threads behind a PostgreSQL barrier reset together; one final fresh seed,
  one `demo.reset` row whose actor exists, balanced ledger/wallets, all
  append-only triggers enabled.
- `BrowserBackAfterPaymentTests::test_back_to_pay_page_after_payment_cannot_pay_twice`
  plus real-Chrome `core/browser_checks.py::TestRealBrowserDemo::test_browser_back_after_payment_cannot_pay_twice`:
  HTTP re-GET shows the already-paid page with no scenario form, a stale POST
  gets 400 and never credits twice; Chrome's real Back button either refetches
  the already-paid page or restores a cache state whose enabled stale button, if
  clicked, gets 400, with no extra payment/ledger row and no console errors.
- `DoubleClickEveryPostButtonTests` (6 tests) cover every POST form/button with
  the exact same submission twice: OTP request/verify, logout-all, admin session
  revoke, logout, cart add/replace/remove, checkout start (same idempotency key),
  payment retry, buyer cancel, buyer Received, seller application and admin
  approval, seller store create, product create/edit, image upload, admin
  category create/edit, payout details/approve/request/mark paid/mark failed/
  reject, seller order accept/ready/reject/cancel, admin order cancel, refund
  retry, admin payment reconcile and mock pay scenario S1. Money/order actions
  remain idempotent or return a clean 4xx/redirect with one row/ledger/audit.
- `ColdStartHttpOnlyTests::test_cold_start_fresh_database_http_only_full_demo`:
  creates a fresh scratch PostgreSQL database, runs real `manage.py migrate
  --noinput` and `seed_demo`, starts real `runserver` and `run_scheduler`
  subprocesses, waits for HTTP and the scheduler start line, and drives the
  entire demo over plain stdlib HTTP only (no Django test client or ORM
  shortcuts), then stops/drops everything.

Defects found and fixed in `52e1a22`:

1. `orders/checkout.py::retry_payment` refused a double-clicked Retry after S2
   with "not retryable" instead of returning the same already-started retry
   session. The replay branch now runs for an initiated retry payment after the
   TTL check, returning the same payment/pay URL; existing refusal tests for an
   initial live session, another buyer, expired orders and non-failed states
   still pass.
2. `core/audit.py::write_audit` raised a foreign-key error (500) when a stale
   concurrent session wrote a role-mismatch event after its actor user row was
   removed by reset. It now records the event with a NULL actor when the actor
   no longer exists; regression test added.
3. `cart/services.py::add_to_cart` treated `replace=True` as additive when the
   existing cart was already from the same store, so a double-clicked Replace
   could duplicate the line. Replace now always leaves exactly this request's
   product/quantity.
4. `catalog/views.py` admin category create/edit raised an unhandled
   `IntegrityError` (500) on a duplicate category name; it now shows a Persian
   form error and creates one row. Seller store create on the second click now
   redirects instead of raising 403.
5. Simple create forms (cart add, product create/edit, image upload, admin
   category create) gained one-shot hidden form tokens in `core/form_tokens.py`
   and their templates; a replayed token is a no-op redirect. All templates also
   get a small `templates/base.html` submit guard that prevents an accidental
   browser double-submit while submitting the clicked button's own value once.

Real runs (2026-12-19):

```text
.venv\Scripts\python.exe -m pytest -q -s core/tests_demo_hardening.py
15 passed, 13 subtests passed in 39.39s

COLD START (HTTP-only): migrate=3.06s seed=2.43s server+scheduler=3.14s demo_flow=8.67s total=17.65s
COLD START (HTTP-only): migrate=3.22s seed=2.38s server+scheduler=3.14s demo_flow=9.50s total=18.68s  (inside manage.py test)

.venv\Scripts\python.exe -m pytest -q -s core/browser_checks.py
5 passed in 58.53s
```

Five checks after step 3 (sequential, exit 0 each, 2026-12-19, logs under
`%TEMP%\p10_step3_checks`; browser checks are separate and excluded from the
normal five checks): `pytest -q -s` **434 passed, 1 warning, 447 subtests
passed in 130.64s**; `manage.py test` **Found 434 / Ran 434, OK** in 123.221s
(`T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`,
`AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.`);
`ruff check .` **All checks passed!**; `manage.py check` exit 0 with only the
intentional `core.W001` missing-key warning in this shell; `makemigrations
--check --dry-run` **No changes detected**. Documentation updated:
`DEMO_RUNBOOK.md` (sections 8.12 cold start and 8.13 failure/recovery cases),
`Checklist.md`, `AUDIT.md`, `PROGRESS.md`. Human/G4 checks remain unticked.

### Step 2 - real-browser Playwright checks

Installed Python `playwright==1.66.1` from the configured pip mirror and added it
to `requirements.txt`. `playwright install chromium` could not download the
bundled Chromium (CDN returned HTTP 403 in this location), so the tests launch
the locally installed **Google Chrome 159.0.8154.108** by executable path; the
helper also accepts installed Microsoft Edge (158.0.4370.61 is present) as a
fallback. No browser was faked or downloaded.

Added `core/browser_checks.py` (`TestRealBrowserDemo`, 4 tests, real
`StaticLiveServerTestCase` HTTP server, real seeded test database, real Chrome
via Playwright, 3 isolated browser contexts for buyer/seller/admin). The file
and class are intentionally outside pytest's default discovery and Django's
`test*.py` discovery, so the normal five checks need no browser; run it
separately with `pytest -q -s core/browser_checks.py`. Each test seeds through
`manage.py seed_demo` and, because unmanaged tables are not cleared by Django's
flush, cleans only its committed domain rows in `tearDown` (append-only
triggers disabled only inside that test-cleanup transaction and re-enabled
immediately; system-setting defaults restored).

What the real browser tests actually do and assert:

1. `test_prd_12_7_core_demo_flow_in_real_browser` — OTP login via the real
   forms + Dev Inbox for seller `0011`, admin `0000`, buyer `0001`; admin
   approves pending seller `0013` through the review form; buyer browses,
   adds to cart, sees checkout, pays **S1** on the mock page (no password/card
   input), lands on the real callback; seller accepts and marks ready through
   `/sell/orders/` buttons; buyer sees delivery note and clicks Received;
   seller submits fake identity/IBAN on the wallet form (masked only, raw
   values absent) and requests 600,000; admin approves payout details and
   marks paid; seller sees `DEMO-<id>` reference and masked IBAN; admin loads
   reports (tables present, seller listed), Audit Log (`payout.paid`), and
   Demo Controls forged callback (security event written, ledger tx count
   unchanged).
2. `test_s5_lost_callback_run_jobs_now_and_s6_duplicate_callback` — buyer pays
   **S5**; payment stays `initiated`/order `pending_payment`; test backdates
   only the payment's `created_at` past the 5-minute reconciliation threshold
   and admin clicks the real **Run jobs now** button; payment becomes `paid`,
   order `awaiting_seller`, exactly one `payment_paid` ledger transaction.
   Then **S6** duplicate callback: one paid payment and one `payment_paid`
   transaction.
3. `test_phone_and_desktop_layouts_labels_controls_and_console` — resizes the
   logged-in buyer/seller/admin pages to **375×812 phone** and **1280×800
   desktop**; visits home, search, product, cart, checkout, mock gateway pay
   page, orders, order timeline, seller products/orders/wallet, admin orders/
   payouts/refunds/reports/audit/Demo Controls, Dev Inbox and mock gateway index
   (19 pages per viewport). Every page: `<400`, `dir=rtl`,
   `width=device-width`, no `documentElement`/`body` horizontal overflow, every
   visible form field labelled, every visible link/button not covered by
   another element (skip link checked separately when focused), and no browser
   console/page errors. Screenshots are saved under the gitignored
   `browser_screenshots/chromium/{phone,desktop}/` folder.
4. `test_keyboard_only_login_and_focus_visibility` — first Tab focuses the skip
   link and Enter moves focus to `<main id="main-content">`; Tab reaches
   `#id_phone`, focus outline is visible, typing and Enter submits the OTP
   request; Tab reaches `#id_code`, typing and Enter logs in; search form works
   with Tab + Enter and add-to-cart form with Tab + Space; across 9 demo pages
   every link/button/visible input/select/textarea has a non-empty accessible
   name, no positive `tabindex` and no disabled control.

The browser test also found and fixed one small real defect:
`templates/base.html` had no favicon link, so the browser console logged a
404 for `/favicon.ico` on every page; a `data:` icon link was added.

Run output: `pytest -q -s core/browser_checks.py` → **4 passed in 58.67s**;
38 screenshots were written under `browser_screenshots/chromium/{phone,desktop}/`
(home, search, product, cart, checkout, mock-pay, orders, order-timeline,
seller-products, seller-orders, seller-wallet, admin-orders, admin-payouts,
admin-refunds, admin-reports, audit-log, demo-controls, dev-inbox,
mock-gateway). Manual Safari/Firefox/WebKit, screen-reader, contrast-tool and
second-device checks are still human/hardware items and stay unticked; see
`REHEARSAL_SHEET.md`.

Five checks after step 2 (sequential, exit 0 each, 2026-12-19, logs under
`%TEMP%\p10_step2b_checks`; browser checks are separate and not part of these
normal five checks): `pytest -q -s` **419 passed, 1 warning, 434
subtests passed in 103.92s**; `manage.py test` **Found 419 / Ran 419, OK**
(T-02 100/100, AC-03 20/20); `ruff check .` **All checks passed!**;
`manage.py check` exit 0 with only the intentional `core.W001`;
`makemigrations --check --dry-run` **No changes detected**.

Branch `feat/phase10-demo-hardening` created from Phase 9 tip `c338f29`
(includes STEP 1 fixes and `PHASE9_REPORT_ADDENDUM.md`). G4 manual rehearsal
items stay unticked until real rehearsal results are reported.

### Step 1 - real deep backup/restore round trip (NFR-07)

Added `scripts/test_backup_restore.ps1` and `core/tests_backup_restore.py`
(2 tests: script safety markers + real round trip when PowerShell/pg tools
exist; the round-trip test skips rather than fakes when tools are absent).
The script creates throw-away source/target databases, runs real
`manage.py migrate --noinput` and `manage.py seed_demo` on the source, adds fake
payout details through the real `submit_payout_details` /
`admin_approve_payout_details` services with a throw-away Fernet key, writes a
real custom-format `pg_dump` via `scripts/backup_db.ps1`, restores it with
`scripts/restore_db.ps1`, and compares: every base-table row count (38 tables),
`v_seller_wallet` and `v_platform_summary` rows, ledger entry/tx counts, totals
and zero-sum per transaction, all 8 user triggers on the three append-only
tables (6 immutable/no-truncate + 2 deferred constraint triggers, all enabled),
all constraints (384), and encrypted payout detail bytes. It also scans the
backup bytes for the Fernet key and fake plaintext national ID/IBAN and checks
the dump is gitignored and untracked. Scratch databases and the dump are removed
in `finally`.

Real run (2026-12-19):

```text
& .\scripts\test_backup_restore.ps1
PASS: backup -> restore -> verify (38 tables, 277 rows, 8 ledger entries, 2 ledger transactions, 8 triggers, 384 constraints, 1 encrypted payout fixture)
```

`pytest -q -s core/tests_backup_restore.py` → **2 passed**. `check_encoding.py`
OK. Five checks after step 1 (sequential, exit 0 each, 2026-12-19): `pytest -q -s`
**419 passed, 1 warning, 434 subtests passed in 96.03s**; `manage.py test`
**Found 419, OK** (T-02 100/100, AC-03 20/20); `ruff check .` **All checks
passed!**; `manage.py check` exit 0 with only the intentional `core.W001`;
`makemigrations --check --dry-run` **No changes detected**. Docs updated:
`DEMO_RUNBOOK.md`, `PRESENTATION_NOTES.md`, `Checklist.md`, `AUDIT.md`.

## Phase 9 - reports and demo tooling - STEP 0 verification, 2026-12-18

Branch `feat/phase8-wallet-payouts`, working tree at `d02f102`, no Phase 9 branch existed.
All five checks were run sequentially on the clean tree and matched the Phase 8 report:
`pytest -q -s` **347 passed, 1 warning, 358 subtests passed** (`T-02 100/100`, `AC-03 20/20`);
`manage.py test` **Found 347 / Ran 347, OK**; `ruff` all checks passed; `check` no issues;
`makemigrations --check --dry-run` no changes. All 15 cited Phase 8 tests were re-run
individually by exact node id (each passed), the Phase 8 test diff `bf0b3e5..d02f102` showed
no deleted/skipped/weakened tests, secret/history scans found no real key/IBAN/national ID,
`.env` is untracked and `.env.example` carries only the placeholder.

Real runner counts for STEP 0b item 1: `wallet/tests.py` collects **25** tests (9 + 6 + 7 + 3),
not 24; `core/tests_seed.py` collects **5** tests, and `git show bf0b3e5:core/tests_seed.py`
had 3, so Phase 8 gained **2** (not 3). The current Phase 8 statements in `PROGRESS.md` and
`AUDIT.md` already say 25 and 5; the only misleading rows were historical 2026-12-02 snapshots
in `AUDIT.md` §3.3, now labelled as historical with the 3 → 5 (+2) note. No code changed.

### STEP 0b fixes

Work log (one commit per item, each with tests; Phase 8 tests kept):

- **Item 1 (docs count):** verified from real runner output (`wallet/tests.py` 25, `core/tests_seed.py` 5, git `bf0b3e5` had 3 seed tests) and annotated the historical `AUDIT.md` §3.3 snapshot; docs already otherwise correct. Commit `a1ac9c7`.
- **Item 2 (AC-02):** `wallet/tests_ac02.py` adds four explicitly named `test_ac02_*` tests (pending/unapproved seller cannot create store; payout without approved identity/IBAN rejected clearly; invalid IBAN rejected; details change while request open/reapproval audit), reusing existing helpers. Commit `5b653f3`; style follow-up `bed924b`.
- **Item 3 (T-20):** `wallet/tests_t20.py` adds two `test_t20_*` tests proving Received and auto-complete release `S` pending→available exactly once while a payout hold stays open on the same seller, and pending+available+hold equals the seller's ledger entry sum before/after. Commit `86af380`.
- **Item 4 (AC-09):** `AC09_EVIDENCE.md` line-by-line table with exact test names; `wallet/tests_ac09.py` covers the partly proven line; P1 `disputed` remains unticked. Commit `3e2a847`.
- **Item 5 (missing/invalid `PAYOUT_ENCRYPTION_KEY`):** `wallet/crypto.py::encryption_key_status` returns only `ok`/`missing`/`invalid`; seller wallet and admin payout pages show a clear safe Persian message and never print the key or plaintext details; submit/details and seed do not 500 or leak. Startup logs a key-free warning (`core/startup.py::log_payout_encryption_warning`) and Django system check `core.W001` (`core/checks.py`) makes the missing/invalid key visible. Tests `wallet/tests_missing_key.py` (8 tests). Commit `1a720b0`.
- **Item 6 (live mode simulated payout):** admin template hides the simulated label/hint in live mode; `mark_payout_paid` rejects empty references and any `DEMO-…` reference when `PAYMENT_MODE=live`; live HTTP POST requires a real bank reference. Tests `wallet/tests_live_sim.py` (3 tests). Commit `fb2935d`.
- **Item 7 (dead code):** removed unused `wallet/services.py::_require_approved_seller`; existing unapproved/non-seller payout tests still pass. Commit `05b03ff`.
- **Item 8 (encoding hygiene):** stripped UTF-8 BOM from 12 tracked `.py/.html/.md` files (no mojibake found); added `scripts/check_encoding.py` (fails on BOM, invalid UTF-8, mojibake markers across `.py/.html/.md/.sql`) and `core/tests_encoding.py` (2 tests). Commit `60d9357`.
- **Item 9 (AC-01 security event):** `accounts/permissions.py::role_required` now writes `security.role_mismatch` Audit Log row for authenticated wrong-role requests, with no personal data, keeping the same 404; anonymous still redirects to login with no row. Tests `accounts/tests_role_mismatch.py` (5 tests: buyer on seller page, seller on admin page, admin on seller page, repeats, anonymous). Commit `98c721e`.
- **Item 10 (SEC-11 alerts):** `core/alerts.py` defines named design constants (not PRD facts): payout-details changes >3 in 24h per seller, failed payments >3 in 24h per buyer, refunds >5 in 24h platform-wide; alerts are `audit_log` rows `security.alert.*` with only counts/threshold/window and a dedupe key. Events call best-effort evaluation; admin `/manage/orders/` lists recent alerts (admin only). Boundary tests `core/tests_alerts.py` (5 tests: each strict `>` boundary, dedupe, no personal data, admin-only list). Commit `7984825`.
- **Item 11 (other findings):** no additional Phase 8 defects beyond items 1–10 were found during verification; no P1/Phase 10 work was built.

Full five-check re-run after item 10 (2026-12-18): `pytest -q -s` **377 passed, 1 warning, 370 subtests passed**; `manage.py test` **Found 377 / Ran 377, OK**; `ruff` flagged one style issue in `wallet/tests_ac02.py` (fixed in `bed924b`; `ruff check` then passed); `manage.py check` exit 0 (reports only the intentional `core.W001` missing-key warning in this dev environment); `makemigrations --check --dry-run` no changes. The style fix was re-tested with `pytest wallet/tests_ac02.py` (4 passed, 6 subtests). A final full five-check run is recorded with the Phase 9 work log below.

## Phase 9 STEP 0 / STEP 1 verification and addendum — 2026-12-19

Verified the Phase 9 tip `8aa331a` on `feat/phase9-reports-demo-tools` before
starting Phase 10. STEP 0 re-ran all five checks and the named tests, re-ran the
AC-12 file (**5 passed**) and the exact AC-09 cited set (**14 passed, 5 subtests
passed**), and re-ran the STEP 0b item files (**30 passed, 12 subtests passed**).
The full evidence, the 11-item STEP 0b table, the AC-09 line-by-line table, the
recorded fix loops and the exact commands/URLs/env-var names are in
`PHASE9_REPORT_ADDENDUM.md`.

STEP 1 found and fixed three small Phase 9 test defects in commit `2d5e4c3`:
the duplicate `demo_reset` action name, the `NoReverseMatch` order dependency in
the two live-mode Demo Controls tests when run alone (the URLconf is now resolved
under mock mode before entering live settings), and the CSRF-token false-positive
risk in the pay-page no-card scan. Run jobs now, forged-callback/timer/refund-mode
live isolation and reset trigger re-arming were verified and needed no code fix
(the reset test asserts all eight user triggers on the three append-only tables
are enabled after normal, refused and failed-reset paths).

Five checks after the STEP 1 fix (2026-12-19, sequential, exit 0 each, logs under
`%TEMP%\phase9_fix_final`): `pytest -q -s` **417 passed, 1 warning, 434 subtests
passed in 77.41s**; `manage.py test` **Found 417 / Ran 417, OK** (T-02 100/100,
AC-03 20/20); `ruff check .` **All checks passed!**; `manage.py check` exit 0 with
only the intentional `core.W001` missing-key warning; `makemigrations --check
--dry-run` **No changes detected**. No push/PR was made (no remote, no `gh`).

## Phase 9 - reports and demo tooling - IMPLEMENTED (mock mode; G4 rehearsal not run) 2026-12-18

Branch `feat/phase9-reports-demo-tools`, started from Phase 8 docs/step-0b tip `e9fd935`.
Build order and scope are in PRD 12.3/12.5/12.6/12.7 and the Phase 9 work log below.

### Phase 9 work log

- **Step 1 — seller reports, commit `0484c50`.** Extended the existing seller wallet page
  `/sell/wallet/` and seller orders page `/sell/orders/` instead of adding parallel pages:
  seller orders list shows three status axes, `P`/`C`/`S` amounts, buyer **display name
  only** (blank falls back to `—`, never phone; `buyer_note` is not shown on the wallet),
  and links to the wallet; the wallet page shows wallet summary (pending/available/payout
  hold/paid-out from `v_seller_wallet`), per-order commission/net, payout requests with
  status and bank reference, and links to seller orders. `seller_id` comes only from the
  logged-in user; query/header `seller_id` tampering is ignored. `wallet/tests_seller_reports.py`
  (2 tests) proves AC-10 totals equal the ledger for that `seller_id`, tampering shows only
  own data, another seller's orders/wallet stay hidden, and PRV-04 buyer display-name/phone
  behaviour.
- **Step 2 — admin financial dashboard, commit `7aa49d5`.** New read-only `reports` app
  (`/manage/reports/`, admin only) backed by `ledger.services.platform_summary`,
  `platform_ledger_figures`, `all_seller_wallets`; template shows completed sales volume,
  earned commission/fees, pending fees, gateway fees, net revenue, refunds, escrow
  balance, per-seller balances, queue counts and SEC-11 alerts. Formulas (PRD 5.4):
  - `completed_sales_volume = Σ ledger_entry.amount where tx.event_type='order_completed' and account IN ('seller_pending','platform_fees_pending')` (= `S + C + B = A`); `completed_sales_count = COUNT(DISTINCT order_completed tx)`.
  - `refunds_total = Σ -ledger_entry.amount where tx.event_type='refund_before_completion' and account='gateway_cash'` (= `A` refunded); `refunds_count = COUNT(DISTINCT refund tx)`.
  - `fees_earned`, `fees_pending`, `gateway_fees`, `cash_held` come directly from `v_platform_summary`; `net_revenue = fees_earned - gateway_fees` (earned `C + B` minus all `G`, including retained refund fees per BR-38); `escrow_balance = cash_held`; `platform_adjustments_total = SUM(account='platform_adjustments')`.
  - Reconciliation identity: `cash_held + gateway_fees == seller_total_liability + fees_pending + fees_earned - platform_adjustments_total`, where `seller_total_liability = Σ v_seller_wallet(pending + available + hold)`; every ledger transaction sums to zero.
  - `reports/tests.py` (3 tests) builds a multi-seller scenario (completed order, paid pending, refunded order, payout hold, paid payout, rejected payout, bank-returned payout): completed volume 2,400,000; fees earned 120,000; pending fees 60,000; gateway fees 48,000; net revenue 72,000; refunds 1,200,000; cash held 2,952,000; seller A pending 1,140,000 / available 540,000 / hold 600,000 / lifetime paid 0; seller B available 540,000 / lifetime paid 600,000; reconciled identity true; all ledger transactions zero; page admin-only, POST 405, anonymous redirect.
- **Step 3 — admin orders/payments page, commit `79a92e2`.** Extended `/manage/orders/`
  (admin only): filters by status across all three axes and by seller (id or store name),
  pagination 20/page preserving filters, per-order history (`order_status_history`) with
  payments (`payment`) and payment events (`payment_event`, raw SQL parameterized) in
  keyboard-accessible `<details>`, plus the unknown-payments queue `#unknown-payments`.
  P0 decision implemented: **per-payment retry now** — POST
  `/manage/payments/<id>/reconcile/` calls `payments.reconciliation.reconcile_payment`
  which locks the row, calls the real gateway `inquire`, and applies the answer through the
  same locked `_apply_inquiry`/`_commit_paid`/`_mark_failed` helpers; it never sets status
  from the request, is a no-op on non-reconcilable rows, records `payment.reconciled` in
  the Audit Log with actor, before/after status and inquiry result, and shows a message.
  Tests `orders/tests_admin.py` (6 tests): axis/seller filters + pagination; event history;
  admin-only/read-only/CSRF; unknown queue → admin retry through real inquiry → paid with
  one balanced ledger set and audit; unreachable inquiry keeps `unknown` and records
  `error`; buyer/seller 404, GET 405, CSRF 403, unknown id 404.
  Five checks after step 3 (2026-12-18, sequential): `pytest -q -s` **388 passed, 1 warning, 370 subtests passed in 61.25s**; `manage.py test` **Ran 388 tests in 57.289s, OK**; `ruff` All checks passed; `manage.py check` exit 0 (only intentional `core.W001` missing-key warning); `makemigrations --check --dry-run` No changes detected.
- **Step 4 — Audit Log search/filter, commit `0514cd0`.** `/manage/audit/` (`reports/audit.py::audit_log_search`,
  admin only, GET-only; POST/HEAD 405) filters by actor (display name,
  normalized phone, user id), exact action (dropdown of distinct actions), entity
  (`type:id`, `type` alone or numeric id) and Jalali date range (`date_from` /
  `date_to` parsed by `core/persian.py::parse_jalali_date`, accepting Persian/ASCII
  digits and `YYYY/MM/DD` or `YYYY-MM-DD`; invalid dates show an error, never a
  500), plus free text across action/reason/target type/before/after JSON;
  30 rows per page with filters preserved in pagination links. Reason and
  before/after JSON are redacted before display: sensitive keys
  (`national`, `iban`, `enc`, `key`, `secret`, `token`, `password`, `cvv`,
  `card`, `pan`) become `***`, as do 10-digit national IDs, `IR`+24-digit IBANs
  and credential-like `key=…`/`secret=…` strings. Templates extend
  `templates/reports/audit_log.html` (RTL, Jalali dates via `to_jalali`, no
  edit/delete form), linked from admin nav and the admin orders page.
  `reports/tests_audit.py` (5 tests): every filter + Jalali dates; helper and
  Persian digits; pagination preserving filters; no plaintext fake national
  ID/IBAN/key shown; admin-only read-only GET-only with wrong-role 404 and
  anonymous redirect. Five checks after step 4 (2026-12-18, sequential):
  `pytest -q -s` **393 passed, 1 warning, 370 subtests passed in 61.13s**;
  `manage.py test` **Ran 393 tests in 56.250s, OK**; `ruff` All checks passed;
  `manage.py check` exit 0 (only intentional `core.W001`); `makemigrations --check --dry-run` No changes detected.
- **Step 5 — Demo Controls, commit `8358133`.** `/demo/controls/` (registered only in
  mock mode and re-checked per view: 404 in live and 404 for every non-admin,
  including anonymous; cannot be enabled by query parameter/cookie/header) offers:
  default mock-gateway scenario selector (used by the mock pay page's default
  button; `demo.setting` mock-only table created by `core/0003_create_demo_setting`,
  no live schema); `MOCK_REFUND_MODE` switch success/delayed/fail persisted in
  `demo.setting` and consumed by `payments/mock_service.py` (env var still takes
  deployment-level precedence); timer override form for reservation TTL, seller
  SLA and auto-complete persisted in `demo.setting` and read only in mock mode by
  `core/settings_reader.py` (`get_demo_timer_override`, also used by
  `orders/services.py`; env vars still take precedence; live ignores all demo
  overrides); "Run jobs now" calls the same five real `JOBS` functions from
  `run_scheduler` and shows each result; forged-callback S10 button sends a
  forged callback through the real `/payment/callback/` endpoint, shows rejection
  (404) and that `security.forged_callback` was written; links to
  `/dev/inbox/` and the new mock-only `/mock-gateway/` landing page. Every change
  writes Audit Log actor + before/after (`demo.default_scenario.changed`,
  `demo.mock_refund_mode.changed`, `demo.timers.changed`, `demo.jobs_run`,
  `demo.forged_callback`). `seed_demo` now seeds the default demo settings
  (S1, success, 3/5/5 minutes) if absent without overwriting existing rows; S9
  amount tamper is P1 and deliberately not built. Tests
  `core/tests_demo_controls.py` (10 tests): 404 matrix incl. live and enabling
  params/headers/cookies, admin page/405s, scenario + real default button,
  refund mode real outcomes + env precedence, CSRF 403 on all five POST actions,
  timers real deadline effects + invalid/live/env safety, forged callback real
  endpoint + security event, Run jobs now real completion via all five jobs.
  Five checks after step 5 (2026-12-18, sequential): `pytest -q -s` **403 passed,
  1 warning, 375 subtests passed in 63.72s**; `manage.py test` **Ran 403 tests in
  62.278s, OK**; `ruff` All checks passed; `manage.py check` exit 0 (only
  intentional `core.W001`); `makemigrations --check --dry-run` No changes detected.

### Step 6 reset design — options, choice and why (documented before implementation)

**Requirements/limits:** one-click reset in Demo Controls; mock mode and admin only
(404 otherwise); POST with typed confirmation + reason; no `TRUNCATE ... CASCADE`;
no weakening/dropping triggers or constraints for live; the reset path must refuse
when `PAYMENT_MODE != mock`; nothing request-reachable may disable append-only
triggers outside mock; after reset the DB must match a fresh `seed_demo` (8 users,
4 categories, 8 products incl. stock-1/stock-0/inactive, seller 0011 available
> 500,000 from a real order, seller 0013 pending, default demo settings); a second
reset must change nothing (apart from the required reset Audit Log row).

**Options considered:**
1. *Keep triggers and delete only mutable rows, leaving ledger/audit rows.* Rejected:
   the seed's real-order wallet balance would double on the next seed, the ledger
   would contain pre-reset money, and the result would not match a fresh seed.
2. *`TRUNCATE ... CASCADE` / dropping triggers or constraints permanently or in a
   live-reachable helper.* Rejected: explicitly forbidden; would weaken the
   append-only protection for live mode.
3. *Restore a database dump / recreate the database.* Rejected: not a web request
   path, needs OS/DB admin tooling and downtime, and exceeds the app's privileges.
4. **Chosen: transactional mock-only reset service.** In one PostgreSQL transaction
   the service verifies `PAYMENT_MODE=mock` again, locks the tables it clears,
   temporarily runs `ALTER TABLE ... DISABLE TRIGGER USER` on exactly
   `ledger_entry`, `ledger_transaction` and `audit_log`, deletes all domain/demo rows
   with plain `DELETE` in foreign-key order, immediately re-enables the same
   triggers in a `finally` block before any other write, restores the 8
   `system_setting` defaults, then calls the real `seed_demo` command (which
   recreates the real-order wallet balance through cart/checkout/mock
   gateway/callback/fulfilment services and re-seeds default `demo.setting` rows).
   After the triggers are re-enabled the service writes the `demo.reset` Audit Log
   row with actor, reason and before/after counts. The route is registered only when
   `PAYMENT_MODE=mock` in `config/urls.py`, and the view/service re-check the mode
   and the admin role on every call; no request parameter, cookie or header can
   change `PAYMENT_MODE` (it comes from the environment/Django settings, and
   `core/startup.py` refuses live mode with demo overrides). PostgreSQL DDL is
   transactional, so any failure rolls back both the deletes and the trigger state;
   the trigger definitions are never altered or removed, only temporarily disabled
   inside that mock-only transaction. No `TRUNCATE ... CASCADE` is used and no
   constraint is dropped. The form requires the exact typed confirmation
   `RESET-DEMO` plus a non-blank reason and CSRF; wrong token/reason/role changes
   nothing. "Matches fresh seed" is checked semantically by natural keys/counts/
   balances/settings (identity sequences and timestamps may continue; the Audit Log
   keeps the reset entry); a second reset leaves the same semantic state unchanged.
   The current admin is logged back in by the same phone after the seed re-creates
   the account (if that phone no longer exists as an admin, the session is cleared).

This design meets every stated limit, so implementation proceeds without asking.

**Step 6 — Demo reset, commit `e631965`.** Implemented the chosen design in
`core/demo_reset.py` (`reset_demo_data`, `ResetRefused`, `CONFIRMATION_TOKEN='RESET-DEMO'`):
mock-only re-check, admin check, exact typed confirmation + non-blank reason, one
PostgreSQL transaction that locks the cleared tables, flushes deferred constraint
triggers, runs `ALTER TABLE ... DISABLE TRIGGER USER` only on `ledger_entry`,
`ledger_transaction` and `audit_log` for the plain FK-ordered `DELETE`s, re-enables
the same triggers immediately in `finally` (and restores the schema's
`SET CONSTRAINTS ALL DEFERRED`), restores the 8 `system_setting` defaults, calls
the real `seed_demo` command, then writes the `demo.reset` Audit Log row after
the triggers are enabled again with actor, reason and before/after counts.
`/demo/controls/reset/` (`demo_reset`) is POST-only via the mock-registered
`core/demo_urls.py`/`config/urls.py`; the view re-checks mock+admin, validates
CSRF/token/reason, re-logs in the same admin phone after the seed or clears the
session if that phone is not a seeded admin, and still records the typed phone
in the audit row. The Demo Controls template adds the reset form (typed
confirmation + reason). No `TRUNCATE ... CASCADE`, no trigger/constraint
dropped or redefined. `core/tests_demo_reset.py` (5 tests): dirty-state reset
restores a fresh seed semantically (8 users, 4 categories, 8 products incl.
stock-1/stock-0/inactive, seller 0011 available > 500,000 from the real order,
seller 0013 pending, seller 0001 ledger match, default 8 system settings,
default demo settings, one new `demo.reset` row, triggers enabled) and a second
reset changes nothing semantically; wrong token/blank reason/CSRF/method change
nothing; live mode refuses HTTP and service without changes; a seed failure
rolls back deletes and leaves triggers enabled; a non-seeded admin is logged out
but the reset is still audited with that phone. Five checks after step 6
(2026-12-18, sequential): `pytest -q -s` **408 passed, 1 warning, 376 subtests
passed in 74.00s**; `manage.py test` **Ran 408 tests in 61.796s, OK**; `ruff`
All checks passed; `manage.py check` exit 0 (only intentional `core.W001`
missing-key warning); `makemigrations --check --dry-run` No changes detected.
- **Step 7 — docs review (`DEMO_RUNBOOK.md`, `PRESENTATION_NOTES.md`).** Rewrote
  the runbook and corrected factual claims in the presentation notes to the
  Phase 9 mock-mode state: real vs simulated table, PostgreSQL/migrate/seed
  steps with the fresh `users=8 categories=4 seller_profiles=3 stores=2
  products=8` output and `created this run: none` second run, OTP via
  `/accounts/otp/request/` → `/dev/inbox/` → `/accounts/otp/verify/?phone=...`,
  `PAYOUT_ENCRYPTION_KEY` (valid Fernet; missing/invalid gives `core.W001` and
  the safe UI message), the five real scheduler jobs, report URLs, S1/S2/S3/
  S4/S5/S6/S10 (no card fields), `MOCK_REFUND_MODE` success/delayed/fail and
  env precedence, seller wallet/payout details request and admin
  approve/mark-paid/reject/bank-return flows with fake demo IBAN, Demo
  Controls and mock-only reset (`RESET-DEMO` + reason), and the scope that is
  deliberately not built (P1, Phase 10, live adapter, G4 unrun). Removed stale
  “92 tests”, “0 jobs”, “Phase 3–9 not coded” claims. Docs-only; five checks
  after step 7 (2026-12-18, sequential): `pytest -q -s` **408 passed, 1
  warning, 376 subtests passed in 82.88s**; `manage.py test` **Ran 408 tests in
  74.166s, OK**; `ruff` All checks passed; `manage.py check` exit 0 (only
  intentional `core.W001`); `makemigrations --check --dry-run` No changes
  detected.
- **Step 8 - named acceptance/access/walk-through tests, commit `a31c623`.** Added
  new Phase 9 tests; no existing acceptance assertion was weakened (three
  existing no-card-field scans got the test-only CSRF-token strip fix noted
  below):
  - `core/tests_demo_controls.py::AccessControlTests` adds two named tests:
    `test_t36_live_mode_all_mock_and_demo_routes_404_even_with_enabling_inputs`
    (live mode: `/demo/controls/` GET+POST, all demo action POSTs including
    reset with a valid token/reason, `/dev/inbox/`, `/mock-gateway/` and every
    mock endpoint are 404 for admin and anonymous even with enabling
    query/header/cookie inputs, state unchanged) and
    `test_t23_demo_tools_404_for_non_admins_and_enabling_inputs_change_nothing`
    (buyer/seller/anonymous 404 on Demo Controls routes, demo settings
    unchanged, no `demo.*` or `security.forged_callback` audit row; only
    `security.role_mismatch` for authenticated wrong-role attempts).
  - `payments/tests_ac12.py`: scenario matrix through real checkout/pay
    page/callback/reconciliation/expiry/refund services. Covers S1 (paid once,
    one balanced ledger set, wallet pending), S2 (decline, retry new authority,
    one ledger set), S3 (fail + TTL release), S4 (abandoned -> failed then TTL
    release), S5 (lost callback -> reconcile paid), S6 (duplicate callbacks
    credit once), S10 (forged callback rejected, `security.forged_callback`,
    no money movement), no card fields on the pay page, and S12
    `MOCK_REFUND_MODE` success/delayed/fail through the refund flow (balanced
    ledger or `refund_failed` admin queue with no invented rows).
  - `core/tests_phase9_named.py::T23Phase9NamedTests`: Phase 9 admin pages/
    actions and Demo Controls/reset are admin-only (404 to buyer/seller,
    anonymous redirect except demo 404, CSRF 403 with no change, unknown IDs
    404); seller A cannot use seller B's order IDs or tamper with `seller_id`
    query/header on `/sell/wallet/` and `/sell/orders/`, and the wallet page
    does not leak seller B's order/buyer data.
  - `core/tests_demo_walkthrough.py::Prd127DemoWalkthroughTests`: automated
    PRD 12.7 mock-mode walk-through on a fresh `seed_demo` with a generated
    test Fernet key: OTP login via Dev Inbox for admin/seller/buyer, approve
    pending seller 0013, seller products, browse/add to cart, checkout
    breakdown, S1 on the mock pay page (no card fields), callback verify,
    admin dashboard, seller accept/ready, buyer sees delivery info and taps
    Received, wallet available, report/admin dashboard checks, payout details
    with fake identity/IBAN shown masked only, admin approval, payout request
    with hold, admin simulated mark-paid with `DEMO-<id>`, wallet history,
    forged callback from Demo Controls rejected with security event and no
    ledger rows, Audit Log search page, then one-click `RESET-DEMO` + reason
    restoring the fresh seed semantics (8 users, 4 categories, 8 products,
    pending 0013, stock-1/stock-0/inactive, wallet >500,000 from real order,
    default settings, `demo.reset` audit row) and keeping the admin logged in.
  - `PROGRESS.md`/`Checklist.md`/`AUDIT.md` updated to the real final state;
    manual G4 rehearsal, P1 and Phase 10 items remain unticked/not built.
  - Test-reliability fix surfaced by a final run: the pay/result/checkout
    "no card fields" scans searched the whole HTML including the random hidden
    CSRF token value, which can randomly contain `cvv`. The scans now strip
    only `<input ... name="csrfmiddlewaretoken" ...>` before checking markers
    (`payments/tests_ac12.py`, `payments/tests_mock_gateway.py`,
    `payments/tests_callback.py`, `orders/tests_checkout.py`,
    `core/tests_demo_walkthrough.py`); no assertion was weakened and all
    non-token HTML is still checked.
  Final five checks on the final tree (2026-12-19, sequential, logs in
  `%TEMP%\phase9_step8_final`): `pytest -q -s` **417 passed, 1 warning, 434
  subtests passed in 87.25s** (exit 0; warning is the expected Pillow
  DecompressionBombWarning); `manage.py test` **Ran 417 tests in 81.248s, OK**
  (exit 0; T-02 100/100, AC-03 20/20); `ruff check .` **All checks passed!**
  (exit 0); `manage.py check` exit 0 with only the intentional `core.W001`
  missing-`PAYOUT_ENCRYPTION_KEY` warning (tests set their own key);
  `makemigrations --check --dry-run` **No changes detected** (exit 0).

### Phase 9 final state (2026-12-19)

Implemented on `feat/phase9-reports-demo-tools`: seller reports (F-16),
admin financial dashboard, admin orders/payments queues, audit-log search,
mock-only Demo Controls with one-click reset (F-17), docs, and named tests.
The 417-test suite covers AC-10, AC-12 (S1-S6/S10/S12), T-23 and T-36 for the
new surfaces. **Deliberately not built:** P1 items (CSV export F-27,
notifications, disputes, settings UI, transaction history, data-health page,
S7/S8/S9/S11, admin adjustment UI, BR-36), Phase 10, real live-gateway
adapter. **Still unrun:** the manual two-pass G4 rehearsal on a real browser/
device, so G4 remains unticked. No push/PR was made.

## Phase 8 - seller wallet and payouts (F-15) - IMPLEMENTED 2026-12-17

Branch `feat/phase8-wallet-payouts`, started clean from Phase 7 docs tip `bf0b3e5`.
All seven Phase 8 steps are implemented; P1 admin-adjustment UI/negative-balance rules
(BR-36) and Phase 9 reports/Demo Controls were deliberately not started.

### Final verification (run sequentially on the final tree, 2026-12-17)

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q -s` | **347 passed, 1 warning, 358 subtests passed in 52.74s**; `T-02 result: 100/100 runs had exactly one winner (PostgreSQL).` and `AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.` |
| `.venv\Scripts\python.exe manage.py test` | **Found 347 test(s); Ran 347 tests in 59.917s; OK**; same T-02 100/100 and AC-03 20/20 prints |
| `.venv\Scripts\python.exe -m ruff check .` | **All checks passed!** (exit 0) |
| `.venv\Scripts\python.exe manage.py check` | **System check identified no issues (0 silenced).** (exit 0) |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | **No changes detected** (exit 0) |

Focused Phase 8 + seed re-run: `pytest -q wallet core/tests_seed.py` →
**38 passed, 9 subtests passed in 11.66s** (25 wallet service/ledger tests, 6 HTTP/view
tests, 2 PostgreSQL barrier tests, 5 seed tests).

### What was built (steps 1–7)

1. **Wallet from the ledger only.** `wallet` app with unmanaged models and a state-only
   migration; no balance table. `get_wallet` reads `v_seller_wallet`, transactions read
   `v_wallet_transaction`; seller reads require an explicit `seller_id` (SEC-12/BR-34).
   Seller page `/sell/wallet/` shows pending, available, payout hold, lifetime paid out,
   per-order commission/net (US-S05), masked details, payout requests and ledger history.
2. **Payout details.** Full legal name, 10-digit national ID, `IR` + 24-digit IBAN with
   ISO 13616 mod-97 check digits. National ID and IBAN encrypted with Fernet using
   `PAYOUT_ENCRYPTION_KEY` from the environment; only a placeholder is in `.env.example`;
   ciphertext stored in `seller_profile.national_id_enc` / `iban_enc`, masked in UI/audit,
   owner/admin visibility only, missing key refuses to save. Admin approval before first
   payout; changing details requires fresh approval and is blocked while a request is
   open; all changes/approvals Audit-Logged with reasons.
3. **Payout request.** Approved seller + approved details, amount ≥ `min_payout_amount`
   (500,000) and ≤ available, no other open request. Locks the seller profile, creates one
   unique `PO-…` `payout_ref`, and moves `X` available → payout hold with a ledger
   transaction in the same DB transaction; Audit-Logged. PostgreSQL barrier test proves
   two simultaneous requests create exactly one.
4. **Admin processing.** `/manage/payouts/` queue shows seller, store, amount, approval
   state, masked details, wallet totals per seller and actions. Reject requires a reason
   and moves `X` hold → available. Mark paid is row-locked/idempotent, records date and a
   bank reference (`DEMO-<id>` generated in mock mode; required in live mode), posts hold
   decrease; a second sequential or simultaneous click posts nothing new. Mark failed
   after paid requires a reason/note and returns `X` to available. Every action is
   Audit-Logged; PostgreSQL barrier test proves two simultaneous mark-paid clicks record
   one paid ledger set and one audit row.
5. **Admin adjustment service only.** `ledger.services.post_admin_adjustment` with
   mandatory reason, zero-sum compensating entries and idempotency; unit-tested. Admin UI
   and BR-36 negative-balance rules remain P1 and were not built.
6. **Seed.** `seed_demo::_ensure_demo_wallet_balance` gives seller `09000000011` available
   balance above the minimum via one real buyer order through cart, checkout, mock
   gateway S1, callback verification, seller accept/ready and buyer completion; no
   ledger row is hand-inserted. Second run creates/moves nothing (`created this run: none`,
   `demo_wallet=1`); live mode refused. Tests: `core/tests_seed.py` (5 passed).
7. **Tests/docs.** `wallet/tests.py` (25), `wallet/tests_views.py` (6),
   `wallet/tests_concurrency.py` (2), extended `core/tests_seed.py` (5). Covered: T-01
   full OTP→cart→S1→accept/ready→Received→payout details/approval→request→mark-paid;
   T-20 extended with payout hold; T-21/T-22/T-28; T-23 wallet/payout isolation and
   admin-page 404s; AC-02 payout lines; AC-09 all except the P1 dispute line, including
   a seller with several transactions and a refunded order; encryption at rest and no
   plaintext/national ID/IBAN/key in logs or Audit Log; every ledger transaction sums to
   zero and each seller's pending+available+hold equals their entries; concurrent tests
   use PostgreSQL barriers and clean up without `TRUNCATE ... CASCADE` by disabling only
   the append-only triggers during cleanup. T-02 remains 100/100 and AC-03 20/20.

### Fix loops during implementation

- Repaired double-encoded Persian strings in `wallet/services.py` and `wallet/views.py`;
  verified no mojibake remains in the touched files.
- Fixed `request_payout` Audit-Log state serialization by casting `available` to `int`.
- Corrected test setup/expectations: `payout_details_for_actor` raises `WalletError` for
  non-owners; shared `connection_cursor` helper moved to `wallet/support.py`; mark-failed
  test marks paid first; AC-09 buckets recomputed after paid and extended with another
  paid order so pending/available/hold are simultaneously non-zero and all sum to the
  seller's ledger entries.
- Corrected view tests to import `Order` from `orders.models`, to expect the project's
  OTP login redirect (`/accounts/otp/request/`) for anonymous users, and updated the
  admin payout table to include the `payout_ref` column (colspan 10).
- Final cleanup removed accidental UTF-8 BOMs from edited Python files and repaired one
  corrupted section-sign comment in `config/urls.py`; all five checks were then re-run
  sequentially and are the results recorded above.

### Still open / blocked (not claimed done)

- **P1 (not built):** admin-adjustment UI, BR-36 negative-balance rules, AC-11 admin
  settings change UI/audit; AC-09 `disputed` order line; AC-05 P1 overpayment/expiry
  lines.
- **Phase 9 (not built, unticked in `Checklist.md`):** seller/admin report pages and
  financial dashboard, consolidated admin queues/reports, Audit Log search, orders and
  payments admin page, Demo Controls page, one-click reset, mock-refund switch UI,
  "run jobs now", demo timer overrides, and the actual G4 end-to-end rehearsal.
- **Cross-cutting gap left unticked:** SEC-11 automated alerts for frequent IBAN changes,
  payout alerts and a many-refunds threshold are not implemented; IBAN changes and payout
  actions are individually Audit-Logged. AC-01 still lacks a security-event Audit Log row
  for a plain role mismatch (existing 404 divergence).
- Repo has no git remote and no `gh`; CI has never run and no PR exists.

## Phase 8 — seller wallet and payouts (F-15) — STEP 0 verification, 2026-12-17

Branch `feat/phase7-refunds`, working tree clean at `e9f1d89`; no Phase 8 branch existed.
All five checks were run sequentially and matched the Phase 7 report exactly:
`pytest -q -s` → **312 passed, 1 warning, 349 subtests passed** with `T-02 result: 100/100`
and `AC-03 result: 20/20`; `manage.py test` → **Found 312 test(s); Ran 312 tests; OK**;
`ruff check .` → **All checks passed!**; `manage.py check` → **no issues (0 silenced)**;
`makemigrations --check --dry-run` → **No changes detected**.

**Named-test re-runs (each test file/test class run individually from the Phase 7
suite):** T-13 (`refunds/tests_flow.py::SellerAndAdminCancellationTests::test_seller_reject_returns_stock_then_poll_refunds_and_reverses_commission`),
T-14 end to end (`orders/tests_fulfilment.py::FulfilmentJobTests::test_t14_sla_expiry_cancels_and_returns_stock_exactly_once`
plus `refunds/tests_flow.py::SellerAndAdminCancellationTests::test_sla_expiry_cancels_and_poll_refunds_exactly_once`),
T-15 (`refunds/tests_flow.py::BuyerCancellationRuleTests`), T-16
(`refunds/tests_flow.py::FailedRefundQueueTests::test_failed_refund_lands_in_the_admin_queue_and_the_ui_never_says_refunded`),
T-17 (`refunds/tests.py::RefundSuccessTests` and `refunds/tests_concurrency.py`),
T-35 success/delayed (`refunds/tests.py::RefundModesTests`,
`refunds/tests_flow.py::FailedRefundQueueTests::test_delayed_refund_stays_pending_until_inquiry_confirms_it`),
AC-07, plus `orders/tests_fulfilment.py::T01PurchaseChainTests`: **20 passed in 5.19 s**
(previous targeted batch: 9 passed in 4.04 s). AC-08's "cancelled/refunded order means
zero earned commission" is asserted in the buyer-cancel (zero commission) and seller-reject
tests (`platform_fees_earned` sum 0, `platform_fees_pending` net 0, wallet matches ledger).

**Partial gap found and reported honestly:** the existing multi-order ledger test
`orders/tests_fulfilment.py::T01PurchaseChainTests::test_a_seller_with_several_orders_matches_the_ledger_every_time`
uses two completed orders for one seller and no refunded order; the refund tests use
one order per seller. A seller holding several ledger transactions **including one
refunded** is therefore not yet proven and is added in Phase 8 step 7.

**History check:** `git diff 7337938..e9f1d89` over all test files shows no deleted test
other than one expanded rename in `core/tests_scheduler.py`
(`test_phase5_and_phase6_jobs_are_registered_with_real_functions` →
`test_phase5_phase6_and_phase7_jobs_are_registered_with_real_functions`, assertions
extended) and only added tests in `refunds/`. No skip/xfail/weakened assertion was found.

**Doc corrections:** `AUDIT.md` now states the exact fallback stored by
`transition_order` for an optional buyer cancel reason (`'buyer_cancelled'`, because the
`cancel_needs_reason` CHECK requires a non-null reason) and records this STEP 0
verification. `Checklist.md` Phase 8 status notes the STEP 0 result and the multi-transaction
gap; remaining status statements matched the code/history (nothing else contradicted).
Repository still has no git remote and no `gh`.

## Phase 7 — cancellation and full refunds (F-13) — STEP 0 verification, 2026-12-15

Branch `feat/phase6-fulfilment`, working tree clean at `7337938`; `git branch -a`
listed nine local branches and **no Phase 7 branch**. Per the prompt, no Phase 7
branch was created yet because STEP 0 changes no code; it will be
`feat/phase7-refunds` from `feat/phase6-fulfilment`.

**Real check results (run one after the other, never in parallel):**

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q -s` | **285 passed, 1 warning, 349 subtests passed** in 44.94 s; printed `T-02 result: 100/100 …` and `AC-03 result: 20/20 …` |
| `.venv\Scripts\python.exe manage.py test` | **Found 285 test(s); Ran 285 tests in 38.801s … OK** (exit 0); same T-02/AC-03 prints |
| `.venv\Scripts\python.exe -m ruff check .` | **All checks passed!** (exit 0) |
| `.venv\Scripts\python.exe manage.py check` | **System check identified no issues (0 silenced).** (exit 0) |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | **No changes detected** (exit 0) |

The report's 285 / T-02 100/100 / AC-03 20/20 all held. **No discrepancy, so the
build proceeded.**

**Test-history check (Phase 5 tip `78fa973` → Phase 6 tip `7337938`).** I compared
every `def test_*` name in every test file. Two files changed:

- `core/tests_scheduler.py`: three test names changed because Phase 6 made the
  old expectations false — `test_phase5_jobs_are_registered_with_real_functions`
  → `test_phase5_and_phase6_jobs_are_registered_with_real_functions`, and
  `test_sla_and_autocomplete_are_not_faked_before_phase6` →
  `test_sla_and_autocomplete_use_the_real_phase6_services`. The job set assertion
  now requires four real services instead of two; no assertion was removed.
- `orders/tests.py`: `test_every_other_transition_is_rejected` was replaced by
  `test_illegal_transitions_change_nothing_and_are_logged` (same illegal edges,
  plus an audit-row count) and `test_the_full_prd_chain_is_allowed_and_terminal_states_are_final`
  was added. `test_paid_transition_requires_a_verified_payment_state` was
  strengthened: an `initiated` payment must still fail, then a real `paid` row
  must pass. The old assertions that `accepted`/buyer-cancel were illegal were
  deleted because Phase 6 made those edges legal per PRD 5.2.

No test was skipped, xfailed, deleted without a replacement covering the same
behaviour, or weakened; no product constraint was loosened.

**Documents corrected (only statements contradicted by code/history):**

- `Checklist.md`: the gate preamble still said **255 tests** and Phase 5 only →
  now 285 with Phase 6 tip `7337938`; T-14, T-20 and T-27 were marked
  “BLOCKED BY Phase 5/6” although the jobs and completion posting exist and are
  tested → now PARTIAL (T-14, refund money Phase 7) or ticked (T-20/T-27) with
  test names; the P0-gate preamble and demo rehearsal steps 2–8 still said code
  “does not exist” → now reflect Phases 3–6 and leave only Phases 7–9 blocked;
  T-36 marked partial/blocked although its test passes → ticked; T-03
  scheduler test name fixed; `MOCK_REFUND_MODE` and demo-timer rows no longer
  claim no code exists; audit-log row no longer says forged callbacks are
  unaudited.
- `AUDIT.md`: the “only three apps / no models/views/services” framing and the
  “0 jobs” scheduler command comment were contradicted by Phases 3–6 → marked
  superseded/updated. The 2026-12-02 P0 gate snapshot is now labelled as a
  superseded snapshot.
- `PROGRESS.md`: this section.

**Not changed:** the Phase 6 design choice the user accepted (paid order
rejected/cancelled before handover stops at `refund_pending`, settlement
`not_applicable`, stock returned, no Refund row until Phase 7). The `refund`
table remains empty and untouched. Repository still has **no git remote and no
`gh`**.

## Phase 7 — cancellation and full refunds (F-13) — implementation, 2026-12-16

Branch `feat/phase7-refunds` created from `feat/phase6-fulfilment` at `7337938`.
Commits: `b1f8a3e` (Refund model over the existing unmanaged `refund` table,
state-only migration), `756206d` (refund service, ledger posting, gateway
`inquire_refund`/mock refund modes, 6 service tests), `05f0b40` (PRD 7.5
cancellation rules/views/templates, admin queue and retry, `poll_refunds`
registered and scheduler test, 21 flow/concurrency tests), plus this docs commit.

**What was built.**

- `refunds` Django app: `Refund` model (`managed = False`, table
  `refund`, `ORDER_PAYMENT_STATUS` mapping `pending/success/failed` to
  `refund_pending/refunded/refund_failed`). The migration is state-only and
  creates no table/DDL.
- `refunds/services.py`: `request_refund`, `confirm_refund`, `fail_refund`,
  `process_refund_pending_orders`, `poll_refunds`. One row per order via
  `idempotency_key = order:<id>:full`; `refunded` is set only from an adapter
  `success` answer to `refund` or `inquire_refund` (BR-37); the refund
  confirmation writes `order.payment_status='refunded'`, the `Refund` row and
  the zero-sum ledger set in **one** transaction. Concurrent/duplicate calls
  use `select_for_update(skip_locked)` and an IntegrityError-safe get-or-create.
- `ledger/services.py::post_refund_before_completion`: `gateway_cash -A`,
  `seller_pending +S`, `platform_fees_pending +(C+B)`; the gateway fee expense
  from the paid event stays (BR-38), completion never posted so no commission is
  earned (BR-39).
- Gateway: abstract `PaymentGateway.inquire_refund`, implemented by `MockGateway`;
  `payments/mock_service.py` honours `MOCK_REFUND_MODE=success|delayed|fail`;
  delayed stores `refunded_at = now() + 60 seconds`, stays `pending` until
  `inquire_refund` confirms after that moment. No adapter is named outside
  `payments/gateway.py`/`payments/mock_gateway.py`.
- Cancellation (PRD 7.5, reused `orders.services.transition_order` and its
  stock-return path): buyer free in `pending_payment` and `awaiting_seller`
  (typed reason optional; a non-null `buyer_cancelled` value satisfies the DB
  `cancel_needs_reason` CHECK); seller only at `accepted` with mandatory
  reason; seller rejection and SLA expiry leave `refund_pending` and are claimed
  by `poll_refunds`; admin may cancel any non-terminal order with mandatory
  reason; buyer sees no cancel form after `accepted` and is pointed to the
  seller's delivery contact. Every cancellation/rejection writes
  `order.cancelled`/`order.rejected` to the Audit Log with actor/reason.
- Admin `/manage/orders/` lists the three axes and only allowed cancel actions;
  `/manage/refunds/` is the `status='failed'` queue with a mandatory-reason
  retry (`/manage/refunds/<id>/retry/`) that goes through the adapter again and
  never assumes success. Buyer detail shows refund status; failed refund copy
  never says refunded. Checkout summary states the gateway fee is not refunded.
- `poll_refunds` registered in `core/management/commands/run_scheduler.py` at
  60 s live / 15 s demo; `core/tests_scheduler.py` expects the five-job set.
  No Phase 8/9 code, no fake rows, no refund status written without adapter
  confirmation.

**Tests added (27):** `refunds/tests.py` 6 service/ledger/gateway tests
(`756206d`); `refunds/tests_flow.py` 19 HTTP/flow tests; `refunds/tests_concurrency.py`
2 PostgreSQL barrier-synchronised concurrency tests. They cover T-13/T-14/T-15/
T-16/T-17/T-35, AC-07/AC-08/AC-09 cancellation lines, delayed refund,
success/fail modes, admin queue/retry, endpoint isolation, duplicate/concurrent
claiming and one-ledger-set assertions.

**Fix loops (honest history):**

1. First targeted run of the new flow/concurrency/scheduler tests:
   **22 passed, 5 failed**. Failures: (a) the buyer optional-reason path tried to
   store `NULL` in `cancel_reason`, which the existing `cancel_needs_reason`
   DB CHECK rejects — fixed in `transition_order` by storing the non-null
   fallback `buyer_cancelled` (the form stays optional); (b) the checkout notice
   test requested `/checkout/` with an empty cart — fixed by adding a product to
   the cart first; (c–e) three test helper orders in `cancelled`/`rejected`
   states were built with NULL `cancel_reason`/`cancelled_by` — fixed the
   `make_order` helper to populate valid values. Targeted rerun: **27 passed**.
2. First full-run pass: 312 tests passed in both runners, but `ruff check .`
   found one unused import (`seller_can_cancel` in `orders/views.py`); removed
   it and ruff passed. No test was skipped, weakened or deleted; no product
   constraint was loosened.

**Real five-check results, run sequentially on the final Phase 7 code/tests
(2026-12-16):**

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q -s` | **312 passed, 1 warning, 349 subtests passed** in 54.23 s; printed `T-02 result: 100/100 runs had exactly one winner (PostgreSQL).` and `AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.` (exit 0) |
| `.venv\Scripts\python.exe manage.py test` | **Found 312 test(s); Ran 312 tests in 47.823s; OK**; same T-02/AC-03 prints (exit 0) |
| `.venv\Scripts\python.exe -m ruff check .` | **All checks passed!** (exit 0) |
| `.venv\Scripts\python.exe manage.py check` | **System check identified no issues (0 silenced).** (exit 0) |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | **No changes detected** (exit 0) |

**Live scheduler log (2026-12-16, demo mode, ~32 s run, then stopped):**
`run_scheduler` logged five added jobs (`expire_reservations`,
`reconcile_payments`, `enforce_seller_sla`, `auto_complete_orders`,
`poll_refunds`), `Scheduler started`, and at 15 s logged:
`Running job "poll_refunds (trigger: interval[0:00:15] ...)"`, then
`refunds.services: refund_poll_run started=0 finished=0`, and
`Job "poll_refunds ..." executed successfully` alongside the other four jobs.
Earlier scheduler evidence (2026-12-15) covered the four Phase 5/6 jobs; this
run adds the fifth.

**Blocked / not done (not faked):** Phase 8 seller wallet page/payouts; Phase 9
reports, admin dashboard, Demo Controls page, reset, and the UI switch for
`MOCK_REFUND_MODE` (the environment variable and service path are implemented;
there is no UI toggle); payout/ledger/wallet endpoint isolation (T-23 wallet
part); settings/payout audit and alerts for many refunds/IBAN changes; demo
rehearsal end to end. Repository still has **no git remote and no `gh`** —
nothing was pushed and CI was not run.

## Phase 6 — fulfilment, delivery info and order timeline — 2026-12-15

Branch `feat/phase6-fulfilment`, created from `feat/phase5-jobs-ledger` at
`78fa973` (Job A's concurrency proof). Working tree was clean; `git branch -a`
listed the nine local branches and no `feat/phase6-*` before this one.
`git log --oneline -n 20` still ended at `78fa973`.

**Baseline (Job A's verified run at `78fa973`, 2026-12-15):**

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe manage.py test` | **Found 257 test(s); Ran 257 tests … OK**; printed `T-02 result: 100/100 …` and `AC-03 result: 20/20 …` |
| `.venv\Scripts\python.exe -m pytest -q -s` | **257 passed**, 338 subtests; same T-02/AC-03 prints |
| `.venv\Scripts\python.exe -m ruff check .` | **All checks passed!** |
| `.venv\Scripts\python.exe manage.py check` | **System check identified no issues (0 silenced).** |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | **No changes detected** |

The 257 matched Job A's report (255 + 2 concurrency tests), so the expected baseline
held.

**Built:**

1. **Full server order state machine (PRD 5.2, BR-12).**
   `orders/services.py::transition_order` now owns every PRD edge: payment,
   seller accept/reject, ready-for-handover, buyer Received, system/admin/buyer
   cancellation. It locks the order row, rejects any edge or actor outside the
   table before writing, checks the three-axis and SLA/payment preconditions,
   applies timestamps and axes in the same transaction, writes exactly one
   `order_status_history` row (actor, time, reason) and logs/audits a refused
   attempt. Views map `OrderTransitionError` to HTTP 409 with no state change.
   Disputes (P1) stay absent. A paid order rejected/cancelled before handover
   returns stock and stops at `refund_pending`; refund money is Phase 7 and is
   not faked.
2. **Completion posting and jobs.** `ledger.services.post_order_completed` posts
   the PRD 5.4 completion entries (seller pending → available, fees earned) once
   by business key. `orders/jobs.py::{enforce_seller_sla, auto_complete_orders}`
   drive overdue orders through the same locked machine, so each order changes
   exactly once. Both are registered in `JOBS` at 1 min / 15 s.
3. **Seller side (BR-13).** `/sell/orders/` lists only `payment_status='paid'`
   orders of the signed-in seller, with the SLA deadline and a server-rendered
   countdown plus a live JS countdown; accept, reject-with-mandatory-reason and
   ready-for-handover actions are POST-only.
4. **Buyer side (F-12, AC-06, PRV-02).** `/orders/` and `/orders/<id>/` show the
   order, payment, settlement and status timeline. Delivery instructions/contact
   appear only to the owning buyer and only from `accepted`; the buyer note
   appears only to that order's seller. A `ready_for_handover` order exposes
   “Received”, which completes it and releases the wallet exactly once.

5. **PRD preconditions tightened.** `pending_payment → awaiting_seller` now
   requires a payment row already marked `paid` (or the order axis already paid),
   not merely `initiated`/`verifying`; the real callback writes `paid` first in
   the same transaction. Buyer/seller ownership is enforced in the filtered query,
   not just in the template.

**Tests:** `orders/tests_fulfilment.py` (23 tests) covers AC-06, T-14, T-20 via
Received and via auto-complete, T-27, T-01 up to Received, illegal 409s + audit
rows, SLA-late acceptance, T-23 endpoint isolation for the new seller endpoints,
delivery-info privacy (unrelated buyer/seller/admin), stock return, and a seller
with several ledger transactions. `orders/tests_fulfilment_concurrency.py`
(4 tests) starts the completion and job paths from two barrier-synchronised
threads on PostgreSQL: two Received clicks, auto-complete twice, Received racing
auto-complete, and the SLA job twice — each yields exactly one completion or
cancellation, one history row and one ledger set. `orders/tests.py` now checks
the full chain, terminal states and the verified-payment precondition;
`core/tests_scheduler.py` expects four jobs.

**Full checks after the build (in order):**

- `.venv\Scripts\python.exe manage.py test` → **Found 285 test(s); Ran 285 tests … OK** (T-02 **100/100**, AC-03 **20/20**)
- `.venv\Scripts\python.exe -m pytest -q -s` → **285 passed, 1 warning, 349 subtests passed**
- `.venv\Scripts\python.exe -m ruff check .` → **All checks passed!**
- `.venv\Scripts\python.exe manage.py check` → **System check identified no issues (0 silenced).**
- `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` → **No changes detected**

`orders/migrations/0002_orderstatushistory.py` records the already-existing
`order_status_history` table as unmanaged, like the other raw-schema models.

**Live scheduler run (2026-12-15, ~50 s, demo mode):** `.venv\Scripts\python.exe
manage.py run_scheduler` was started in a separate process and stopped after the
run; APScheduler logged `expire_reservations`, `enforce_seller_sla` and
`auto_complete_orders` running every 15 s and `reconcile_payments` every 30 s,
each `executed successfully`.

**Documents corrected (only contradictory statements):** `Checklist.md`'s
“JOBS is empty / 0 jobs”, “seller SLA and auto-complete BLOCKED”, the whole
“Phase 6 NOT STARTED — no order code” block, PRV-02 “no orders exist”, T-01/T-13/
T-15 wording, and demo steps 2/9 “no cart” were stale. `AUDIT.md`'s same
statements were corrected with 2026-12-15 dates, and `PROGRESS.md` gains this
section. Historical dated snapshots were left as history.

**Still honestly open:** T-01 needs Phase 8 payout; T-13/T-14's refund *money*
and buyer cancellation after acceptance are Phase 7; T-15 has no buyer cancel
page yet; notifications and disputes are P1. There is still no git remote/CI.

## Phase 5 STEP 0 verification — 2026-12-13 (change nothing yet)

Branch `feat/phase4-checkout-payment`, working tree clean. `git branch -a` lists the
seven local branches (no `feat/phase5-*` yet); `git log --oneline -n 20` ends at
`8f4c046 Phase 4 step 6: payment callback + server-side verify` (2026-12-11). There is
**no step-7 commit**, so the repository contains Phase 4 steps 1–6 only.

**Real check results (run one after the other):**

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q -s` | **228 passed**, 291 subtests; printed `T-02 result: 100/100 …` and `AC-03 result: 20/20 …` |
| `.venv\Scripts\python.exe manage.py test` | **Found 228 test(s); Ran 228 tests … OK** (exit 0); same T-02/AC-03 prints |
| `.venv\Scripts\python.exe -m ruff check .` | **All checks passed!** |
| `.venv\Scripts\python.exe manage.py check` | **System check identified no issues (0 silenced).** |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | **No changes detected** |

**Discrepancy with the Phase 4 report: it claimed 237 tests; both runners collected
and passed 228 at STEP 0.** Per-file `def test_` counts summed to 228 (accounts 28,
cart 12, catalog 20, core 55, inventory 13, orders 35, payments 65). The 228 matched
this file's own step-6 entry; the 9-test difference was exactly the shape of the
missing “step 7” named-test pass (T-04/T-05/T-06/T-34/T-36 + AC-05), which this file
already said was missing. I found no 237 anywhere in the working tree or git history.
**I stopped before writing Phase 5 code.** After the user confirmed 228 as the true
baseline and asked for step 7, JOB A added **8 named tests on 2026-12-13**, bringing
the real count to **236** (see “Phase 4 step 7” below).

**Document contradictions found and corrected (documents only):**

- `Checklist.md` said the gate status was 2026-12-03 and that checkout/payment “do not
  exist yet”. Replaced with a 2026-12-13 status: G1 and G2 met, Phase 4 steps 1–6
  committed, G3/G4 still unmet (G3 needs Phase 5: T-07/T-18/T-32 and T-04's ledger
  half).
- `Checklist.md` said the five jobs were “BLOCKED BY Phase 3”. They are **Phase 5**.
- `AUDIT.md`'s gate table said G3 had “no payments or ledger code, BLOCKED BY Phase
  4/5”; it now records that Phase 4 code exists and only the ledger/jobs (Phase 5)
  are missing.
- `AUDIT.md`'s “STEP 6: Final report” table (dated 2026-12-02) still said Phase 4 was
  “IN PROGRESS (step 3/7)” and that G2 was not met, contradicting the later Phase 3/4
  sections and git history. It is now explicitly marked as a superseded 2 Dec snapshot.

**Other checks:** no “pence” (or penny/£) appears in the working tree or in
`git log --all -S pence`. `core/migrations/0001_initial.py` has **29
`CREATE TABLE`** statements and **41 `REFERENCES`** (the docs' “29 tables” is correct;
no doc states an FK count). `core/sql/schema.sql` has 31 `CREATE TABLE` statements
(the two extra are the mock schema/table), so “31” is not a table-count contradiction.
The “39 tables” in the restore evidence includes Django's own tables; I did not re-run
backup/restore in this STEP 0. `run_scheduler.py` registered **0 jobs** at STEP 0.

## Phase 5 — background jobs and double-entry ledger — 2026-12-13

Branch `feat/phase5-jobs-ledger`, created from `feat/phase4-checkout-payment` at
`6338dad` (Phase 4 step 7). **G3 is now met.**

| Step | What was built | Evidence | Suite |
|---|---|---|---|
| 1 | Ledger models over the existing tables: `LedgerTransaction` / `LedgerEntry`, `managed = False`, append-only, with `ledger/migrations/0001_initial.py` recording the unmanaged state | `ledger/models.py`, `ledger/migrations/0001_initial.py` | 236 (start) |
| 2 | Posting service: validates `A = P + B` and `A = S + C + B`, refuses non-zero sums and fewer than two lines, skips zero lines, is idempotent by `(event_type, ref_type, ref_id)`, reuses `core/money.py`, and reads the gateway fee `G` from the payment (never estimates it) | `ledger/services.py` | — |
| 3 | Wire the paid event into the same transaction as the state change: `payments/verify.py::_commit_paid` posts `gateway_cash +(A−G)`, `gateway_fee_expense +G`, `seller_pending −S`, `platform_fees_pending −(C+B)`; a `LedgerError` rolls the whole paid effect back. Only the paid event is wired (completed/payout/refund are Phase 6/7/8) | `payments/verify.py`, `ledger/services.py` | — |
| 4 | Jobs: `payments/reconciliation.py::reconcile_payments` calls `inquire` for `initiated`/`verifying`/`unknown` older than X minutes, routes `paid` through `_commit_paid`, `failed`/`abandoned` through `_mark_failed`, leaves `pending` alone, and writes one `payment.unknown_alert` per too-long-unknown payment. `JOBS` registers `expire_reservations` (60/15 s live/demo) and `reconcile_payments` (300/30 s); seller SLA/auto-complete stay **BLOCKED BY Phase 6/7** and are not registered | `payments/reconciliation.py`, `core/management/commands/run_scheduler.py` | — |
| 5 | Tests: T-18 (40 boundary runs), AC-08 worked example/snapshot, append-only and wallet checks; T-07, T-32, T-34 S4, T-04 ledger half, AC-05 repeated/forged zero-ledger-row lines; scheduler registry/interval tests | `ledger/tests.py` (9), `payments/tests_jobs.py` (7), `core/tests_scheduler.py` (+3) | **255 passed** |

Phase 5 full checks (run one at a time, in order):

- `.venv\Scripts\python.exe -m pytest -q -s` → **255 passed, 1 warning, 338 subtests passed**; printed `T-02 result: 100/100 …` and `AC-03 result: 20/20 …`
- `.venv\Scripts\python.exe manage.py test` → **Found 255 test(s); Ran 255 tests … OK** (exit 0); same T-02/AC-03 prints
- `.venv\Scripts\python.exe -m ruff check .` → **All checks passed!**
- `.venv\Scripts\python.exe manage.py check` → **System check identified no issues (0 silenced).**
- `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` → **No changes detected**

**Still honest about what is not built:** completion/payout/refund/adjustment
postings, the seller-SLA and auto-complete jobs, and the P1 AC-05 lines remain
**BLOCKED BY Phase 6/7/8**. They are not stubbed, not registered and not faked.


## Verified facts on 2026-12-02

Everything in this section was re-run on this machine on **2026-12-02** on branch
`docs/truthful-update`. None of it is copied from the earlier notes below.

**Git / GitHub**

- `git status` → clean, no uncommitted work.
- `git remote -v` → **empty: this repository has no remote.**
- `gh` is **not installed**, so `gh pr list` / `gh run list` could not be run at
  all. **No pull request exists and no CI run has ever executed.** I could not
  verify CI on GitHub.
- Branches: `main`, `feat/repo-hygiene-ci-secrets`, `feat/demo-seed-runbook`,
  `feat/phase0-1-hardening`, `feat/security-ops-a11y`, plus this branch
  `docs/truthful-update`. The feature branches are all ancestors of this branch,
  so nothing is "left open" — there is no hosting to open it against.
- **`main` is 36 commits behind the inherited tip** (38 behind this branch at the
  2 Dec check) and does **not** contain `AUDIT.md`, `PROGRESS.md` or
  `PRESENTATION_NOTES.md` at all. All earlier work lives on
  `feat/security-ops-a11y`. `docs/truthful-update` was created from `main` and
  then fast-forwarded to that tip so the documents would exist (no content was
  changed by the fast-forward).
- Audit baseline: `5e5436a 2026-11-20 docs: add audit, architecture, presentation
  and verification reports`.
- `git log 5e5436a..HEAD` → **31 commits** at the inherited tip and **33** at the
  2 Dec check, plus this pass's documentation commits.
- `git diff --stat 5e5436a..HEAD` → **69 files changed** at the 2 Dec check
  (**70** after this pass committed `PRESENTATION_NOTES.md`).

**Fresh command results (2026-12-02)**

| Command | Result |
|---|---|
| `.venv\Scripts\python.exe -m pytest` | **92 passed**, 1 warning (expected Pillow), exit 0 |
| `.venv\Scripts\python.exe manage.py test` | **Ran 92 tests … OK**, exit 0 |
| `.venv\Scripts\python.exe -m ruff check .` | **All checks passed!** (0 errors), exit 0 |
| `.venv\Scripts\python.exe manage.py check` | no issues (0 silenced), exit 0 |
| `manage.py makemigrations --check --dry-run` | No changes detected, exit 0 |

Tests per file (pytest collection): `accounts/test_login_e2e.py` 1,
`accounts/tests_auth.py` 4, `accounts/tests_flows.py` 14,
`accounts/tests_isolation.py` 3, `accounts/tests_sessions.py` 6,
`catalog/tests.py` 20, `core/tests.py` 7, `core/tests_accessibility.py` 5,
`core/tests_audit.py` 4, `core/tests_logging.py` 8, `core/tests_rules.py` 2,
`core/tests_scheduler.py` 3, `core/tests_security.py` 2, `core/tests_seed.py` 3,
`core/tests_startup.py` 10 = **92**. The two runners collect the same 92.

**Seed and gate G1 (run on a fresh database)**

- Created a throwaway database `dorm_marketplace_seedtest`, ran `manage.py
  migrate --noinput` then `manage.py seed_demo`:
  `users=8 categories=4 seller_profiles=3 stores=2 products=8`,
  second run `created this run: none` → **idempotent**. The database was dropped
  afterwards (only `dorm_marketplace` remains).
- Real OTP flow on that fresh database (`/accounts/otp/request/` →
  `/dev/inbox/` → `/accounts/otp/verify/`):
  - admin `09000000000` → verify **302 → `/`**, `/manage/seller-applications/` **200**, `/sell/products/` **404**
  - seller `09000000011` → verify **302 → `/`**, `/sell/products/` **200**, `/manage/seller-applications/` **404**
  - buyer `09000000001` → verify **302 → `/`**, `/` **200**, `/manage/seller-applications/` **404**
  - **G1 is met for all three roles.**
- `& .\scripts\test_restore.ps1` printed
  `PASS: backup -> restore -> verify (39 tables, 8 system_setting rows).`
  (When the script is run with its stderr redirected, PowerShell stops on a
  harmless `dropdb … does not exist, skipping` NOTICE; run as `& .\scripts\...`
  it passes. That is a shell quirk, not a script failure.)

**What changed since the audit baseline, per checklist phase**

- **Phase 0 setup — CHANGED (still PARTIAL):** seed script implemented;
  `pytest.ini` now collects `tests_*.py` so both runners see the same tests;
  CI gained `ruff`, `manage.py check` and `makemigrations --check`; `.env.example`
  added; `.gitignore` extended; Jalali/toman template filters wired;
  self-hosted Vazirmatn fonts; JSON logs with request IDs; phone-width CSS;
  `TEAM.md` filled from repo names (roles still unassigned); scheduler heartbeat
  removed (now honestly reports 0 jobs).
- **Auth, roles, audit log — CHANGED (still PARTIAL):** server-side session
  revocation for users and admins with audit rows; explicit
  `requires_reason=True` contract replaced the keyword rule; T-37, AC-01 role
  matrix, session-expiry/logout/blocked-user/IP-limit tests; end-to-end OTP
  login test.
- **Seller application, catalog, store, products — unchanged, re-verified 2026-12-02.**
- **Inventory and cart — CHANGED (Phase 3 done 2026-12-03):** atomic
  reservation/release/commit services, expiry with unpaid-order cancellation,
  T-02 100/100 and AC-03 20/20 on PostgreSQL, and the server-side single-store
  cart with breakdown. Checkout and the paid-order commit caller remain Phase 4.
- **Checkout / gateway / payment verify — unchanged (NOT STARTED), re-verified 2026-12-02.**
- **Background jobs and ledger — unchanged status (NOT STARTED); only the
  scheduler registry was refactored and `JOBS` is empty.**
- **Fulfilment and timeline — unchanged (NOT STARTED).**
- **Cancellation and refunds — unchanged (NOT STARTED).**
- **Seller wallet and payouts — unchanged (NOT STARTED).**
- **Reports and demo tooling — CHANGED (partly):** the demo *seed data* (admins,
  buyers, sellers, 4 categories, 8 products) now exists and is tested; the Demo
  Controls page, "run jobs now", timers and reset still do not exist.
- **Cross-cutting security/privacy/NFR — CHANGED (still PARTIAL):** HTTPS/HSTS
  and secure cookies outside DEBUG; live-mode startup guard; Windows
  backup/restore scripts with a passing restore test; `/rules/` privacy page;
  accessibility markers (skip link, focus, labels, `scope="col"`); JSON logs and
  OTP/phone redaction; dead code removed (`CSRFMiddlewareFix`, root
  `templates/home.html`).
- **P0 test gate — CHANGED (still mostly NOT STARTED):** T-37 and parts of AC-01
  and T-23 now have tests; every other gate test still depends on Phase 3–8.
- **Demo rehearsal — CHANGED (still mostly NOT STARTED):** backup taken and
  restore tested.
- **P1 backlog — unchanged (NOT STARTED).**

**Gates**

- **G1 Login — now MET for all three roles** (was "buyer only" in the audit).
- **G2 Stock — MET 2026-12-03** (T-02 100/100 and T-03 expiry pass on
  PostgreSQL; AC-03 exact scenario also passes 20/20). **G3 Payment and G4 Demo
  — still not met** (no checkout, payment or ledger code exists).

---

# Phase 3 — inventory reservation and cart (started 2026-12-03)

Branch: `feat/phase3-inventory-cart`, created from `docs/truthful-update` (that branch has
not been merged, so it is the current tip). No Phase 4 checkout or payment code was written.

| Step | What was built | Evidence | `pytest` |
|---|---|---|---|
| 1 | Inventory reservation service: atomic conditional `UPDATE`, all lines in one transaction in fixed product-ID order, release-once, commit, stock movements | `inventory/services.py`; `inventory/tests.py` 7 tests (`test_reserve_lines_uses_condition_and_writes_movement`, `test_reserve_more_than_available_fails_and_changes_nothing`, `test_reserve_all_lines_is_all_or_nothing`, `test_lines_are_processed_in_fixed_product_id_order`, `test_duplicate_order_item_is_rejected`, `test_release_is_idempotent_and_happens_once`, `test_commit_decreases_on_hand_and_reserved_once`) | **99 passed** |
| 2 | Expiry service function: expire past-TTL active reservations, free stock once, cancel the still-unpaid order, write `StockMovement`; scheduler wiring deliberately left to Phase 5 | `inventory/services.py::expire_reservations`; `inventory/tests_expiry.py` 4 tests (`test_t03_expiry_frees_stock_cancels_order_and_writes_movement`, `test_expiry_is_idempotent_and_cannot_release_twice`, `test_expiry_leaves_reservations_inside_ttl_alone`, `test_expiry_does_not_cancel_an_order_with_payment_in_flight`) | **103 passed** |
| 3 | T-02 concurrency test: 100 scripted runs, two buyers race for one "Last Item Demo" unit on PostgreSQL | `inventory/tests_concurrency.py`; actual output **`T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`** Test asserts PostgreSQL and checks one winner, `reserved <= on_hand`, one active reservation and one movement per run | **104 passed** |
| 4 | Server-side single-store cart: add/remove, explicit cross-store replacement warning, current price/stock recheck, no stock hold, subtotal/service-fee/total breakdown, cart page and product-detail add form | `cart/` app (`models.py`, `services.py`, `views.py`, `urls.py`), `templates/cart/cart.html`, product detail form; `cart/tests.py` 13 tests | **116 passed** |
| 5 | AC-03 exact race (`on_hand=3`, two buyers each want 2) plus the AC-04/T-03 evidence pass, and a test-isolation fix for committed rows in unmanaged tables | `inventory/tests_concurrency.py::test_ac03_two_buyers_each_want_two_of_three_units`; actual output **`AC-03 result: 20/20 runs had exactly one order for 2 of 3 units.`** `tearDown` deletes committed domain rows in FK order because Django's flush ignores unmanaged tables | **117 passed** |

Step 1 full checks (2026-12-03): `pytest` 99 passed; `manage.py test` Ran 99 tests, OK;
`ruff check .` All checks passed; `manage.py check` no issues; `makemigrations --check
--dry-run` No changes detected. The new `inventory.0001` migration is state-only
(`managed = False`), because the table already exists from `core.0001`.

Step 2 full checks (2026-12-03): `pytest` 103 passed; `manage.py test` Ran 103 tests, OK;
`ruff check .` All checks passed; `manage.py check` no issues; `makemigrations --check
--dry-run` No changes detected. T-03 is covered by 4 tests. The expiry function cancels
only orders still in `pending_payment` with `payment_status IN ('none','failed')`; it
deliberately does not overwrite a payment that is `initiated` or `verifying`, because
that decision belongs to Phase 4. The scheduler job itself is **not** wired (Phase 5).

Step 3 full checks (2026-12-03): `pytest` **104 passed**; `manage.py test` **Ran 104
tests, OK** and printed `T-02 result: 100/100 runs had exactly one winner (PostgreSQL).`;
`ruff check .` All checks passed; `manage.py check` no issues; `makemigrations --check
--dry-run` No changes detected. **Gate G2 is met** (T-02 100/100 + T-03).

Step 4 full checks (2026-12-03): `pytest` **116 passed**; `manage.py test` **Ran 116
tests, OK** (T-02 still printed **100/100**); `ruff check .` All checks passed;
`manage.py check` no issues; `makemigrations --check --dry-run` No changes detected. The
new `cart.0001` migration is state-only (`managed = False`) for the existing `cart` and
`cart_item` tables. The cart does not reserve stock. One existing catalog test changed:
`test_product_detail_cart_disabled` asserted the temporary disabled placeholder that
Phase 3/F-07 is meant to replace; it is now `test_product_detail_cart_enabled`, with the
reason written in the test comment. No assertion was weakened elsewhere.

Step 5 full checks (2026-12-03): `pytest` **117 passed**; `manage.py test` **Ran
117 tests, OK** and printed both `T-02 result: 100/100 runs had exactly one
winner (PostgreSQL).` and `AC-03 result: 20/20 runs had exactly one order for 2
of 3 units.`; `ruff check .` All checks passed; `manage.py check` no issues;
`makemigrations --check --dry-run` No changes detected.

Step 5 found and fixed a real test-isolation bug, not a product bug. This
project uses `managed = False` models over pre-created tables, so Django's
`TransactionTestCase` flush truncates only the contrib tables and leaves the
project's committed rows behind. `test_ac03` therefore left `Race Cat` in
`category` and the next test failed on the unique name. `tearDown` now deletes
the committed domain rows in foreign-key order; `TRUNCATE ... CASCADE` is not an
option because `audit_log` and the ledger tables are append-only. No test was
weakened, skipped or deleted, and no product constraint was loosened.

AC-04 is split by phase exactly as the PRD requires: the cart-side cross-store
warning/replacement is proven in `cart/tests.py`, while minimum-order rejection,
the idempotency key, displayed = stored = adapter amount, and the price-change
warning need checkout and remain Phase 4. T-03 expiry is already proven by 4
tests; its scheduler wiring remains Phase 5.

One false alarm: I first ran `pytest` and `manage.py test` **in parallel**, and
`manage.py test` failed to create `test_dorm_marketplace` because both runners share that
database. Rerunning them one after the other passed. This matches the earlier note in this
file; it was a test-runner collision, not a code failure.

---

# Phase 4 — checkout, gateway adapter, mock gateway and payment verify (started 2026-12-05)

Branch: `feat/phase4-checkout-payment`, created from `feat/phase3-inventory-cart`
(`7816ea7`). STEP 0 was verified green before any code was written: working tree clean,
`pytest` **117 passed** with `T-02 result: 100/100 …` and `AC-03 result: 20/20 …`,
`manage.py test` **Ran 117 tests … OK** with the same prints, `ruff check .` all checks
passed, `manage.py check` no issues, `makemigrations --check --dry-run` no changes
detected. No Phase 4 code existed yet at that point.

| Step | What was built | Evidence | `pytest` |
|---|---|---|---|
| 1 | `orders` app: unmanaged `Order` / `OrderItem` / `Payment` models over the existing `shop_order` / `order_item` / `payment` tables; `orders/services.py::transition_order` allowing only `pending_payment -> awaiting_seller` and `pending_payment -> cancelled` (everything else raises `OrderTransitionError`; full state machine = Phase 6); raw-SQL order fixtures in the Phase 3 tests replaced by the new models without touching any assertion | `orders/models.py`, `orders/services.py`, `orders/tests.py` (7 tests), `orders/migrations/0001_initial.py` (state-only, `managed = False`); `inventory/tests.py` + `inventory/tests_concurrency.py` now import `Order`/`OrderItem` | **124 passed** |
| 2 | Shared money math: `core/money.py` with `round_half_up_bps` = `(x*y+5000)//10000`, `buyer_fee_b`, `commission_c` (clamped `C <= P`, `C_min` floor), `seller_net_s` = `P - C`, `amount_a` = `P + B`, `invariant_holds` (`A = S + C + B`) and `breakdown()` returning the full snapshot `P b B A r C S`; `cart/services.py::_money_breakdown` now delegates to it (single implementation) | `core/money.py`, `core/tests_money.py` (11 tests: round-half-up half cases, PRD worked example `P=1,200,000` ⇒ `C=60,000`/`B=12,000`/`A=1,212,000`/`S=1,140,000`, invariant sweep over 6 prices × 6 rates × 6 rates, `C <= P` clamp, `C_min` floor, cart delegation) | **135 passed** |
| 3 | `payments` app with the `PaymentGateway` interface: four abstract methods (`create_payment`, `verify`, `inquire`, `refund` — the PRD's `createPayment` etc.) with keyword-only inputs matching PRD 12.2, frozen result dataclasses (`CreatePaymentResult`, `VerifyResult`, `InquireResult`, `RefundResult`) limited to `authority`/`pay_url`/`ref_id`/`fee`/`status`/`refund_ref`, `UnavailableGateway` (raises `GatewayUnavailable`, touches nothing) and `get_gateway()` selecting by `PAYMENT_MODE` (`mock`/`live` → refusing adapter for now; unknown mode refused, never silently mocked) | `payments/gateway.py`, `payments/tests_gateway.py` (9 tests: contract, partial-adapter `TypeError`, signature shapes, immutability, live/mock/unknown selection, source scan proving no app module names a concrete adapter) | **144 passed** |
| 4 | Mock gateway: real migration `payments.0001` creating `mock_gateway.mock_transaction` (mock mode only, DDL identical to `core/sql/schema.sql`, applied to the dev DB too); `mock_service.py` (raw SQL, gateway-side store: authority-once, verify rules, `min(round(amount×1%), 60000)` fee, `MOCK_REFUND_MODE` refunds); `MockGateway` adapter; five PRD endpoints with per-view live-mode 404; pay page with scenario buttons and no card fields; scenarios S1-S6/S10/S12; callback delivery simulated in-process (no `httpx`) | `payments/migrations/0001_create_mock_gateway.py`, `mock_service.py`, `mock_gateway.py`, `mock_views.py`, `mock_urls.py`, `templates/payments/mock_pay.html`, `config/urls.py` conditional include; `payments/tests_mock_gateway.py` (34 tests incl. every scenario and the live-mode 404 sweep) | **178 passed** |
| 5 | Checkout page + service: `orders/checkout.py` revalidates every line (active store/product, stock, BR-10), detects a price change between display and submission (PRD 5.7, displayed numbers never compute money — BR-17), enforces the `min_order_amount` setting (BR-11), snapshots `P b B A r C S` through `core.money.breakdown` with an `invariant_holds` re-check, then writes order + lines + reservation + the `created` payment attempt in **one** transaction and calls the gateway after the commit through `payments.gateway` only (authority stored → `initiated`, attempt row proven to exist before the call); `GatewayUnavailable` ⇒ one transaction fails the attempt, releases the reservations and cancels the order (reason `gateway_unavailable`, one history row) while the buyer keeps the cart; idempotency-key replay answers with the same order/payment/pay URL; cart cleared only when the session starts; `orders/views.py` + `orders/urls.py` + `templates/orders/checkout.html` (breakdown, BR-41 rules summary linking `/rules/`, delivery note, pay button that disables itself on submit, no card fields), routes added to `config/urls.py`, cart page links to `/checkout/` | `orders/checkout.py`, `orders/views.py`, `orders/urls.py`, `templates/orders/checkout.html`, `templates/cart/cart.html`; `orders/tests_checkout.py` (28 tests: AC-04 idempotency at service and HTTP level, displayed = stored = adapter amount, price-change warning, minimum from settings, forged client amounts ignored, gateway-unavailable compensation with history row, BR-10 own store, inactive/stock/empty rejections, snapshot math, TTL/order number, note validation) | **206 passed** |
| 6 | Callback + verify: `payments/urls.py` registers `CALLBACK_PATH` as `payment_callback` (consistency test vs the constant checkout hands the adapter); `payments/views.py` rate limits per IP (30/h) and per authority (10/h) **before** any lookup (`core/ratelimit.py` — the OTP windowed counter moved unchanged out of `accounts.otp`), parses `Authority` for lookup and `Status` for the event row only, and renders one fixed 404 sentence for unknown/foreign authorities plus a `security.forged_callback` audit row; `payments/verify.py` verifies server-to-server with `expected_amount = payment.amount`, locks the payment `FOR UPDATE`, re-checks `paid` before applying anything, and applies all `paid` effects (payment + `ref_id`/`gateway_fee`/`paid_at`, `transition_order → awaiting_seller` three axes in one UPDATE, every `commit_reservation`, `payment.paid` audit row) in ONE transaction — ledger entries **BLOCKED BY Phase 5**, not faked; declines end `failed` with the reservation held for retry, verify errors/amount mismatch end `unknown` (+ `payment.verify_error` admin-alert row), a paid-but-cancelled order ends `unknown(order_not_accepting)`; result page from DB only (paid / failed-with-retry / under review); retry (`orders/checkout.py::retry_payment` + `payment_retry` POST route) starts a NEW attempt for the same order/reservation until TTL, refusing non-buyers, non-failed states and expired orders; `payment_event` rows written for request/callback/verify | `core/ratelimit.py`, `payments/events.py`, `payments/verify.py`, `payments/views.py`, `payments/urls.py`, `templates/payments/result.html`, `config/urls.py`, `orders/checkout.py` (retry + request event), `orders/views.py`, `orders/urls.py`, `accounts/otp.py` (delegate); `payments/tests_callback.py` (22 tests: T-05 five identical callbacks, T-06 forged + foreign authority, `Status=OK` never pays, S2 decline keeps stock, S2→retry→S1→paid, S5/S6, verify-error/adapter-error under review, cancelled-order guard, no second gateway call after paid, rate-limit flood, disclosure, no card data, retry guards) | **228 passed** |
| 7 | PRD-named P0 tests only (the behaviours already existed): `payments/tests_phase4_named.py` adds T-04 + T-34 S2 (`test_t04_t34_s2_decline_then_retry_pays_exactly_once`), T-34 S3 (`test_t34_s3_user_cancel_fails_the_attempt_and_allows_retry`), T-34 S4 Phase 4 half (`test_t34_s4_abandoned_payment_waits_for_the_phase5_ttl_release`), T-36 (`test_t36_live_mode_mock_gateway_and_dev_inbox_are_404`), AC-05 success (`test_ac05_success_stores_ref_fee_and_commits_stock_once`), AC-05 forged/repeated (`test_ac05_forged_and_repeated_callbacks_create_no_extra_effects`) and AC-05 lost/abandoned (`test_ac05_lost_and_abandoned_payments_wait_for_phase5_jobs`); `orders/tests_checkout.py` adds `test_ac04_cross_store_warning_same_key_and_amount_chain`. T-05/T-06 keep their existing named tests. Ledger rows, the reconciliation job and the TTL release are **BLOCKED BY Phase 5** and not faked | `payments/tests_phase4_named.py` (7 tests), `orders/tests_checkout.py` (1 new AC-04 test) | **236 passed** |

Step 7 full checks (2026-12-13): `pytest` **236 passed** (291 + 7 new subtests = 298
subtests; 8 new tests), T-02 **100/100**, AC-03 **20/20**; `manage.py test`
**Found 236; Ran 236 tests … OK**, exit 0, same prints; `ruff check .` All checks
passed; `manage.py check` no issues; `makemigrations --check --dry-run` No changes
detected. **Zero fix loops** on the full run. The only correction was before the
first run: my new AC-04 test first read `cart_summary()` with invented keys
(`store_id`/`lines`); the real return is `cart`/`items`, so I fixed the test to use
the actual service contract before running it. No assertion was weakened.

Step 1 full checks (2026-12-05): `pytest` **124 passed** (117 + 7 new, T-02 still
**100/100**, AC-03 still **20/20**); `manage.py test` **Ran 124 tests, OK** (exit 0) with
the same T-02/AC-03 prints; `ruff check .` All checks passed (after adding the
`# noqa: RUF012` annotations to the generated migration, matching the Phase 3
migrations); `manage.py check` no issues; `makemigrations --check --dry-run` No changes
detected. No test was deleted, skipped, xfailed or weakened. One ruff fix loop (migration
annotations); zero test-fix loops.

Step 2 full checks (2026-12-05): `pytest` **135 passed** (11 new money tests,
229 subtests); `manage.py test` **Ran 135 tests, OK** with T-02 **100/100** and
AC-03 **20/20**; `ruff check .` All checks passed; `manage.py check` no issues;
`makemigrations --check --dry-run` No changes detected. Two fix loops: (a) my own
test asserted the invariant with the fee *rate* instead of the fee *B* — fixed the
test, not the math; (b) import order for ruff `I001`. `core/money.py` is now the
only place `(x*y + 5000) // 10000` exists; `cart/services.py` delegates to it, so
the cart display and the order snapshot use identical arithmetic.

Step 3 full checks (2026-12-05): `pytest` **144 passed** (9 new gateway tests,
241 subtests); `manage.py test` **Ran 144 tests, OK** with T-02 **100/100** and
AC-03 **20/20**; `ruff check .` All checks passed; `manage.py check` no issues;
`makemigrations --check --dry-run` No changes detected. Two fix loops: (a) my
signature test forgot that class-level methods expose `self` — fixed the test;
(b) ruff `SIM117` nested `with` — merged. In this step `get_gateway()` returns
the refusing `UnavailableGateway` for both `mock` and `live`: the mock adapter is
step 4 and no live adapter exists in this repository, so both say so instead of
importing something that is not there. An unknown `PAYMENT_MODE` raises
`GatewayUnavailable` rather than falling back to a working mode.

Step 4 full checks (2026-12-06): `pytest` **178 passed** (34 new mock-gateway
tests, 264 subtests); `manage.py test` **Ran 178 tests, OK** with T-02
**100/100** and AC-03 **20/20**; `ruff check .` All checks passed;
`manage.py check` no issues; `makemigrations --check --dry-run` No changes
detected. `manage.py migrate` also applied `payments.0001_create_mock_gateway`
on the real dev database (table exists, 0 rows). Four fix loops: (a) a syntax
typo in the new test file; (b) a real product bug — `get_transaction` read
`cur.description` after the cursor context had closed; (c) the pay URL had a
trailing slash the PRD does not use, plus six tests unpacked `VerifyResult`
like a tuple; (d) four ruff findings (two unused `noqa`, nested `with`,
loop variable shadowing `path`). `get_gateway()` now returns the real
`MockGateway` for mock mode; live mode still refuses with a clear Persian
message because no live adapter exists here. No `httpx` was added: the mock
verifies in-process against its own table and simulates gateway→shop callback
delivery through the WSGI stack (PRD 12.6 lists gateway network behaviour as
the simulated part).

Step 5 full checks (2026-12-10): `pytest` **206 passed** (28 new checkout
tests, 271 subtests); `manage.py test` **Ran 206 tests, OK** with T-02
**100/100** and AC-03 **20/20**; `ruff check .` All checks passed;
`manage.py check` no issues; `makemigrations --check --dry-run` No changes
detected. **Zero fix loops** — all five checks were green on the first full
run, and no test was deleted, skipped, xfailed or weakened. Two design
decisions worth recording: BR-11's minimum applies to the items subtotal `P`
(a buyer fee can never push a too-small order over the line, proven by
re-seeding the setting to 200,000 in the test), and the cart is cleared only
once the payment session actually starts — a gateway failure therefore leaves
the buyer with their cart (PRD 5.3.3) while a started session cannot be
checked out twice. `CALLBACK_PATH = '/payment/callback/'` is referenced by
checkout but registered by step 6; the mock gateway stores it and the route
does not exist yet.

Step 6 full checks (2026-12-11): `pytest` **228 passed** (22 new callback/
verify tests, 291 subtests); `manage.py test` **Ran 228 tests, OK** with T-02
**100/100** and AC-03 **20/20**; `ruff check .` All checks passed;
`manage.py check` no issues; `makemigrations --check --dry-run` No changes
detected. **One fix loop, and it was in the test, not the product:** the T-05
test forgot to mark the gateway transaction paid before firing its five
callbacks, so verify honestly answered `not_paid` and the page rendered
"failed" five times (each render also carried a fresh CSRF token because the
test used a new client per request). The test now pays gateway-side without
following the browser return — so it controls exactly how many callbacks
arrive — and reuses one client; no assertion was weakened and no product
code changed. Three decisions worth recording: an already-`paid` payment
answers from storage and **never** calls the gateway again (a test patches
`payments.verify.get_gateway` to explode on any call); a verified payment
whose order is no longer `pending_payment` becomes
`unknown(order_not_accepting)` with an audit row rather than violating the
`axes_consistent` CHECK (the surplus refund is P1 F-24); and the retry window
closes at the TTL even though releasing/cancelling the expired order is the
Phase 5 job (BLOCKED BY).

Money math (step 2), the `PaymentGateway` interface (step 3), the mock
gateway with its `mock_gateway.mock_transaction` migration (step 4), the
checkout page/service (step 5) and the callback + verify endpoint (step 6)
are built; T-04/T-05/T-06/T-34/T-36 plus the AC-05 payment criteria
(step 7) are **not built yet** — the behaviours are tested under descriptive
names, the PRD-numbered names and prints come with step 7, and T-04's ledger
half plus T-07/T-18/T-32 stay **BLOCKED BY Phase 5**. Gate G3 stays unmet
until Phase 5 (T-07, T-18, T-32).

---

Date: 2026-11-20
Branch: `feat/repo-hygiene-ci-secrets` (no branch name was supplied in the prompt, so this name was chosen per `BRANCHING.md`)
Base: `main` at `a8c0993`

## Done

- **Git inspection (Step 1).** Reported the 4 existing commits, the single `main`
  branch, no remote, 12 modified files and 5 untracked files. Confirmed the workflow
  folder is `.github/workflows/`.
- **Repository hygiene (Step 2).**
  - `.gitignore` now also ignores `.pytest_cache/`, `.ruff_cache/`, `OpenCodeTest/`,
    `_test_private_uploads/`, `.vscode/`.
  - Added `.env.example` with safe placeholders for every variable named in `AUDIT.md`.
  - Committed the pending work in logical commits (hygiene, env example, lint cleanup,
    session-revocation audit, docs).
  - **Redacted the real database password from `AUDIT.md` before committing it** so no
    secret entered git.
- **pytest collection (Step 3).** `pytest.ini` now matches `tests_*.py` as well, so
  pytest collects **30** tests, identical to `manage.py test` (was 23).
- **CI (Step 4).** `.github/workflows/ci.yml` now runs `manage.py check` and
  `makemigrations --check --dry-run`, and caches pip downloads. No ruff step added.
- **Credentials (Step 6).**
  - Checked AUDIT bug #4 without printing values: the `.env` DB password **is**
    identical to the git author email string, so the audit claim is supported.
  - Rotated the configured PostgreSQL password and generated a new
    `DJANGO_SECRET_KEY`; updated only the gitignored `.env`.
  - Confirmed a live database connection with the new credentials and ran `manage.py
    check` successfully.

### Test counts after each step

| Step | `pytest` | `manage.py test` |
|---|---|---|
| Baseline | 23 passed | 30 passed |
| 2 (hygiene + commits) | 23 passed | 30 passed |
| 3 (pytest collection) | **30 passed** | 30 passed |
| 4 (CI changes) | 30 passed | 30 passed |
| 6 (credentials rotated) | 30 passed | 30 passed |

Both suites exit 0. The only warning is the expected Pillow decompression-bomb warning
from the intentionally huge test image.

## Failed / blocked

- **Step 5 is BLOCKED BY missing GitHub CLI authentication** (not by a Phase).
  `gh` is not installed, and the repository has no remote. Therefore no private repo,
  push, pull request, `gh run watch`, CI result, or merge happened. GitHub CI has
  **not** been verified.

## Still left

- Install and authenticate GitHub CLI, then run Step 5:
  - `winget install --id GitHub.cli`
  - `gh auth login`
  - Then: create the private repo, push `main` and
    `feat/repo-hygiene-ci-secrets`, open the PR, wait for CI, fix any failures, and
    merge only when green.
- The old password string still exists in git commit metadata as the author email
  (`git log`). History was intentionally not rewritten. Rotation makes that value
  useless as a database credential; changing the git author email for future commits
  is optional.
- No Phase 3+ work was started.

---

## Demo seed, G1 login check and demo runbook

Date: 2026-11-20
Branch: `feat/demo-seed-runbook` (no branch name was supplied in the prompt, so this name was chosen per `BRANCHING.md`)
Base: `d30b39a` on `feat/repo-hygiene-ci-secrets` (that earlier branch is still unmerged because this machine has no git remote; see "Failed / blocked")

### Done

- **`seed_demo` implemented (PRD 12.4).**
  - Creates 2 admins (`09000000000`, `09000000009`), 3 buyers (`09000000001..003`), 2 approved sellers with stores (`09000000011` Glow Room, `09000000012` Midnight Bites) and 1 pending seller (`09000000013`) for the admin-approval demo.
  - Creates the 4 categories (Cosmetics, Food, Clothing, Handmade) and 8 products. `Last Item Demo` has stock 1; one product has stock 0; one product is inactive.
  - Uses the existing service functions for seller application, admin approval, store creation and product creation, so their normal audit rows are written. `write_audit` is also called directly for demo user creation and role grants.
  - **Bypasses (deliberately):** user rows, role rows and category rows are written directly with SQL/ORM because the project has **no service functions** for those three things yet. Nothing financial is bypassed.
  - **Idempotent:** a second run reports `created this run: none` and changes no row counts, including `audit_log`.
  - **Mock-only:** raises `CommandError` unless `PAYMENT_MODE=mock`.
  - Prints the exact Dev Inbox login steps and the phone number for each role.
- **Tests added (`core/tests_seed.py`, 3 tests).** They assert the expected rows and roles, the two approved stores plus the pending application, the 4 categories and 8 products (including stock 1 / stock 0 / inactive), the audit rows, idempotency (same counts and same audit count on the second run), and that live mode creates nothing.
- **Gate G1 verified through the real OTP flow.** A script used Django's client against the real development database: POST `/accounts/otp/request/`, read the newest code from `demo.dev_inbox`, POST `/accounts/otp/verify/`, then open a role-specific page. Results:
  - admin `09000000000` -> verify 302 to `/`, `/manage/seller-applications/` 200, seller page 404.
  - seller `09000000011` -> verify 302 to `/`, `/sell/products/` 200, admin page 404.
  - buyer `09000000001` -> verify 302 to `/`, `/` 200, admin page 404.
  - **G1: MET for all three roles.**
- **`DEMO_RUNBOOK.md` created.** It contains the exact PowerShell commands for PostgreSQL, migrate, seed, runserver, scheduler, pytest, `manage.py test`, ruff and the psql guard script. Every command was actually run on 2026-11-20 and its real output is pasted under the `verified on 2026-11-20` heading.
- **`scripts/check_db_guards.sql` created.** It prints the `stock_bounds` CHECK, the `one_paid_payment_per_order` partial unique index and all six ledger/audit immutability triggers, then proves in rolled-back transactions that a bad stock update, an `audit_log` UPDATE/DELETE and ledger UPDATEs are rejected.
- **Ruff is now green.** The task added one lint finding; while running ruff I also cleared the 15 pre-existing findings (noqa on Django meta lists, narrower `int()` exception handling, removing a pointless re-raise, typed `IntegrityError` assertions, merged `with` statements, unused variables). No behaviour was intentionally changed.

### Test counts after each step

| Step | `pytest` | `manage.py test` | `ruff check .` |
|---|---|---|---|
| Baseline before this prompt | 30 passed | 30 passed | 15 errors |
| After `seed_demo` + 3 new tests | **33 passed** | **33 passed** | 16 errors (1 new) |
| After lint cleanup | 33 passed | 33 passed | **All checks passed** |
| After runbook / SQL docs | 33 passed | 33 passed | All checks passed |

Both test suites exit 0. The only warning is the expected Pillow decompression-bomb warning from the intentionally huge test image.

### Failed / blocked

- **No pull request or merge happened.** `gh` is still not installed and the repository still has no remote, so this branch cannot be pushed, CI cannot run, and "merge only after CI is green" cannot be satisfied from this machine. **I could not verify GitHub CI.**
- **Phase 3+ work was not started.** The scheduler still runs only its heartbeat; reservation expiry, reconciliation, SLA and auto-complete jobs are **BLOCKED BY Phase 3**, and the runbook says so.

### Still left

- Single smallest action for the user: install and authenticate GitHub CLI, then add the remote and push:
  - `winget install --id GitHub.cli`
  - `gh auth login`
  - create/push the repository and open the PR for `feat/demo-seed-runbook` (it is stacked on the earlier unmerged `feat/repo-hygiene-ci-secrets` branch, so that one needs pushing/merge first or the two can go in one PR).
- After a remote exists: wait for CI, fix any failures, merge only when green.
- Phase 3+ (cart, reservation, payments, ledger, jobs, fulfilment, refunds, wallet/payouts, reports) remains not started. G2/G3/G4 are not met.

---

# Phase 0 and Phase 1 hardening — 2026-11-28

Branch: `feat/phase0-1-hardening`, stacked on `feat/demo-seed-runbook` (`75157c0`).
The prompt did not name a branch, so a new one was created from the current tip.
Every step below is its own commit; nothing from Phase 3 or later was built.

## What was done

**(a) Jalali and currency template filters.** `core/templatetags/persian_tags.py` adds
`jalali` (Gregorian date to Jalali with Latin digits), `toman` and `rials` (integer
Rial to grouped Toman or Rial). They are used in the catalog templates, so no page
prints a raw number or a Gregorian date any more.

**(b) Self-hosted Vazirmatn.** Vazirmatn v33.003 Regular/Medium/Bold `woff2` files
live in `static/fonts/`, are declared with `@font-face` in `static/css/fonts.css`,
and are loaded by `base.html`. The OFL licence is kept in `static/fonts/LICENSE.txt`.
No font is fetched from a third-party CDN.

**(c) Structured logs with request IDs.** `core/middleware.py::RequestIDMiddleware`
gives every request an id (a short, log-safe incoming `X-Request-ID` is reused,
anything else is replaced) and echoes it in the response header.
`core/request_context.py` stores it in a context variable, so it is correct for sync
and async views. Logs are one JSON object per line through
`core/logging_filters.py::JsonFormatter` and always carry `request_id`. Redaction is
unchanged for messages and now also covers exception text, including
`otp`/`code`/`passcode` shapes.

**(d) Lint in CI.** `.github/workflows/ci.yml` now runs `ruff check .` next to
`python manage.py check`.

**(e) Phone-width layout.** `base.html` and the home, search, category, product,
seller and admin tables now use wrapping containers, a responsive card grid, a
scrollable `.table-wrap` around every table, and fluid images. Verified only by
static markers in `catalog/tests.py`; **no real-browser check was possible**
(neither Playwright nor Selenium is installed), so visual correctness at 360 px is
not proven.

**(f) `TEAM.md`.** Filled from names actually found in the repository: only
**Bahar (@Bahar)** appears (author of `Checklist.md`/PRD documents) and the
OpenCode auditing agent. No role assignment exists in the repo, so the three areas
stay `unassigned` rather than inventing owners.

**(g) Scheduler.** `core/management/commands/run_scheduler.py` now declares jobs in
one `JOBS` tuple and registers them through `register_jobs()`. The previous
heartbeat job was removed, because it did nothing and hid the fact that no real job
exists. `JOBS` is empty and the command says so out loud; the five PRD jobs are
BLOCKED BY Phase 3.

**(h) Session revocation.** `POST /accounts/sessions/revoke/` logs a user out of all
devices; `GET /manage/users/` plus `POST /manage/users/<id>/revoke-sessions/` let an
admin force-logout someone. Both delete the server-side sessions (not just the
cookie) and write one `session_revocation` audit row with actor, target, reason and
IP. The admin form rejects an empty reason and changes nothing.

**(i) Audit reason contract.** `core/audit.py::write_audit` now takes an explicit
`requires_reason=True` keyword instead of guessing from words in the action name.
All implemented admin/security call sites pass it: seller approval/rejection,
session revocation, OTP lockout, blocked login, demo seed role grants.

**(j) Auth flow tests.** `accounts/tests_flows.py` covers the real OTP login, session
expiry, logout invalidation, blocked-user login with audit, the per-IP limit, the
resend cooldown, expired OTP, five wrong attempts, identical responses for
registered and unregistered numbers (T-37), and the AC-01 role matrix.

**(k) Docs.** `PRD.md` records that wrong-role requests return **404**, not the 403
written in AC-01, and why (no existence-revealing difference). `Checklist.md` ticks
only what is actually done and marks the rest `BLOCKED BY Phase 3-8`.

## Test counts after each step

| Step | `pytest` | `manage.py test` | `ruff check .` |
|---|---|---|---|
| Baseline on this branch | 33 passed | 33 passed | All checks passed |
| (a) Jalali / currency filters | 35 passed | 35 passed | All checks passed |
| (b) Vazirmatn | 36 passed | 36 passed | All checks passed |
| (c) JSON logs + request IDs | 42 passed | 42 passed | All checks passed |
| (d) ruff in CI | 42 passed | 42 passed | All checks passed |
| (e) phone-width layout | 43 passed | 43 passed | All checks passed |
| (f) `TEAM.md` | 43 passed | 43 passed | All checks passed |
| (g) scheduler registry | 46 passed | 46 passed | All checks passed |
| (h) session revocation | 52 passed | 52 passed | All checks passed |
| (i) explicit audit reason | 56 passed | 56 passed | All checks passed |
| (j) auth flow tests | 70 passed | 70 passed | All checks passed |
| (k) PRD / Checklist notes | 70 passed | 70 passed | All checks passed |

Final run: `pytest` 70 passed, `manage.py test` 70 tests OK (exit 0),
`ruff check .` all checks passed. The only warning is the expected Pillow
decompression-bomb warning from the intentionally huge test image. `pytest` and
`manage.py test` are always run one after the other, because they share the same
`test_dorm_marketplace` database.

## Failed / blocked

- **No PR, no CI, no merge.** This machine has no git remote and no `gh`, so the
  branch cannot be pushed and GitHub CI cannot run. **I could not verify GitHub CI.**
  Nothing was merged.
- **BR-10 end to end is BLOCKED BY Phase 3.** There is no cart or checkout yet, so
  "a seller cannot buy from their own store" is only a unit-tested helper, not a
  proven end-to-end rule.
- **Audit coverage for payouts, refunds, settings and forged callbacks is BLOCKED BY
  Phase 4-8.** Those features do not exist; no placeholder audit rows were written.
- **AC-01 security event is partial.** A plain wrong-role request returns 404 but
  does not yet write a security-event row. This is recorded in `PRD.md` and
  `Checklist.md`, not claimed as done.
- **Real-browser layout check not done.** Only static CSS markers are tested.

## Still left

- Single smallest action for the user: install and authenticate GitHub CLI, add the
  remote, then push the stacked branches in order and open the PR(s):
  `winget install --id GitHub.cli`, `gh auth login`, `git remote add origin <url>`,
  `git push -u origin feat/phase0-1-hardening`.
- After a remote exists: wait for CI, fix failures, merge only when green.
- Phase 3+ (cart, reservation, payments, ledger, jobs, fulfilment, refunds,
  wallet/payouts, reports) remains not started. G2/G3/G4 are not met.

---

# Security, operations, rules page, accessibility and logging audit — 2026-11-30

Branch: `feat/security-ops-a11y`, created from `feat/phase0-1-hardening` (`6542b89`).
The prompt did not name a branch, so a new one was created per `BRANCHING.md`.
Every step below is its own commit. No Phase 3 or later feature was built.

## Done

1. **Production-only transport security (SEC-06).** When `DEBUG` is off,
   `config/settings.py` now turns on `SECURE_SSL_REDIRECT`, one-year HSTS
   (`SECURE_HSTS_SECONDS = 31536000`, including subdomains and preload) and keeps
   the existing secure session/CSRF cookies. In development all of them stay off
   so plain `runserver` still works. `core/tests_security.py` re-reads the settings
   module in a subprocess for both values and checks every switch.
2. **Live-mode startup guard (architecture §11.3).** `core/startup.py` refuses to
   start when `PAYMENT_MODE=live` and any of these is present: the default or an
   empty `SECRET_KEY`, `DEV_INBOX_ENABLED`, `MOCK_PAYMENT_GATEWAY_ENABLED`, or a
   `DEMO_*` timer override. An unknown `PAYMENT_MODE` is also refused.
   `core/apps.py::ready` runs the guard for every entry point. `config/urls.py`
   now registers the Dev Inbox only when `DEV_INBOX_ENABLED` is on (default: mock
   only). I ran `manage.py check` for real: live + default key + Dev Inbox gave
   exit 1 with the guard message; a safe live configuration gave exit 0.
   `core/tests_startup.py` covers each case.
3. **Windows backup and restore (NFR-07).** Added `scripts/_db_common.ps1`,
   `scripts/backup_db.ps1`, `scripts/restore_db.ps1` and
   `scripts/test_restore.ps1`. They read `.env`, pass the password only through
   `PGPASSWORD`, never print it, refuse to restore over the configured database
   without `-Force`, and validate the target database name. `backups/` is now
   gitignored. **I actually ran `scripts/test_restore.ps1`:**
   `PASS: backup -> restore -> verify (39 tables, 8 system_setting rows).`
   It then dropped the scratch database and removed the dump.
4. **Static Persian rules page (PRV-06).** `/rules/` renders `templates/rules.html`
   with a plain-language data-collection notice, who can see what, the
   cancellation/refund table, delivery rules, retention and security notes. The
   footer in `templates/base.html` links to it. `core/tests_rules.py` checks the
   public page and the footer link.
5. **Accessibility pass (NFR-08, partial).** Fixed the cheap items: skip link and
   `main` target, visible `:focus-visible` outline, link colour with better
   contrast, labels for the hand-written search/OTP/quantity/image inputs,
   `autocomplete`/`inputmode` hints, `role="status"`/`aria-live` messages,
   `role="alert"` errors, `alt` text on seller image previews, and `scope="col"`
   table headers. `core/tests_accessibility.py` checks these markers. **What is
   still not done is listed under "Still left".**
6. **Logging audit (NFR-06).** I read every `logger.*`/`logging.*` call in project
   code. Most log only IDs, action names or masked values. Two calls could include
   a raw database exception: `accounts/otp.py` when writing the Dev Inbox, and
   `accounts/views.py` when OTP creation fails. A PostgreSQL error can include the
   failing row (full phone and OTP) in its `DETAIL` text, so both now log only the
   masked phone and `type(exc).__name__`. `core/tests_logging.py` forces a failure
   whose text contains `09123456789` and `654321` and asserts neither reaches the
   log.
7. **Dead code (AUDIT LOW #9 and #10).** I confirmed with searches that nothing
   referenced `CSRFMiddlewareFix` (not in `MIDDLEWARE`), the root
   `templates/home.html`, or `core/views.py::home` (the only thing that rendered
   that template). Removed all three. The stock-floor concurrency test was **not**
   added: see "Failed / blocked".

## Test counts after each step

| Step | `pytest` | `manage.py test` | `ruff check .` |
|---|---|---|---|
| Baseline before this prompt | 70 passed | 70 passed | All checks passed |
| 1. HTTPS/HSTS/secure cookies | **72 passed** | 72 passed | All checks passed |
| 2. live-mode startup guard | **82 passed** | 82 passed | All checks passed |
| 3. backup/restore scripts + real restore | 82 passed | 82 passed | All checks passed |
| 4. Persian rules page | **84 passed** | 84 passed | All checks passed |
| 5. accessibility pass | **89 passed** | 89 passed | All checks passed |
| 6. logging audit/fix | **91 passed** | 91 passed | All checks passed |
| 7. dead code removal | 91 passed | 91 passed | All checks passed |

Both suites exit 0. The only warning is the expected Pillow decompression-bomb
warning from the intentionally huge test image. The actual restore run is separate
from these counts and passed as shown above.

Final re-verification after the docs edits: `pytest` 91 passed, then
`manage.py test` 91 passed, then `pytest` again 91 passed, all exit 0. One earlier
`pytest` run reported 91 setup errors while `manage.py test` passed; rerunning
`pytest` alone and then in both orders was clean every time. Both runners share
the `test_dorm_marketplace` database, so the likely cause was stale test-database
state from overlapping runs, not a code defect. I did not reproduce it again.

## Failed / blocked

- **No PR, no CI, no merge.** This machine still has no git remote and no `gh`, so
  the branch cannot be pushed and GitHub CI cannot run. **I could not verify GitHub
  CI.** Nothing was merged.
- **Callback rate limiting is BLOCKED BY Phase 4** — there is no callback endpoint.
- **SEC-11 alerts are BLOCKED BY Phase 4-8** — no payments, IBAN changes or refunds
  exist to alert on.
- **PRV-02 is BLOCKED BY Phase 6** (no orders/delivery info) and **PRV-04 is BLOCKED
  BY Phase 9** (no seller reports).
- **The stock-floor concurrency test is BLOCKED BY Phase 3.** There is no
  cart/reservation code, so there is no real race to test; a test now would be
  invented and unreliable. T-02 stays unticked.
- **Real-browser accessibility is not verified.** No Playwright, Selenium, screen
  reader or contrast tool is installed, so I could only add and test static
  markers. I could not verify keyboard order, focus management or measured
  contrast in Chrome/Safari/Firefox.
- **Checkout and payment-result accessibility is BLOCKED BY Phase 3/4** because
  those pages do not exist.
- **The restore test is local evidence only.** CI is Ubuntu and does not run the
  PowerShell scripts, so GitHub CI will not exercise backup/restore yet.

## Still left

- Single smallest action for the user: install and authenticate GitHub CLI, add
  the remote, push this branch and open the PR; merge only when CI is green:
  `winget install --id GitHub.cli`, `gh auth login`,
  `git remote add origin <url>`, `git push -u origin feat/security-ops-a11y`.
- Optional follow-up: add a CI job that runs a pg_dump/pg_restore round trip (Linux
  `bash` equivalent, or a Windows runner for these PowerShell scripts).
- Accessibility follow-up: keyboard-only walkthrough, screen-reader smoke test,
  axe/Lighthouse contrast scan, table captions, and `aria-describedby` on every
  form error.
- Phase 3+ (cart, reservation, payments, ledger, jobs, fulfilment, refunds,
  wallet/payouts, reports) remains not started. G2/G3/G4 are not met.

## UX usability fixes — Phase A (2026-12-24, branch `feat/ux-fixes`)

- Persian categories: data migration `catalog/0002_persian_categories.py` renames only the four old English seed names (`Cosmetics`, `Food`, `Clothing`, `Handmade` → `آرایشی و بهداشتی`, `خوراکی و شیرینی`, `پوشاک`, `صنایع دستی`); no rows created by the migration. `seed_demo` now seeds those four plus `سایر` (sort 50); seller application description is labelled optional with a hint for «سایر» and may stay blank.
- Single «خروج» POST button in the header; «خروج از همه دستگاه‌ها» moved to My account under «امنیت» (`#account-security`).
- CSS hierarchy: filled orange primary (`button[type=submit]`, `.btn-primary`), outlined secondary (`.btn-secondary`), quiet text actions (`.btn-quiet`), plain nav links with hover/current underline and neutral category chips (no permanently selected pills/rotation).
- Room pop-up: shown only to sellers with no recorded choice; added «دیگه نشون نده» (`action=dismiss`), still default anonymous on close/Escape, persists `room_consent_prompted=True`. Root cause of reappearing pop-up: every GET under `/sell/` re-evaluated `store.room_consent_prompted` and there was no explicit server-side “don’t show again” choice/state; any path that did not commit that flag (including a dismissed/no-store session or a store created outside the modal) re-rendered the modal. Now every close/dismiss/anonymous path commits the prompt state (and the no-store session choice is consumed on store creation).
- Tests: new `core/tests_ux_phase_a.py` (5 tests); legitimate seed-count expectations updated 4→5 categories in `core/tests_seed.py`, `core/tests_demo_hardening.py`, `core/tests_demo_reset.py`, `core/tests_demo_walkthrough.py`; `scripts/sandbox_smoke.py` uses `صنایع دستی`.
- Five checks (sequential, 2026-12-24, final tree of Phase A): `pytest -q -s` → **513 passed, 1 warning, 494 subtests passed in 201.06s**; `manage.py test` → **Ran 513 tests in 186.428s, OK** (`T-02 100/100`, `AC-03 20/20`, cold start total 36.66s); `ruff check .` → **All checks passed!**; `manage.py check` → **System check identified no issues (0 silenced).**; `makemigrations --check --dry-run` → **No changes detected**.

## UX usability fixes — Phase B (2026-12-24, branch `feat/ux-fixes`)

- Simplified header: logo, search, category chips, bell, cart (only for buyer/seller roles) and one keyboard-accessible `<details class="account-menu">` dropdown with role-aware links. Plain nav pills/underline, no third logout-all form.
- Account menu: حساب کاربری من, سفارش‌های من (buyers), پنل فروشنده / سفارش‌های فروش / محصولات من / فروشگاه من / کیف پول (sellers), status of application («وضعیت درخواست من») instead of «شروع فروشندگی» when an application exists, «شروع فروشندگی» only when none, gone when approved; admin: پنل مدیریت, درخواست‌های فروشندگی, صف پرداخت‌ها, سفارش‌ها و پرداخت‌ها, داشبورد مالی, تاریخچهٔ حسابرسی, کنترل‌های نمایش (mock); خروج form.
- New `/sell/` seller panel (`seller_panel`) with tiles: سفارش‌های جدید (count of paid awaiting_seller orders), محصولات من (count), فروشگاه من, کیف پول (available balance), تاریخچه فروش; prominent «افزودن محصول».
- Seller products list rebuilt: cover thumbnail, name/category, price, sellable stock, active/inactive status, last edit, edit link, prominent «افزودن محصول»; uses `decorate_product_list`.
- New `/manage/` admin panel (`admin_panel`): «کارهای امروز» todo block with live counts and links (pending applications, pending payout details, open payouts, failed refunds, unknown payments, orders awaiting seller) plus tiles for all admin pages.
- B4 visibility audit in `core/tests_ux_phase_b.py`: for anonymous, buyer, seller and admin, every header/account-menu href and every role-panel link is requested and must return 200, and expected named URLs must appear. Fixed orphan: cart link hidden for admin-only users (cart views require buyer/seller). Deliberate exclusions listed in test docstring: POST logout form action, admin mutation endpoints (`.../approve/` etc.), data links (products/categories), and fragment anchors.
- Tests: new `core/tests_ux_phase_b.py` (9 tests). Five checks: `pytest -q` → **522 passed, 1 warning, 494 subtests passed in 177.79s**; `manage.py test --noinput` → **Ran 522 tests in 150.019s, OK** (T-02 100/100, AC-03 20/20, cold start total 28.46s); `ruff check .` → **All checks passed!**; `manage.py check` → **System check identified no issues (0 silenced).**; `makemigrations --check --dry-run` → **No changes detected**.

## UX usability fixes — Phase C (2026-12-24, branch `feat/ux-fixes`)

- Image cap raised from 3 to 5: `MAX_PRODUCT_IMAGES = 5` in `catalog/views.py`, `schema.sql` CHECK updated, and `catalog/migrations/0003_five_product_images.py` replaces `product_image_sort_order_check` with `BETWEEN 1 AND 5` (reverse is a no-op so existing photos are never deleted).
- Product create form (`/sell/products/new/`) now accepts multipart images (optional, multiple, max 5) and saves them in order after validation; every file is validated/re-encoded before the product is created, and a 6th/oversized batch rejects the whole form before any row is created. Edit page accepts multiple uploads into remaining free slots.
- Edit page image manager: numbered previews, first image marked «کاور», «بالا»/«پایین» move buttons (`seller_product_image_move`), «حذف» button (`seller_product_image_delete`); deleting closes sort-order gaps; front-end card/search/home cover remains the lowest `sort_order` (first image). All actions are POST+CSRF, seller-store scoped, and write audit rows (`product_image.deleted`, `product_image.reordered`).
- Product detail slideshow (no external libraries): main slide + thumbnails, prev/next buttons, ArrowLeft/ArrowRight keyboard, single-finger touch swipe in `static/js/site.js`; placeholder «هنوز تصویری برای این محصول ثبت نشده است.» with basket icon when no image.
- `seed_demo` (mock mode only, still idempotent) now generates one fake 480×360 Pillow card image per demo product (coloured background, border, product name when the font renders it, otherwise `Demo product #id`), stored via `save_private_image` and audited as `demo_seed.product_image_created`; existing product images are left untouched on re-run; expected 8 demo images after seed.
- Legitimate test updates: `catalog/tests.py::ImageTests::test_fourth_image_refused` → `test_sixth_image_refused` (3→5 cap); `BrowsingTests::test_phone_layout_markers` expects `class="product-images product-gallery"` because Phase C adds the slideshow class to the same hook. New `core/tests_ux_phase_c.py` (6 tests).
- Five checks (sequential, 2026-12-24, final tree of Phase C): `pytest -q -s` → **528 passed, 1 warning, 494 subtests passed in 199.58s** (exit 0); `manage.py test --noinput` → **Ran 528 tests in 216.218s, OK** (T-02 100/100, AC-03 20/20, cold start total 42.64s); `ruff check .` → **All checks passed!**; `manage.py check` → **System check identified no issues (0 silenced).**; `makemigrations --check --dry-run` → **No changes detected**.

## UX usability fixes — Phase D (2026-12-24, branch `feat/ux-fixes`)

- Admin notifications via the existing `notify` (idempotent per event per active admin, `admin:<event_key>`, never raises): `notify_admins` + `active_admin_ids` in `core/notifications.py`. Five new light-tone Persian texts and links in `core/notification_messages.py` (no phone, amount, IBAN, legal name, room or raw payment authority): `admin_seller_application_submitted` → `/manage/seller-applications/`, `admin_payout_details_submitted` and `admin_payout_requested` → `/manage/payouts/`, `admin_refund_failed` → `/manage/refunds/`, `admin_unknown_payment` → `/manage/orders/`. Hooks: seller application submit/reapply (`catalog/services.py`), payout details submit and payout request (`wallet/services.py`), refund failed (`refunds/services.py`), unknown payment callback (`payments/views.py`; event key uses a truncated SHA-256 of the authority, never the raw value).
- Optional validated Telegram ID: `User.telegram_id` (`max_length=64`, `blank=True`, default `''`), `schema.sql` column, and unmanaged-style `core/migrations/0008_user_telegram_id.py` (`SeparateDatabaseAndState` + `ALTER TABLE app_user ADD COLUMN IF NOT EXISTS telegram_id text NOT NULL DEFAULT ''`). `TelegramIdForm` accepts empty, `@username` (5–32 chars, letter first, letters/digits/underscore) or numeric ID (5–15 digits), normalizes to canonical `@username`, and shows a Persian error otherwise. My account has a separate form (`form_type=telegram`) so the existing display-name POST stays valid, audits `profile.telegram_id_updated` (no value stored in audit), and can clear it. Privacy sentence appears next to the field and on `/rules/`.
- New admin-only `/manage/users/<id>/` (`accounts/views.py::admin_user_detail`, `accounts/templates/accounts/admin_user_detail.html`) shows phone, Telegram ID, roles, account status, membership date, store/application status and recent orders; every open writes `admin.user_contact_viewed` Audit Log row with section names only (no phone/Telegram values). Admin user list links to it.
- Tests: new `core/tests_ux_phase_d.py` (9 tests: five notification events + idempotency/active-admin-only/no-sensitive-data, Telegram save/validate/clear/audit, buyer/seller isolation for phone and Telegram across account/product/home/rules, admin detail + audit, rules privacy sentence). PRD dated divergence entry added. No existing tests needed changes.
- Five checks (sequential, 2026-12-24, final tree of Phase D): `pytest -q -s` → **537 passed, 1 warning, 494 subtests passed in 174.12s** (exit 0); `manage.py test --noinput` → **Ran 537 tests in 174.510s, OK** (T-02 100/100, AC-03 20/20, cold start total 35.49s); `ruff check .` → **All checks passed!**; `manage.py check` → **System check identified no issues (0 silenced).**; `makemigrations --check --dry-run` → **No changes detected**.

## UX usability fixes — Phase E (2026-12-24, branch `feat/ux-fixes`)

- Order detail progress and guidance: `orders/views.py` adds `_order_progress`, `_order_guidance` and `_order_status_alert` (presentation only; no state logic changed). Buyer order detail and each seller order card show the five steps (پرداخت، در انتظار فروشنده، پذیرفته‌شده، آمادهٔ تحویل، تکمیل‌شده) with one highlighted current step (`aria-current="step"`), the «حالا چه کار کنم؟» text for each status/viewer, and clear styled cancelled/rejected/refund alerts. `_decorate_order` also computes pending-payment remaining time.
- Countdowns: seller SLA deadline and pending-payment expiry render a server fallback plus `<span data-countdown data-deadline="...">`; `static/js/site.js` updates every second using the real deadline (`(مهلت تمام شده)` at zero). Removed the old seller-only inline countdown script.
- Colored status labels: `.status-badge` with distinct classes/style for order and payment statuses in buyer orders list, seller orders and sales history; CSS added for progress steps, alerts, filter row and pagination.
- Seller «تاریخچه فروش»: new seller-only `/sell/sales/` (`seller_sales_history`, `templates/orders/seller_sales_history.html`), linked from seller panel, seller wallet (old `#sales-history` anchor kept), account menu and the wallet history section. Lists only `seller_orders(request.user.id)` (query/header `seller_id` ignored), with Jalali date, product names × quantities, buyer display name only (no phone/Telegram/note), amount, commission, net, status badge, status filter (invalid values ignored), 20-per-page pagination preserving the filter. No other seller's order, buyer, or store appears.
- Honest wording: home hero pill now «پرداخت آزمایشی با درگاه نمایشی (بدون پول واقعی)»; checkout button «پرداخت آزمایشی» plus mock/no-real-money note; `/rules/` explains mock payment/refund/payout, removes stale “not active” text, changes OTP wording to hashed password, and states seller report shows display name only.
- Tests: new `core/tests_ux_phase_e.py` (7 tests: progress/guidance/countdown/colored list across statuses, pending expiry countdown, cancelled/rejected/refund alerts, seller cards, sales history fields/filter/isolation, pagination with preserved filter, honest wording). First full pytest had one failure in `refunds/tests_flow.py` because the ready-order guidance used «هماهنگ» (the test asserts that word only appears for the post-accept cancellation-to-seller instruction); fixed the new wording to «طبق اطلاعات تحویل کالا را دریافت کنید» without changing the test, then all suites passed.
- Five checks (sequential, 2026-12-24, final tree of Phase E): `pytest -q -s` → **544 passed, 1 warning, 494 subtests passed in 169.36s** (exit 0); `manage.py test --noinput` → **Ran 544 tests in 180.526s, OK** (T-02 100/100, AC-03 20/20, cold start total 33.47s); `ruff check .` → **All checks passed!**; `manage.py check` → **System check identified no issues (0 silenced).**; `makemigrations --check --dry-run` → **No changes detected**.

### Phase E browser verification, fixes and final checks (2026-12-24)

- Added a real-Chrome Playwright test in `core/browser_checks.py` (`test_ux_fixes_header_panels_slideshow_order_progress_and_sales`) covering buyer/seller/admin account menus, `/sell/` and `/manage/`, the 3-image slideshow (next button, thumbnails, ArrowLeft), buyer order progress with live ticking countdown, seller order-card progress/guidance, and `/sell/sales/` at 1280×800 and 390×844 with overflow and console-error assertions. Screenshots were written to `docs/design/screens/` (`desktop-`/`phone-` × `account-menu-buyer`, `account-menu-seller`, `account-menu-admin`, `seller-panel`, `admin-panel`, `product-slideshow`, `buyer-order-progress`, `seller-order-progress`, `sales-history`, plus refreshed existing home/more/login/account/notifications/room-popup shots).
- Fix loop 1 (real defect): clicking the slideshow next arrow failed in Chrome because the arrow's `:active` state inherited the global `button:active { transform: translate(2px, 2px); }`, which replaced its `translateY(-50%)` centering and moved it ~19px mid-click so mouseup landed on the image. Added `.slide-nav:active { transform: translateY(-50%) translate(2px, 2px); }` in `static/css/theme.css`; the real click now advances the slide.
- Fix loop 2 (real defect + test expectation): existing browser layout/accessibility tests saw closed account-dropdown links as covered/unnamed because Chrome retains layout boxes for `<details>` content. Added `.account-menu:not([open]) > .account-menu-panel { display: none; }` and made the keyboard accessibility scan skip non-rendered controls (hidden dropdown links are not in the accessibility tree); the new UX test opens the menu and checks visible links/box. No accessibility assertion was weakened for visible controls.
- Fix loop 3 (test flake): full pytest failed once in `accounts/tests_profile.py::ProfileIsolationTests::test_seller_sees_persisted_store_payout_masked_and_no_dorm` because the random CSRF hidden token happened to contain `D1` (the private dorm marker). The test now strips only `csrfmiddlewaretoken` hidden values before privacy assertions; targeted rerun passed 5/5 and full suite passed.
- `scripts/sandbox_smoke.py` extended with slideshow hook, seller progress/countdown before accept, completed/rejected buyer progress/alert, `/sell/` and `/manage/` panels, `/sell/sales/` isolation/no buyer phone and honest home/rules wording; run printed `SANDBOX SMOKE: PASS` (scratch DB created and dropped; normal DB untouched).
- Docs/report updated: `PRD.md` (dated Phase E divergence), `Checklist.md`, `AUDIT.md`, `PROGRESS.md`, `SANDBOX_WALKTHROUGH.md`, `scripts/sandbox_smoke.py`.
- Final checks on the committed-ready tree (sequential, 2026-12-24):
  - `pytest -q -s` → **544 passed, 1 warning, 494 subtests passed in 194.48s** (exit 0; warning is Pillow `DecompressionBombWarning` in `catalog/tests.py::ImageTests::test_reject_bad_images`).
  - `manage.py test --noinput` → **Ran 544 tests in 184.037s, OK**; T-02 result 100/100, AC-03 result 20/20, cold start total 31.56s (exit 0).
  - `ruff check .` → **All checks passed!**
  - `manage.py check` → **System check identified no issues (0 silenced).**
  - `manage.py makemigrations --check --dry-run` → **No changes detected**.
  - `pytest -q -s core/browser_checks.py` → **7 passed in 114.49s**.
  - `scripts/sandbox_smoke.py` → **`SANDBOX SMOKE: PASS`**.
