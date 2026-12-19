# PRESENTATION_NOTES.md — Dorm Marketplace

Prepared for: a student who must defend this project in front of a professor who
questions like an investor.
Prepared on: **3 Dec 2026**; status updated: **19 Dec 2026** after Phases 3–10
automated hardening. Based on: the repository, the verification runs through 19
Dec 2026 (latest full suite results are at the top of `PROGRESS.md`), and the
implementation evidence in `PROGRESS.md`/`Checklist.md`. **The manual
end-to-end demo rehearsal (G4) has not been performed yet**, so the demo
instructions are documented and the automated mock-mode walk-through,
real-Chrome Playwright checks and live-mode safety tests pass, but no manual
rehearsal is claimed; use `REHEARSAL_SHEET.md` to record the two real runs.
`AUDIT.md` keeps the historical audit snapshots.

**Rule used throughout: no exaggeration. If it is not built, these notes say so.
Anything I could not verify is marked "I couldn't verify this".**

---

## 1. The 1-minute elevator pitch

> **Problem:** Students who run small businesses from their dorm rooms — home food,
> cosmetics, handmade goods — sell through chaotic Telegram groups and Instagram DMs.
> There is no trust: the buyer pays first and hopes, the seller ships first and hopes,
> and nobody can prove what was agreed.
>
> **Users:** student sellers and student buyers inside one university dormitory.
>
> **Solution:** *Dorm Marketplace* — a small marketplace where students browse and buy
> from verified dorm sellers, **pay online**, and collect **in person**. The platform
> holds the money in **escrow**: the seller is paid after the buyer confirms receipt, and
> the platform keeps a **5% commission** on completed sales. Because payment happens
> before handover, neither side has to trust a stranger — the system holds the money and
> the rules.
>
> **Status (19 Dec 2026):** the P0 money flow is built and tested **in mock payment mode**:
> OTP login for all three roles, seller approval, catalog and stock, cart, checkout,
> mock gateway (S1–S6/S10, no card fields), callback verification and reconciliation,
> orders/fulfilment, full refunds, a balanced double-entry ledger with append-only
> database triggers, ledger-derived seller/admin reports, encrypted payout details,
> payout requests, admin payout processing, Audit Log search, Demo Controls and a
> mock-only reset. **No real money, bank, SMS or live payment provider is connected**:
> SMS is replaced by the Dev Inbox and the gateway is the mock adapter. There is no
> live gateway adapter (live mode refuses payment safely). P1 features and
> the manual G4 rehearsal are not done; Phase 10 automated hardening, backup/
> restore, real-Chrome and live-safety checks are done.

---

## 2. Tech stack, and WHY each choice was reasonable

| Piece | What it is (plain) | Why it is a reasonable choice |
|---|---|---|
| **Python 3.13.5** | The programming language | Current, well-supported, and the whole project is in one language |
| **Django 6.1.3** | The web framework (pages, login, database access) | Gives auth, sessions, CSRF, an ORM and migrations for free — a small team gets security basics without writing them from scratch |
| **PostgreSQL 18.6** | The database | The core promises (no overselling, locked rows during payment, check constraints like `stock_reserved ≤ stock_on_hand`, append-only ledger) need a real transactional database; SQLite cannot do this correctly |
| **Django templates + a little JS** | Server-rendered HTML | One codebase; right-to-left Persian and Jalali dates are handled once; no separate API to keep in sync |
| **Raw SQL migrations** | The schema is created by SQL inside Django migrations | Some rules (partial unique indexes, append-only triggers, deferred balanced-ledger trigger) can only be expressed in SQL, so the database enforces them, not just the app |
| **APScheduler** | The background-job runner (`run_scheduler`) | Timed jobs are needed (expire reservations, reconcile payments, seller SLA, auto-complete, poll refunds), but ≤50 orders/day does not justify Redis + Celery |
| **Pillow** | Image processing | Re-encodes every uploaded photo (strips hidden metadata) and enforces size/pixel limits — blocks the classic malicious-file upload |
| **cryptography (Fernet)** | Payout-detail encryption | National ID and IBAN are encrypted at rest with a key from the environment, never stored as plaintext |
| **pytest + pytest-django** | The test framework | Runs the suite against a real PostgreSQL, so SQL, constraint, trigger and concurrency behaviour are exercised |
| **GitHub Actions CI** | Automatic checks on push/PR | The workflow file exists and runs ruff, Django checks, migration drift, migrate and pytest — but it has **never executed** because there is no remote |
| **HMAC-hashed OTP instead of passwords** | Login = phone + one-time code | No password database to leak; codes are stored hashed, expire in 2 minutes, and lock after 5 wrong tries |

