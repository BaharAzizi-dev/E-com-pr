# Demo Runbook

All commands are PowerShell and run from the repository root (`G:\E-com pr`).
The demo runs with **`PAYMENT_MODE=mock`**. The seed, mock gateway, Dev Inbox and
Demo Controls exist only in mock mode; `seed_demo` refuses any other mode and
every mock/demo URL returns 404 in live mode.

> **Status updated 2026-12-22:** OD-01 was reversed by user request, so login is
> now **phone + self-created password** instead of OTP-from-Dev-Inbox (the old
> flow was replaced; optional mock-only OTP phone verification remains for the
> signed-in user's own phone). Seeded mock accounts share the obviously fake
> password **`DemoPass-2026!`** (hash stored only; the seed refuses live mode).
> Final five checks on 2026-12-22: `pytest` **475 passed, 494 subtests passed in
> 172.05s**; `manage.py test` **475 OK in 222.091s**, T-02 **100/100**, AC-03
> **20/20**; browser checks **5 passed in 53.77s**; `scripts/sandbox_smoke.py`
> **PASS**. Earlier status
> verified 2026-12-19 on Python 3.13.5, Django 6.1.3, PostgreSQL 18.6. The
> manual G4 end-to-end rehearsal is still recorded on `REHEARSAL_SHEET.md` and
> G4 remains unticked until a person actually performs it.

## What is real and what is simulated

| Part | Status |
|---|---|
| Phone + password auth: salted Django hashes, Persian validators, lockout after 5 wrong passwords, rate limits, change-password, admin-issued one-time reset, sessions, roles, CSRF | **Real** application/DB logic |
| Optional phone-verification OTP: hashing, 2-minute expiry, 5-attempt lock, resend cooldown, mock-only, own phone only | **Real** application/DB logic (never used to log in) |
| OTP delivery | **Simulated:** codes are shown in the mock-only `/dev/inbox/` page; no SMS provider is connected |
| Catalog, seller onboarding/approval, cart, stock reservation and atomic stock checks | **Real** |
| Checkout, payment state machine, idempotency, callback endpoint and server-to-server verify/inquire/refund logic | **Real** server logic |
| Payment gateway | **Simulated mock provider** (`mock_gateway.mock_transaction`, in-process adapter). No card data is ever collected or stored. There is **no live provider adapter**; in `PAYMENT_MODE=live` payments safely refuse until one is implemented |
| Orders, fulfilment, SLA, auto-complete, cancellation, refunds | **Real** state machine and services |
| Double-entry ledger, ledger-derived wallet/report figures, append-only triggers | **Real** PostgreSQL data and triggers; no hand-edited balances |
| Payout request/approval/rejection/paid/failed bookkeeping | **Real** app and ledger logic |
| Bank transfer for a payout | **Simulated/manual external step:** the admin records a bank reference. In mock mode a blank reference generates `DEMO-<id>`; live mode requires a real reference and hides the simulated label |
| Demo timers | Shortened in mock mode (3/5/5 minutes by default) via mock-only settings; live defaults are 15 min / 12 h / 48 h |
| Reports, Audit Log search, Demo Controls, one-click reset | **Real**, backed by the database; Demo Controls and reset exist only in mock mode for admins |

Deliberately **not built** (do not claim or demo them): P1 items — CSV export
(F-27), notifications, disputes, settings UI, buyer transaction-history page,
data-health page, admin adjustment UI/BR-36, S7/S8/S9/S11 gateway scenarios;
and a real live payment adapter. Phase 10 automated hardening and live-mode
safety are tested (but the manual rehearsal itself is still open — use
`REHEARSAL_SHEET.md`).

---

## 1. Check PostgreSQL

```powershell
Get-Service | Where-Object { $_.Name -like 'postgresql*' } | Select-Object Name,Status
psql --version
```

```text
Name               Status
----               ------
postgresql-x64-18 Running

psql (PostgreSQL) 18.6
```

Load the password from `.env` without printing it, then check the connection:

```powershell
$env:PGPASSWORD = ((Get-Content .env | Where-Object { $_ -match '^DB_PASSWORD=' }) -replace '^DB_PASSWORD=', '')
psql -h localhost -p 5432 -U postgres -d dorm_marketplace -c "SELECT current_database() AS database, current_user AS db_user, current_setting('server_version') AS pg_version;"
Remove-Item Env:\PGPASSWORD
```

Use the `DB_NAME`/`DB_USER`/`DB_HOST`/`DB_PORT` values from your own `.env` if
they differ. Never print or commit the password.

## 2. Configure `.env` (mock mode and payout encryption key)

The gitignored `.env` must contain at least:

```text
PAYMENT_MODE=mock
DEV_INBOX_ENABLED=true
PAYOUT_ENCRYPTION_KEY=<generated Fernet key>
```

Generate a local Fernet key (do **not** reuse it anywhere real and never commit
it):

```powershell
.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Copy that value into `.env` as `PAYOUT_ENCRYPTION_KEY=...`.

- If the key is missing or invalid, `manage.py check` reports `core.W001`,
  startup logs a key-free warning, the seller/admin payout pages show a clear
  safe message, and payout details **cannot be saved or decrypted**. The app does
  not 500 and never logs/prints the key or plaintext details.
- Payout national ID and IBAN are encrypted at rest with Fernet; pages and Audit
  Log show only masked values. Use **fake demo details only**, never a real
  person's national ID or IBAN.
- Optional demo timer environment variables (`DEMO_RESERVATION_TTL_MIN`,
  `DEMO_SELLER_SLA_MIN`, `DEMO_AUTO_COMPLETE_MIN`) and `MOCK_REFUND_MODE` take
  precedence over values stored from Demo Controls. Leave them unset during the
  demo if you want to change values from the Demo Controls page. `core/startup.py`
  refuses demo timer env vars and `MOCK_REFUND_MODE` when `PAYMENT_MODE=live`,
  and live-mode pages never read `demo.setting` rows.

If `.env` currently comes from the older example, also check that
`PAYMENT_MODE=mock` and `DEV_INBOX_ENABLED=true`. `manage.py check` is expected to
print the deliberate `core.W001` warning until a valid payout key is configured;
that is the only expected check message.

## 3. Apply migrations

```powershell
.venv\Scripts\python.exe manage.py migrate --noinput
```

An already up-to-date database prints `No migrations to apply.`

## 4. Seed the demo data

```powershell
.venv\Scripts\python.exe manage.py seed_demo
```

On a **fresh** database the summary reports:

```text
Demo seed complete (PAYMENT_MODE=mock).
  users=8 categories=4 seller_profiles=3 stores=2 products=8
```

The first run creates the 8 users, 4 categories, 3 seller profiles (two approved
stores + one pending), 8 products (including `Last Item Demo` with stock 1, one
stock-0 product and one inactive product), 5 default `demo.setting` rows, and
**one real completed demo order** (`demo_wallet_order=1`). That order runs through
the real cart, checkout, mock payment S1, callback verification, seller
acceptance/ready and buyer completion, so seller `09000000011` (Glow Room) has a
ledger-derived available balance above 500,000 rials. No ledger row or balance is
hand-inserted, and no payout details are seeded.

A second run is idempotent and leaves the wallet alone:

```powershell
.venv\Scripts\python.exe manage.py seed_demo
```

It reports `created this run: none` and `demo_wallet=1`; it does not move money,
change stock, or overwrite existing `demo.setting` choices.

Demo accounts and how to log in (phone + password; OD-01 reversed 2026-12-22):

```text
Log in at http://127.0.0.1:8000/accounts/login/ with the seeded fake phone and
the mock-mode demo password DemoPass-2026! (hash stored only; seed refuses live):
  1. GET  http://127.0.0.1:8000/accounts/login/  -> phone + password -> submit
  2. New account: GET /accounts/signup/ (phone + password + confirmation); a
     new account is a buyer and redirects to /accounts/login/.
  3. Change password: /accounts/password/change/ (other sessions are revoked).
  4. Forgot password: an admin opens /manage/users/, enters a reason and issues
     a one-time reset link; works in all modes and needs no SMS.

  ADMIN  : 09000000000 (second admin: 09000000009)
           after login: /manage/seller-applications/
  SELLER : 09000000011 (Glow Room) or 09000000012 (Midnight Bites)
           after login: /sell/products/
  BUYER  : 09000000001, 09000000002 or 09000000003
           after login: /
  PENDING: 09000000013 is left pending for the admin approval demo.
```

Password rules are real: salted Django hashes only (never logged, audited or
rendered), minimum 8 characters, not all digits, not a common password and not
equal to the phone, with Persian errors next to the field. Login is rate-limited
per IP and per phone and locks out after 5 wrong passwords in 15 minutes; unknown
phone and wrong password show the same error; repeated signup for an existing
phone returns the same generic message and never overwrites its password. The
optional OTP flow at `/accounts/otp/request/` only verifies the signed-in user's
own phone in mock mode via `/dev/inbox/`; it never creates an account or signs
anyone in, and is 404 in live mode. The session is a normal Django session cookie.

## 5. Run the web server and scheduler

Terminal 1 (blocks until `Ctrl+C`):

```powershell
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Terminal 2 (optional; also blocks): the scheduler now runs the **five real jobs**:

```powershell
.venv\Scripts\python.exe manage.py run_scheduler
```

Expected start line:

```text
Scheduler started with 5 job(s): expire_reservations, reconcile_payments, enforce_seller_sla, auto_complete_orders, poll_refunds
```

Intervals are the PRD live/demo values: `expire_reservations` 60 s live / 15 s
mock, `reconcile_payments` 300 s / 30 s, `enforce_seller_sla` 60 s / 15 s,
`auto_complete_orders` 60 s / 15 s, `poll_refunds` 60 s / 15 s. `Ctrl+C` stops it
and prints `Scheduler stopped.` You can demonstrate job execution without waiting
using **Run jobs now** in Demo Controls (same five functions).

## 6. Run the checks

Run sequentially (they share the PostgreSQL test database):

```powershell
.venv\Scripts\python.exe -m pytest -q -s
.venv\Scripts\python.exe manage.py test
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

Both test runners collect the same suite; see the top of `PROGRESS.md` for the
latest counts. `pytest` reports one expected Pillow `DecompressionBombWarning`
from the deliberate bad-image upload test. `manage.py check` exits 0 with only
the intentional `core.W001` missing-key warning when `PAYOUT_ENCRYPTION_KEY` is
not configured. `makemigrations --check --dry-run` prints `No changes detected`.

## 7. Inspect the database guards

```powershell
$env:PGPASSWORD = ((Get-Content .env | Where-Object { $_ -match '^DB_PASSWORD=' }) -replace '^DB_PASSWORD=', '')
psql -h localhost -p 5432 -U postgres -d dorm_marketplace -v ON_ERROR_STOP=1 -f scripts\check_db_guards.sql
Remove-Item Env:\PGPASSWORD
```

The script reads guard definitions and runs every live check inside a
transaction that is rolled back. It shows:

- `stock_bounds` — `CHECK (stock_reserved >= 0 AND stock_reserved <= stock_on_hand)`;
- `one_paid_payment_per_order` — partial unique index allowing at most one
  `paid` payment per order;
- the six append-only triggers on `audit_log`, `ledger_transaction` and
  `ledger_entry`: UPDATE/DELETE rejected by the row triggers and TRUNCATE
  rejected by the statement triggers;
- live checks proving `stock_bounds`, `audit_log` UPDATE/DELETE and
  `ledger_transaction`/`ledger_entry` UPDATE are blocked.

The schema also has constraint triggers that refuse to commit an unbalanced
ledger transaction or a ledger transaction without entries. The reset path never
drops or redefines any trigger/constraint and never uses
`TRUNCATE ... CASCADE`; it only toggles USER triggers on the three append-only
tables inside the single mock-only reset transaction and re-enables them
immediately (see section 9).

---

## 8. Demo walkthrough (mock mode)

Use fake data only. Open `http://127.0.0.1:8000/`. The UI is Persian/RTL with
Jalali dates and toman formatting. The nav bar shows role links; admins in mock
mode also get **کنترل‌های نمایش** (Demo Controls).

### 8.1 Password login and seller approval (if desired first)

1. `/accounts/login/` → enter `09000000000` (admin) and `DemoPass-2026!` → submit.
2. Open `/manage/seller-applications/` → pending seller `09000000013`; enter a
   mandatory reason and approve (or reject). Approval is audited.
3. Log out from the nav bar. Repeat phone + password login for a buyer
   `09000000001` or a seller `09000000011` when needed. Forgot password uses the
   admin-issued one-time link at `/manage/users/` (no SMS).

### 8.2 S1 success: cart → checkout → mock payment → fulfilment → ledger

1. Log in as buyer `09000000001`.
2. Browse home/search/category; open a product (e.g. a Glow Room product with
   stock, or `Last Item Demo` with stock 1). Choose quantity and **افزودن به سبد
   خرید** (adding to the cart does not reserve stock yet).
3. Open **سبد خرید** (`/cart/`) → **ادامه به پرداخت** (`/checkout/`). Review the
   price split and rules → **پرداخت**. Checkout creates the order and reservation
   atomically and redirects to the mock gateway pay page.
4. On `/mock-gateway/pay/<authority>/` there are only scenario buttons — **no card
   fields**. Click the default scenario button (`اجرای سناریوی پیش‌فرض (S1)`) or
   **پرداخت موفق (S1)**. The gateway redirects to the real callback
   (`/payment/callback/`); the app verifies server-to-server and shows **نتیجه
   پرداخت**: `پرداخت با موفقیت انجام شد.` The order is now `awaiting_seller` /
   `paid` / `held`; a balanced `payment_paid` ledger transaction and reservation
   commit were posted.
5. Log in as seller `09000000011` → **سفارش‌های فروش** (`/sell/orders/`) → open
   the order: **پذیرش سفارش**; then **آمادهٔ تحویل شد**. (Or reject with a
   mandatory reason to exercise refunds; see 8.6.)
6. Log in as the buyer → **سفارش‌های من** → order detail. After seller acceptance
   the delivery instructions/contact appear; after `ready_for_handover` the
   **سفارش را دریافت کردم** button appears. Click it → order `completed`;
   settlement becomes `credited`; the ledger posts the seller pending credit and
   platform commission.
7. Seller **کیف پول** (`/sell/wallet/`) now shows the completed order in the
   sales report (buyer **display name only**, never phone) and ledger-derived
   balances. Buyer order detail shows the full status timeline.

Notes: a declined S2 payment leaves the order pending and shows **تلاش مجدد
پرداخت** on the result page; retry starts a fresh payment session for the same
reservation (until TTL). S3 cancels the gateway attempt; S4 closes the window
without paying (reconciliation marks it `abandoned`/failed after 5 minutes and the
reservation TTL job releases stock). S6 duplicate callback is described below.

### 8.3 S5 lost callback + Run jobs now

1. Start a checkout and on the mock pay page choose **پرداخت موفق بدون اطلاع به
   فروشگاه (S5)**. The gateway marks the transaction paid but sends **no callback**
   and does not redirect; the shop honestly still has `initiated` /
   `pending_payment` and a reservation.
2. The reconciliation job deliberately only picks payments older than 5 minutes
   (`payment_reconcile_after_minutes`, default 5). Wait more than 5 minutes after
   creating the payment, then log in as admin and click **همین حالا کارها را اجرا
   کن (Run jobs now)** on `/demo/controls/` (or let the scheduler’s 30-second
   `reconcile_payments` job run).
3. Run jobs now calls the real `reconcile_payments` function, which calls the
   gateway’s `inquire`. The payment becomes `paid`, the order moves to
   `awaiting_seller`, the reservation commits and exactly one balanced
   `payment_paid` ledger set is written. Running the job again changes nothing.

To show the “under review” page itself, a callback verification failure (gateway
unreachable/error) leaves the payment `unknown` and renders **پرداخت شما در حال
بررسی است**; the admin `/manage/orders/` unknown-payments queue then offers
**بررسی دوباره با درگاه** per payment. That admin action calls the real gateway
`inquire` and applies its answer through the same verify helpers; it never sets
paid/failed directly from the request. In the mock demo the delayed `refund`
mode (8.6) is the easiest live way to watch a pending state later confirmed by a
job.

### 8.4 S6 duplicate callback

On the mock pay page choose **پرداخت موفق با کالبک تکراری (S6)**. The mock first
delivers a simulated server-to-server callback and then returns the browser to the
callback URL, so the app receives two callbacks. It must stay idempotent: one
`paid` payment, one verify effect, one order history entry, one Audit Log
`payment.paid` row and one balanced ledger set; the buyer sees the success page.

### 8.5 S10 forged callback and Demo Controls

Log in as admin (`09000000000`), open **کنترل‌های نمایش** in the nav or
`/demo/controls/`. This page is mock-only and admin-only: anonymous users, buyers
and sellers get 404, live mode gets 404, and query parameters, cookies or headers
cannot enable it.

- **Default mock-gateway scenario** selector: choose S1/S2/S3/S4/S5/S6/S10; the
  mock pay page’s default button uses it. Changes are persisted and Audit-Logged
  with actor and old/new values.
- **MOCK_REFUND_MODE switch** (`success` / `delayed` / `fail`): described in 8.6.
- **Demo timers**: reservation TTL (default 3 min), seller SLA (5 min) and
  auto-complete (5 min), 1–10080 allowed. They change the real deadlines used by
  orders (e.g. a 2-minute SLA deadline is 2 minutes from payment; auto-complete
  after ready uses the configured minutes). Invalid values change nothing; env
  vars win when set.
- **Run jobs now**: calls the same five `JOBS` functions registered in the
  scheduler and shows each job id and result; writes `demo.jobs_run` with actor.
- **Forged callback (S10)**: the button sends a forged callback with an unknown
  authority to the **real** `/payment/callback/` endpoint. The shop rejects it
  with 404 and a fixed rejection page (no reflected query, no order/payment
  detail), writes `security.forged_callback`, and Demo Controls writes
  `demo.forged_callback`; no payment/order changes. The mock pay page’s S10 button
  exercises the same rejection path.
- Links to `/dev/inbox/` and `/mock-gateway/` (mock gateway landing page listing
  recent mock transactions and a link back to Demo Controls).

Every Demo Controls change is Audit-Logged with actor and before/after values
(`demo.default_scenario.changed`, `demo.mock_refund_mode.changed`,
`demo.timers.changed`, `demo.jobs_run`, `demo.forged_callback`). All POSTs require
CSRF. P1 S9 (amount tamper) is not built.

### 8.6 Refunds, `MOCK_REFUND_MODE=fail`, delayed mode and admin queue

1. In Demo Controls set the refund mode to **ناموفق (fail)**. (If the
   `MOCK_REFUND_MODE` environment variable is set it overrides the stored value
   and the page shows a notice; unset it for UI control.)
2. As buyer, buy and pay for an order with S1 (or use one already `awaiting_seller`).
3. As that order’s seller open `/sell/orders/` and **رد سفارش** with a mandatory
   reason. Rejection moves the order to `rejected` and payment to
   `refund_pending`; the rejection itself is audited.
4. As admin click **Run jobs now** on `/demo/controls/` (or let `poll_refunds`
   run). `poll_refunds` starts the missing full refund through the mock gateway;
   with mode `fail` the gateway answers failed, so the order payment becomes
   `refund_failed`. The buyer page says the refund did not happen and is under
   admin review (never “refunded”).
5. Admin opens **صف بازپرداخت‌های ناموفق** (`/manage/refunds/`, also linked from
   `/manage/orders/`): the failed refund is listed with a retry form requiring a
   reason. To make it succeed, first change refund mode to **موفق (success)** in
   Demo Controls, then submit **تلاش دوبارهٔ بازپرداخت** with a reason. The
   gateway confirms success, the order payment becomes `refunded`, and a balanced
   reverse ledger posting is made (commission/gateway-fee rules per PRD). Retrying
   while still in `fail` keeps it in the queue.
6. **Delayed mode**: choose **تأخیری (delayed)**; the gateway answers `pending` and
   sets the refund due about 60 seconds later. The refund stays pending until
   `poll_refunds` (Run jobs now after the due time, or scheduler) asks the gateway
   via `inquire_refund`; only a gateway success answer confirms it. Never claims
   success before that answer.

Admin cancellation also requires a reason and uses the same refund path
(`/manage/orders/` row action **لغو سفارش**).

### 8.7 Seller wallet, payout details, payout request and admin payout

Seed gives seller `09000000011` available balance above the minimum 500,000 rials
from a real completed order, with no payout details yet.

1. Log in as seller `09000000011`, open **کیف پول** (`/sell/wallet/`) → sales
   report, ledger balances/transactions, payout requests. In **اطلاعات هویتی و شماره
   شبا** enter fake demo values:
   - legal name: e.g. `Demo Test Seller`
   - national ID: 10 digits, e.g. `0012345678`
   - IBAN: fake structurally valid test value `IR850123456789012345678901`
     (passes the IR + 24-digit ISO 13616 mod-97 check; clearly sequential fake
     digits — never use a real person’s IBAN).
   Submit **ثبت اطلاعات برای تأیید مدیر**. It is stored encrypted and shown
   masked; status becomes awaiting admin approval. Without a valid
   `PAYOUT_ENCRYPTION_KEY` this form refuses with a message and the page shows
   the key warning.
2. Log in as admin → **صف پرداخت‌ها** (`/manage/payouts/`). Under **تأیید اطلاعات
   هویتی و شماره شبا**, enter a mandatory reason and click **تأیید اطلاعات
   پرداخت**. Masked values only; approval is audited. Changing details later
   requires re-approval and is blocked while a payout request is open.
3. Back as seller on `/sell/wallet/`: with approved details, enter an amount
   (e.g. `500000`, at least the 500,000 minimum and no more than available) and
   submit **ثبت درخواست پرداخت**. One open request per seller; the ledger moves
   the amount from available to payout hold in the same transaction and writes an
   audit row.
4. As admin on `/manage/payouts/`, the request row shows seller/store, amount,
   masked IBAN, three wallet balances and actions:
   - **ثبت به‌عنوان پرداخت‌شده (شبیه‌سازی)**: in mock mode the label/title says
     simulated and an empty bank reference generates `DEMO-<id>` (or enter a
     fake reference). This marks the payout paid and posts the hold decrease in
     the ledger; repeated/parallel clicks post once.
   - **رد درخواست پرداخت**: mandatory reason; moves hold back to available.
   - After paid, **ثبت برگشت پرداخت از بانک**: mandatory reason; returns the
     amount to available (bank-returned bookkeeping).
   In live mode the simulated label/hint is hidden, a blank reference is rejected
   and a `DEMO-…` reference is refused; a real bank reference is required.
5. Seller and admin pages and Audit Log show masked national ID/IBAN only; the
   key, plaintext national ID and plaintext IBAN never appear in logs or Audit
   Log. Every payout action is audited with actor/reason/before/after.

### 8.8 Reports and admin operations

- **Seller reports**: `/sell/orders/` and `/sell/wallet/` (see 8.2/8.7). Figures
  come from ledger views for the logged-in seller id only; `seller_id` query or
  header tampering is ignored; another seller’s data is not shown. Buyer display
  name is shown (blank falls back to `—`), never phone; buyer note is not shown
  on the wallet.
- **Admin financial dashboard**: `/manage/reports/` (read-only GET, admin only),
  linked in nav as **داشبورد مالی**. Shows completed sales volume/count, fees
  earned/pending, gateway fees, net revenue, successful refunds, escrow balance,
  seller total liability, platform adjustments, a reconciliation status line,
  pending queue counts (unknown payments, failed refunds, open payout requests),
  per-seller pending/available/hold/paid-out and SEC-11 alerts. All from ledger
  views/entries; no separate totals table.
- **Admin orders/payments**: `/manage/orders/` — filters by status across the
  three axes (order, payment, settlement) and by seller; 20 per page; expandable
  **جزئیات** per order shows order status history, payment rows and payment events
  (`request`/`callback`/`verify`/`inquiry`). The **صف پرداخت‌های نامشخص** section
  lists `unknown` payments with **بررسی دوباره با درگاه** (real `inquire`,
  audited `payment.reconciled`, never a forced status). Admin cancel with reason
  is on each non-terminal order.
- **Audit Log search**: `/manage/audit/` (read-only GET, admin only) filters by
  actor (name/phone/id), exact action, entity (`type:id`, `type`, or id), Jalali
  date range (`YYYY/MM/DD`, Persian or ASCII digits), and free text; 30 per page;
  sensitive values/keys are redacted before display. Test it with the
  `demo.reset`, payout or `payment.reconciled` actions above.

### 8.9 One-click reset from Demo Controls

1. On `/demo/controls/`, scroll to **بازنشانی داده‌های نمایشی**. Type exactly
   `RESET-DEMO` in the confirmation field and write a non-blank reason. Submit
   **بازنشانی کامل داده‌های نمایشی**.
2. Only mock mode + admin can reach this POST. Wrong token, blank reason, wrong
   method or missing CSRF changes nothing. Live mode/service calls are refused.
3. On success one PostgreSQL transaction locks the cleared tables, temporarily
   disables USER triggers on only `ledger_entry`, `ledger_transaction` and
   `audit_log`, deletes rows with plain FK-ordered `DELETE`s (no
   `TRUNCATE ... CASCADE`), immediately re-enables those triggers, restores the 8
   `system_setting` defaults, and calls the real `seed_demo` (including its real
   completed order and wallet balance). It then re-logs in the same admin phone
   when that phone is a seeded admin (or clears the session if not) and writes a
   `demo.reset` Audit Log row with actor, reason and before/after counts.
4. The database now semantically matches a fresh seed: 8 users, 4 categories, 8
   products (stock 1, stock 0 and inactive included), seller 0011 available
   >500,000 from the real order, seller 0013 pending, default demo settings
   (S1/success/3/5/5 min), all append-only triggers enabled. A second reset
   produces the same semantic state (no cumulative money/stock changes; the
   single `demo.reset` row is replaced by the new reset’s row).
5. Trigger definitions and constraints are never altered or dropped, and a
   failure rolls back both the deletes and trigger state. Identity sequences and
   timestamps may continue; the Audit Log keeps the reset entry.

### 8.10 Backup and restore proof

Take a real backup before each demo (outputs go to the gitignored `backups/`):

```powershell
& .\scripts\backup_db.ps1
```

Restore only into a scratch database (or a deliberately chosen target) with
`scripts\restore_db.ps1`. To prove the backup/restore round trip end to end,
including ledger invariants, views, triggers, constraints and encrypted payout
bytes, run:

```powershell
& .\scripts\test_backup_restore.ps1
& .\scripts\test_restore.ps1
```

The deep Phase 10 script prints
`PASS: backup -> restore -> verify (38 tables, 277 rows, 8 ledger entries, 2 ledger transactions, 8 triggers, 384 constraints, 1 encrypted payout fixture)`
on this machine (last recorded 2026-12-19); it creates and drops its own
throw-away source/target databases and removes its dump. Re-run it on the demo
machine before claiming it for the current tree. Always run the scripts with
`&`; redirecting stderr makes PowerShell treat a harmless `dropdb ... does not
exist, skipping` NOTICE as a failure.

### 8.11 Real-browser checks (Chrome, Playwright)

With the virtualenv dependencies installed (`playwright==1.66.1`) and Google
Chrome installed locally, run the real-browser demo checks:

```powershell
.venv\Scripts\python.exe -m pytest -q -s core/browser_checks.py
```

The browser checks live outside default pytest/`manage.py test` discovery so the
normal five checks never need a browser. Last recorded run (2026-12-19, Phase
10 step 6 final rerun): **5 passed in 59.15s** (step 3 run: **5 passed in
58.53s**) in Google Chrome 159.0.8154.108 (no
Playwright-bundled browser was downloadable here, so the test launches
installed Chrome by path, with installed Edge as a fallback; system
Firefox/WebKit were not driven). The tests cover phone + password login via the
UI (updated 2026-12-22; rerun then: **5 passed in 53.77s**), search, cart/checkout, mock S1, seller accept/ready, buyer Received,
payout details/approval/request/mark-paid, reports, Audit Log, forged callback,
S5 + Run jobs now, S6 duplicate callback, browser **Back after payment**
(`test_browser_back_after_payment_cannot_pay_twice`), 375×812 phone and
1280×800 desktop passes over 19 pages (overflow, RTL, labels, uncovered
controls, console errors), and keyboard-only login, search and add-to-cart plus
focus/accessible-name checks. Screenshots are saved under the gitignored
`browser_screenshots/chromium/{phone,desktop}/` folder. These are automated
checks only: manual Safari/Firefox/WebKit, screen-reader, contrast-tool and
second-device checks remain on `REHEARSAL_SHEET.md` and stay unticked.

### 8.12 Cold start (fresh database, HTTP only)

To prove the demo can start from nothing, run the cold-start test (it creates
its own throw-away PostgreSQL database, migrates and seeds it through the real
management commands, starts real `runserver`/`run_scheduler` subprocesses and
drives the complete demo with plain HTTP requests only, then drops everything):

```powershell
.venv\Scripts\python.exe -m pytest -q -s core/tests_demo_hardening.py -k cold_start
```

Last recorded output (2026-12-19):

```text
COLD START (HTTP-only): migrate=3.06s seed=2.43s server+scheduler=3.14s demo_flow=8.67s total=17.65s
```

The manual equivalent on a fresh empty database is the same order as section 3:
`manage.py migrate --noinput`, `manage.py seed_demo`, then the two terminals in
section 5. Never type real staff identities or production keys on the demo
machine; the test uses only generated test values.

### 8.13 Failure cases and recovery during the demo

The automated hardening suite (`core/tests_demo_hardening.py`) restarts the
walkthrough ten consecutive times from a fresh reset, runs each refund mode,
and exercises every failure case below; all 15 tests pass on 2026-12-19.

- **Scheduler is not running.** Pages stay honest: an S5 payment remains
  `initiated` / `pending_payment` with no paid ledger row, and a `refund_pending`
  order is not shown as refunded or failed before a job runs. Do not claim the
  payment succeeded. Either restart `manage.py run_scheduler` in terminal 2, or
  as admin open `/demo/controls/` and click **همین حالا کارها را اجرا کن (Run jobs
  now)** after the job threshold (5 minutes for S5 reconciliation, or the delayed
  refund due time). The page then updates from the real gateway inquiry.
- **`PAYOUT_ENCRYPTION_KEY` is missing or invalid.** The wallet, payout-details
  form, admin payout pages and Demo Controls stay up with a clear warning
  (`PAYOUT_ENCRYPTION_KEY` and the Persian encryption warning). Submitting payout
  details is refused with a clear message, stores nothing and never crashes or
  prints the values. Fix `.env` with a valid generated Fernet key and restart the
  server; never read the key aloud or show `.env`.
- **Stale session after a reset.** If another admin resets the demo while a tab
  is still logged in, the old tab's session refers to the removed seeded user;
  protected pages return a clean 404/redirect to login (never a 500) and a
  stale POST changes nothing. Log in again with phone + password in that tab. Audit rows
  whose actor was removed during a concurrent reset keep the event with an empty
  actor instead of failing.
- **Two admin tabs reset at the same time.** One reset wins and leaves exactly
  one fresh seed (8 users, 4 categories, 8 products, one completed order, no
  payouts/refunds, one `demo.reset` row, balanced ledger, all append-only
  triggers enabled). The other tab either performs its own complete reset or
  gets a clean 404 if its old session lost; no partial data is left. If unsure,
  wait for both tabs to settle, run the reset once more, and check the seed
  counts in section 3.
- **Double-clicking any POST button.** Buttons are safe to submit twice: order,
  payment, retry, cancel, refund, payout and reset actions are idempotent or
  return a clean 4xx/redirect without a second ledger/payment/audit row, and the
  create forms (cart add/replace, seller application, store, product create/edit,
  image upload, admin category) use a one-shot form token or duplicate check so
  the second click never creates a duplicate row. If a page was left open after
  a successful submit, reload it before starting a new intentional action.
- **Browser Back after a payment.** Going Back after paying returns to the mock
  pay page. A fresh load shows the already-paid state with no pay buttons; if
  Chrome restores a cached page and a stale button is clicked, the gateway
  refuses it (HTTP 400) and the shop does not credit twice. Continue from the
  order page or `/orders/`.


---

## Quick checklist before a demo

1. PostgreSQL service is `Running`; `.env` has `PAYMENT_MODE=mock`,
   `DEV_INBOX_ENABLED=true` and a valid `PAYOUT_ENCRYPTION_KEY`.
2. `manage.py migrate` reports no pending migrations.
3. `manage.py seed_demo` completes; a fresh DB reports `users=8 categories=4
   seller_profiles=3 stores=2 products=8`; a second run says
   `created this run: none`.
4. `manage.py runserver` is running on `127.0.0.1:8000`; optionally
   `manage.py run_scheduler` is running and reports 5 jobs.
5. `pytest -q -s`, `manage.py test`, `ruff check .`, `manage.py check` (only the
   intentional `core.W001` if the key is unset) and
   `makemigrations --check --dry-run` are green; see `PROGRESS.md` for latest
   counts.
6. `scripts\check_db_guards.sql` shows all guards.
7. Use fake identities/IBANs/OTP codes and the mock-only demo password only; never show a real secret, real
   national ID/IBAN, or `.env` contents on screen.
8. If the demo state is messy, use the Demo Controls reset above (admin, mock
   mode) before starting the walkthrough.
9. Know the recovery steps in section 8.13 if the scheduler stops, the encryption
   key is missing, a tab is stale after a reset, or a button is clicked twice.
10. Use `REHEARSAL_SHEET.md` for the two real end-to-end rehearsals, device/
    browser checks and "if it breaks on stage" recovery; never tick G4 or human
    Checklist items without actual recorded results.
11. Live-mode safety is documented and tested separately: never switch to
    `PAYMENT_MODE=live` for the demo; in live mode mock/demo URLs are 404 and
    mock settings/demo overrides are refused at startup.