### Django 6.1.3 instead of the LTS named in the design

The design document (`tech-stack.md`) names **Django 5.2 LTS**; the built project uses
**Django 6.1.3** (`requirements.txt`). This is a real, documented drift.

Why it happened: the environment already had 6.1.3 installed when the project was built,
and the project was developed against it. It is not hidden — it is listed here and in
`AUDIT.md`.

What moving to LTS 5.2 would take: pin `Django==5.2.x` in `requirements.txt`, rebuild the
virtual environment, run `manage.py check`, `makemigrations --check`, the full test
suite and the seed/restore checks, then fix any API or template differences. That has
**not** been attempted, so I cannot claim the project runs on 5.2 today.

---

## 3. Architecture overview in simple words

Imagine one building (a **modular monolith** — one program, clearly separated rooms):

1. **The lobby (presentation):** HTML pages rendered by the server. Buyer, seller and
   admin pages. Persian, right-to-left, Jalali dates, toman formatting, responsive
   tables/forms and keyboard-focus styling.
2. **The rooms (apps):**
   - `accounts` — who are you? phone → OTP → session; roles; session revocation.
   - `catalog` — stores, products, images, search, seller applications/approval.
   - `cart` — one-store cart and quantity/price checks.
   - `inventory` — stock reservations, overselling guard, TTL expiry.
   - `orders` — checkout, order state machine (three status axes), fulfilment,
     cancellation, history, admin orders/payments.
   - `payments` — `PaymentGateway` interface, mock adapter and mock HTTP endpoints,
     callback verification, reconciliation, payment events.
   - `ledger` — double-entry postings and ledger views; the only source of wallet and
     financial-report figures.
   - `refunds` — full-refund service, gateway confirmation/failure/polling.
   - `wallet` — payout details (encrypted), payout requests/hold/paid/failed/rejected.
   - `reports` — admin financial dashboard and Audit Log search/filter with redaction.
   - `core` — shared User/audit/settings, raw schema, Persian/Jalali helpers, scheduler,
     Dev Inbox, Demo Controls, mock-only reset, logging, startup guards.
3. **The vault (database):** PostgreSQL holds everything and enforces rules itself:
   `CHECK(0 <= stock_reserved <= stock_on_hand)`, a partial unique index for one paid
   payment per order, one open payout per seller, idempotency keys, append-only
   triggers on the audit log and ledger, and deferred triggers refusing unbalanced or
   empty ledger transactions.
4. **What is real vs simulated:** the app logic, state machines, ledger, reports,
   wallet and database guards are real. Only the external network edges are simulated:
   the mock payment gateway (in-process), Dev Inbox OTP delivery, and the bank transfer
   that an admin records/marks paid. In `PAYMENT_MODE=live` there is **no live gateway
   adapter**, so payment calls safely refuse rather than pretend; mock/demo routes
   return 404.

**The money story (built in mock mode):**

```text
Buyer adds to cart → checkout locks stock/reserves atomically → mock gateway
          → callback verify (or reconcile with inquire if callback lost)
          → order awaiting_seller, payment held, ledger payment_paid set
          → seller accepts/ready → buyer "Received" (or auto-complete job)
          → order completed: seller pending credit, platform commission
          → seller wallet: pending → available (ledger views)
          → seller adds encrypted identity/IBAN, admin approves
          → seller requests payout: available → payout hold
          → admin marks paid/records reference (or rejects / bank-returns)
```

Every money movement is a balanced double-entry ledger transaction (entries sum to
zero), written in the same database transaction as the state change.

---

## 4. Answers to likely questions

**Q: How do you do version control?**
Git with feature branches for the phases. Work through Phase 9 is committed locally on
feature branches, with one branch per phase; the working tree is clean at documented
checkpoints. The `.gitignore` keeps `.env`, uploads and caches out; no `.env` was ever
committed. *Honest gaps:* there is **no remote**, so no pull request has ever been
opened, nothing has been pushed, and **CI has never actually run**. The written rule
(`BRANCHING.md`) says feature branches + PRs; feature branches exist, but the PR/merge
step is missing.

**Q: What is your testing strategy?**
Unit tests (Persian/Jalali formatting, money rounding, settings), integration tests
through the real HTTP views and services against a real PostgreSQL, and security tests
(CSRF, role checks/404 isolation, startup guard, log redaction, no plaintext secrets).
PostgreSQL barrier tests cover concurrent payouts, refunds, idempotent payment and
reconciliation, and the scheduler jobs. The PRD-named concurrency tests print
`T-02 result: 100/100 runs had exactly one winner (PostgreSQL)` and
`AC-03 result: 20/20 runs had exactly one order for 2 of 3 units`. `pytest` and
`manage.py test` both collect and pass the same full suite; latest counts are at the
top of `PROGRESS.md`. Line coverage is not measured.

**Q: How do I run the tests?**
```powershell
.venv\Scripts\python.exe -m pytest -q -s
.venv\Scripts\python.exe manage.py test
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```
Run them sequentially because they share the PostgreSQL test database. The latest
verified results are recorded at the top of `PROGRESS.md` (five checks green on the
final Phase 9 tree; the only expected warning is the deliberate Pillow
`DecompressionBombWarning`, and `core.W001` appears only when
`PAYOUT_ENCRYPTION_KEY` is not configured in the dev environment).

**Q: How do you deploy?**
Today: one laptop — PostgreSQL + `manage.py runserver` + optional
`manage.py run_scheduler` (which runs the five real jobs). That is deliberately enough
for the PRD's demo mode (one campus, ≤50 orders/day). There is no Docker/hosting config
and no live payment gateway adapter in this repository. Next step for a real deployment:
a remote, CI execution, a real gateway adapter with provider credentials and legal/ops
work, and hardening review.

**Q: Is it secure?**
On the implemented surface: OTP login (hashed codes, 2-minute expiry, 5-attempt lock,
per-phone and per-IP rate limits, identical responses to registered/unregistered
numbers), server-side session cookies with 15-minute age, session revocation, CSRF on
POSTs, role checks with 404 for non-owners/non-admins and a `security.role_mismatch`
Audit Log row for authenticated plain role mismatches, seller ownership filtering,
parameterized SQL, auto-escaped templates, image uploads content-verified and stored
outside the web root, JSON logs with phone/card/OTP redaction, HTTPS/HSTS/secure
cookies with `DEBUG` off, a startup guard refusing live mode with mock/demo switches,
an append-only audit log and ledger, encrypted national ID/IBAN with a missing-key
refusal and system check warning, Demo Controls/reset restricted to mock+admin with
typed confirmation and re-armed triggers, and a passing backup/restore test.
*Not proven/not built:* no live payment provider adapter exists; there is no
penetration test; role-mismatch evidence is automated tests, not production telemetry;
the browser/keyboard/screen-reader audit and second-device check were not performed by a human; Phase 10 adds an automated real-Chrome Playwright pass (Chrome 159.0.8154.108, 375×812 phone and 1280×800 desktop, 19 pages) for keyboard login/search/add-to-cart, focus visibility and layout/labels/overflow, plus live-mode safety tests, while human Safari/Firefox/WebKit, screen-reader, contrast and second-device rehearsal remain open;
no independent financial audit or two-admin separation exists yet.

**Q: Will it scale?**
It does not need to: the PRD targets one campus, roughly 500 users and ≤50 orders/day.
The design chose a single server and a single database on purpose (documented decision
AD-01), with row locks and atomic SQL so correctness never depends on load. If load
grows, more web workers behind a reverse proxy is the natural next step; the scheduler
should stay a single process.

**Q: Show me the database design.**
The schema is created by raw SQL migrations (starting from `core/sql/schema.sql`), not
by hand in production. I can show these guards in `psql` with
`scripts\check_db_guards.sql`: `CHECK(0 <= stock_reserved <= stock_on_hand)`, one
`paid` payment per order partial unique index, one-open-payout-per-seller and unique
idempotency keys, append-only triggers on `audit_log`, `ledger_entry` and
`ledger_transaction` (UPDATE/DELETE/TRUNCATE rejected), and deferred constraint
triggers that refuse to commit an unbalanced or empty ledger transaction. The
application now writes these financial rows through services; wallet and dashboard
figures are read from ledger views, not stored balance totals.

**Q: What is done vs planned?**
Done and tested in mock mode: setup/config, OTP login and roles, audit log with
append-only guards, seller application and admin approval, categories/search/product
pages, store/product management with stock tracking, secure image uploads, session
revocation, HTML pages with Jalali/toman formatting, cart, checkout, mock gateway and
payment callback/verify/reconcile, five real scheduler jobs, order fulfilment and
timeline, cancellation and full refunds with admin retry queue, double-entry ledger,
ledger-derived seller reports and admin financial dashboard, encrypted payout
details/approval, payout request/hold/paid/rejected/bank-return, Audit Log search with
redaction, Demo Controls (S1–S6/S10, refund-mode switch, timer overrides, run jobs now,
forged callback) and mock-only one-click reset. Phase 10 adds automated
hardening, live-mode safety (startup refusal, 404 isolation, no `demo.setting`
reads, no simulated payout path), real-Chrome Playwright checks and a deep
backup/restore round trip. **Not built:** P1 features (CSV export F-27,
notifications, disputes, settings UI, buyer transaction-history page, data-health
page, admin adjustment UI/BR-36, gateway scenarios S7/S8/S9/S11) and a real live
gateway adapter. **Not rehearsed manually:** the two manual G4 runs on
`REHEARSAL_SHEET.md`. Gates G1, G2 and G3 are met by tests and recorded evidence;
**G4 is not met** because the manual end-to-end script has not been performed
yet.

**Q: What are the biggest risks?**
1. **No real payment provider / no manual end-to-end rehearsal yet.** The money flow is
   tested in mock mode, but G4 still requires a person to run the script end to end; a
   real launch also needs a live adapter, provider contract, and legal/escrow review.
2. **No remote/PR/CI** — the work is committed locally but not pushed or reviewed; CI has
   never actually run.
3. **Small correctness/documentation gaps:** plain role mismatch returns 404 while the
   original AC-01 wording said 403 (documented divergence and covered by tests); the
   checklist still has P1 lines and P1 acceptance criteria that are deliberately not
   built.
4. **Operational/security breadth:** no penetration test, no independent audit, no
   two-admin separation, no real SMS provider; payouts are marked paid manually by an
   admin (bank transfer is outside the app).
5. **Knowledge concentration** — much of the code was AI-assisted. The honest position
   is that the student has reviewed the parts being presented, not that every line is
   memorized.
6. **Manual UI evidence:** automated accessibility marker tests exist, but a real
   browser/keyboard/screen-reader run and a second device/browser test were not done.

**Q: How does it make money?**
5% commission (`commission_bps = 500`, seeded in the database) on completed orders, plus
an optional buyer service fee that defaults to 0%. The PRD's worked example is a
1,200,000-rial order → 60,000 rials commission before the gateway fee. The minimum order
is 100,000 rials and the minimum payout 500,000 rials. These are **design values, not
verified market data** — the business questions below must be answered by the owner.

---

## 5. 15 hard questions an investor might ask — honest answers

1. **"Is this live?"** — No. It runs locally in "mock payment" demo mode. No real money,
   no real bank, no real SMS. The live-mode setting exists as a safety posture: mock
   routes return 404, the startup guard refuses demo switches, and checkout payment
   refuses because no live gateway adapter is implemented.
2. **"How many users does it have?"** — Zero real users. There is no usage data. The demo
   seed creates 8 accounts on a **fresh** database (two admin-mode demo accounts, three
   buyers, three sellers, one pending seller). A long-lived database may show more from
   earlier manual testing; neither number is a real user count.
3. **"Can I buy something with it right now?"** — Yes, locally in mock mode: browse,
   OTP-login, add to cart, checkout, pay on the mock gateway, fulfil, confirm receipt,
   and see ledger-derived wallet/report figures. No real money moves and the card page is
   only scenario buttons.
4. **"Where is the payment code?"** — The `PaymentGateway` interface, mock gateway
   adapter and mock HTTP endpoints, callback verification, reconciliation `inquire`,
   refund and delayed-refund polling are built and tested. There is no real provider
   adapter; live mode raises a clear unavailability error instead of faking success.
5. **"What if two students buy the last item at once?"** — Tested: `T-02` passed
   **100/100** runs on PostgreSQL with exactly one winner and the `stock_bounds` guard
   never violated; `AC-03` passed **20/20** runs for the 3-unit/two-buyer case. The
   atomic SQL/locking is exercised, not merely designed.
6. **"Is my money safe in this system?"** — In demo mode no real money exists. In the
   built ledger, money moves only through balanced double-entry transactions in the same
   DB transaction as the business state change; DB triggers reject UPDATE/DELETE/TRUNCATE
   of ledger/audit rows and refuse unbalanced transactions. That is strong engineering
   hygiene, not a substitute for a legal/escrow licence, independent audit, or real
   gateway reconciliation operations.
7. **"Who can see my data?"** — Sellers see only their own store/products/orders/wallet
   (tested; `seller_id` tampering ignored); buyers see only their own orders; admins see
   admin pages. Dorm building is hidden from everyone except admins; seller reports show
   buyer display name only (blank falls back to `—`, never phone); public templates
   contain no phone/room/identity fields. Payout national ID/IBAN are encrypted and shown
   masked. This is a code/test check, not a penetration test.
8. **"What is your test coverage?"** — The full suite passes in both `pytest` and
   `manage.py test` (latest count in `PROGRESS.md`), including service, HTTP, security,
   PostgreSQL concurrency/barrier and trigger tests. I cannot give a line-coverage
   percentage because it is not measured.
9. **"Do you have CI/CD?"** — A CI workflow file exists (PostgreSQL service, ruff,
   Django checks, migration drift, migrate, pytest on push/PR to `main`), but it has
   **never executed** because there is no remote. Local runs of the five checks are
   green. CD (automatic deployment) does not exist.
10. **"What is your git history like?"** — Phase work is committed on local feature
    branches with focused messages and clean working-tree checkpoints; no secrets/.env
    committed. Weaknesses: no remote, no PRs/merges, and CI has never run. I will not
    claim a production workflow that has not happened.
11. **"What happens if the payment provider is down mid-transaction?"** — The callback
    path shows "under review"/unknown and never invents success or failure; the
    reconciliation job asks `inquire` and applies the gateway's answer through locked
    verify helpers; a failed payment keeps the reservation until TTL and can be retried;
    expired reservations release stock; refund pending/failed states are polled/queued
    for admin retry and only confirmed from a gateway answer. All are tested with the
    mock gateway and failure doubles. In live mode there is no provider adapter yet, so
    payment refuses before taking money.
12. **"Can the admin steal from the ledger?"** — Ledger and audit-log rows are append-only
    at the database level (UPDATE/DELETE/TRUNCATE blocked by triggers, checked live), and
    admin/financial actions require reasons and write Audit Log old/new state. Admin
    per-payment retry calls the gateway `inquire` (never forces paid/failed); payout
    mark-paid/reject/bank-return has lock-based idempotency and ledger postings with
    audit. Reset is mock-only, admin-only, typed-confirmed and audited. *Missing
    controls:* no two-admin separation of duties and no admin-adjustment UI (P1).
13. **"Why is so much of the checklist unticked?"** — The P0 build phases 0–9 are coded
    and tested in mock mode; the remaining ticks are P1 features (CSV export,
    notifications, disputes, settings UI, history/data-health pages, admin adjustments,
    S7-S9/S11), live-provider prerequisites, and the manual G4 rehearsal. Phase 10
    automated hardening/safety is done; I am not ticking the G4 demo gate until a
    person actually runs it (`REHEARSAL_SHEET.md`).
14. **"What would you do first with more time?"** — (a) perform and record the G4 manual
    rehearsal in a real browser; (b) add a remote, push, open a PR and let CI run;
    (c) implement and contract-test a real payment adapter plus legal/ops approval;
    (d) close high-value P1 gaps relevant to launch (notifications/settings/dispute
    path) and commission an independent security/financial review.
15. **"How much of this did you write yourself?"** — Much of the codebase was generated
    with AI assistance, and I will say that plainly. I have reviewed the parts I intend
    to present — OTP login, catalog/stock, checkout/payment state logic, the mock
    gateway, ledger postings and triggers, payouts, reports/Demo Controls/reset and the
    test evidence — and I can explain those flows and why they are built this way. I do
    **not** claim to have memorized every line, and I could not verify claims about code
    I have not reviewed.

---

## 6. Business and market questions — owner must answer

These are questions, not facts. Replace every `[YOU MUST FILL IN]` with your own
verified answer before presenting. Do not invent numbers.

1. **Competition from Telegram/Instagram sellers.** Why would a student seller switch
   from a free Telegram group or Instagram DM to this platform, and what is your evidence?
   - `[YOU MUST FILL IN]`
2. **Acquiring the first 50 users.** Which dormitories, how many students, which
   channels, and what is the concrete acquisition plan and cost?
   - `[YOU MUST FILL IN]`
3. **Payment-license and escrow legal risk.** Are you allowed to hold buyer money in
   escrow, which licence/contract is needed, and who is the legal/tax owner?
   - `[YOU MUST FILL IN]`
4. **5% commission unit economics.** What is the average order value, gateway fee,
   refund/chargeback rate and support cost, and does 5% actually cover them?
   - `[YOU MUST FILL IN]`

---

## 7. Live demo script (from `DEMO_RUNBOOK.md`; current mock-mode build)

Run every command from the repository root in PowerShell. `PAYMENT_MODE` must be
`mock`. The detailed click-by-click script is in `DEMO_RUNBOOK.md`; the short version:

### Before the demo

```powershell
Get-Service | Where-Object { $_.Name -like 'postgresql*' } | Select-Object Name,Status
psql --version
```

Load the password **without printing it**, check the connection, then remove it:

```powershell
$env:PGPASSWORD = ((Get-Content .env | Where-Object { $_ -match '^DB_PASSWORD=' }) -replace '^DB_PASSWORD=', '')
psql -h localhost -p 5432 -U postgres -d dorm_marketplace -c "SELECT current_database() AS database, current_user AS db_user, current_setting('server_version') AS pg_version;"
Remove-Item Env:\PGPASSWORD
```

Ensure `.env` has `PAYMENT_MODE=mock`, `DEV_INBOX_ENABLED=true` and a valid locally
generated `PAYOUT_ENCRYPTION_KEY` (see `DEMO_RUNBOOK.md`; never commit or show the key,
and never use real national ID/IBAN data).

```powershell
.venv\Scripts\python.exe manage.py migrate --noinput
.venv\Scripts\python.exe manage.py seed_demo
```

Expected seed output on a fresh database:
`users=8 categories=4 seller_profiles=3 stores=2 products=8`; a second run says
`created this run: none` and leaves the real-order wallet balance unchanged. Start the
server (blocks; use a second terminal):

```powershell
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Optional second terminal for the scheduler, which now registers the five real jobs:

```powershell
.venv\Scripts\python.exe manage.py run_scheduler
```

It prints `Scheduler started with 5 job(s): expire_reservations, reconcile_payments,
enforce_seller_sla, auto_complete_orders, poll_refunds`. `Run jobs now` on Demo Controls
calls those same five functions without waiting.

### The clicks

1. Open `http://127.0.0.1:8000/` → Persian RTL home, search and categories.
2. OTP login as buyer **09000000001** (request code at `/accounts/otp/request/`, read it
   at mock-only `/dev/inbox/`, verify at `/accounts/otp/verify/?phone=09000000001`).
3. Browse a stocked product → **افزودن به سبد خرید** → `/cart/` → `/checkout/` →
   **پرداخت** → mock pay page (scenario buttons, **no card fields**) → default **S1** →
   success page; show the three status axes and ledger-derived amounts.
4. Login as seller **09000000011** → `/sell/orders/` → accept → ready → login back as
   buyer → **سفارش را دریافت کردم** → order completed; seller **کیف پول**
   (`/sell/wallet/`) shows the released available balance (>500,000 includes the seeded
   completed order) and per-order commission/net.
5. Seller enters **fake** payout details on `/sell/wallet/`; admin **09000000000**
   approves on `/manage/payouts/` with a reason; seller requests `500000`; admin marks
   paid (mock label says simulated; blank reference becomes `DEMO-<id>`) — show the
   ledger hold/paid movement and audit entries.
6. Show **S6** duplicate callback from the mock pay page (one paid effect), then Demo
   Controls **S10 forged callback** (`/demo/controls/`): real `/payment/callback/` rejects
   404, `security.forged_callback` is written, nothing changes. Show **Run jobs now**
   with all five job results, **S5** lost-callback reconciliation after the 5-minute
   threshold, and timer override effects.
7. Show refunds with **MOCK_REFUND_MODE=fail**: seller rejects a paid order → **Run jobs
   now** → `refund_failed` appears at `/manage/refunds/` and the buyer page does not say
   refunded → switch mode to success → admin retry with reason → confirmed refund and
   reversed ledger.
8. Show `/manage/reports/` (ledger-derived dashboard and queues), `/manage/orders/`
   filters/history and unknown-payment **بررسی دوباره با درگاه** (`payment.reconciled`),
   `/manage/audit/` search/filter with Jalali dates and redaction, and seller
   `/sell/wallet/` + `/sell/orders/` reports.
9. Show `/demo/controls/` access control (admin only in mock; non-admin 404) and the
   one-click reset: **RESET-DEMO** + reason → fresh semantically seeded state, re-login
   of the same admin, `demo.reset` Audit Log row, triggers re-armed; a second reset shows
   idempotency.
10. State plainly what is **not** built: real gateway/bank/SMS, P1 features (CSV,
    notifications, disputes, settings UI, history/data-health pages, admin adjustment
    UI/BR-36, S7-S9/S11), and that the manual G4 rehearsal itself still needs to be
    run and recorded on `REHEARSAL_SHEET.md`.

### Evidence commands to finish

```powershell
.venv\Scripts\python.exe -m pytest -q -s
.venv\Scripts\python.exe manage.py test
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
```

```powershell
$env:PGPASSWORD = ((Get-Content .env | Where-Object { $_ -match '^DB_PASSWORD=' }) -replace '^DB_PASSWORD=', '')
psql -h localhost -p 5432 -U postgres -d dorm_marketplace -v ON_ERROR_STOP=1 -f scripts\check_db_guards.sql
Remove-Item Env:\PGPASSWORD
```

```powershell
& .\scripts\test_restore.ps1
```

Run the restore script with `&`, not with redirected stderr; redirecting makes
PowerShell treat a harmless `dropdb ... does not exist, skipping` NOTICE as a failure.
For the deeper Phase 10 proof, re-run `& .\scripts\test_backup_restore.ps1` on
the demo machine (recorded passing 2026-12-19: 38 tables, 277 rows, 8 ledger
entries, 2 ledger transactions, 8 triggers, 384 constraints, 1 encrypted payout
fixture). Always take a fresh real backup before each demo.

---

## 8. Suggested 30-second closing line

> "What you are seeing is a working mock-mode marketplace with a real PostgreSQL
> foundation: hashed OTP login for all three roles, seller onboarding, stock that cannot
> be oversold, checkout through a mock gateway with callback verification and
> reconciliation, fulfilment and refunds, a balanced double-entry ledger enforced by
> database triggers, encrypted payouts, ledger-derived reports, audited Demo Controls and
> a safe one-click reset. Only the external edges — payment provider, SMS and the bank
> transfer — are simulated, and there is no live provider adapter yet. P1 features and
> the manual end-to-end rehearsal are still open, and I am not calling the demo gate done
> until that rehearsal is actually run."
