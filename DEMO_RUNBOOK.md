# Demo Runbook

All commands are PowerShell and run from the repository root (`G:\E-com pr`).
`PAYMENT_MODE` must be `mock` for the seed, the Dev Inbox and every mock-only
feature. The seed command refuses to run in any other mode.

> **verified on 2026-11-20; re-checked on 2026-12-02** — the outputs below were produced on
> this machine with Python 3.13.5, Django 6.1.3 and PostgreSQL 18.6. The 2 Dec re-check
> re-ran the tests (92/92), the scheduler (0 jobs) and `seed_demo` on a **brand-new**
> database (`users=8`; see the note in section 3).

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

```text
     database     | db_user  | pg_version
------------------+----------+------------
 dorm_marketplace | postgres | 18.6
(1 row)
```

## 2. Apply migrations

```powershell
.venv\Scripts\python.exe manage.py migrate --noinput
```

```text
Operations to perform:
  Apply all migrations: auth, catalog, contenttypes, core, sessions
Running migrations:
  No migrations to apply.
```

## 3. Seed the demo data

```powershell
.venv\Scripts\python.exe manage.py seed_demo
```

First run on this database (three buyer rows already existed from earlier
manual testing, so the user total is 9 rather than 8):

```text
Demo seed complete (PAYMENT_MODE=mock).
  users=9 categories=4 seller_profiles=3 stores=2 products=8
  created this run: category=4, product=8, role=7, seller_approval=2, seller_profile=3, store=2, user=5
  already present:  user=3

Log in through the real OTP flow (mock mode only):
  1. GET  http://127.0.0.1:8000/accounts/otp/request/   -> enter the phone
  2. GET  http://127.0.0.1:8000/dev/inbox/              -> read the newest code
  3. GET  http://127.0.0.1:8000/accounts/otp/verify/?phone=<phone>

  ADMIN  : 09000000000 (second admin: 09000000009)
           after login: /manage/seller-applications/
  SELLER : 09000000011 (Glow Room) or 09000000012 (Midnight Bites)
           after login: /sell/products/
  BUYER  : 09000000001, 09000000002 or 09000000003
           after login: /
  PENDING: 09000000013 is left pending for the admin approval demo.
```

Running it a second time proves idempotency (no new rows, no new audit rows):

```text
Demo seed complete (PAYMENT_MODE=mock).
  users=9 categories=4 seller_profiles=3 stores=2 products=8
  created this run: none
  already present:  category=4, product=8, seller_profile=3, store=2, user=8
```

> **Fresh-database result (2 Dec 2026):** on a brand-new database the first run reports
> `users=8 categories=4 seller_profiles=3 stores=2 products=8` and a second run reports
> `created this run: none`. The `users=9` above is only because this long-lived database
> already had three buyer rows from earlier manual testing.

## 4. Run the web server

```powershell
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

The command blocks until `Ctrl+C`. Startup output:

```text
Performing system checks...

System check identified no issues (0 silenced).
November 20, 2026 - 17:45:26
Django version 6.1.3, using settings 'config.settings'
Starting WSGI development server at http://127.0.0.1:8000/
Quit the server with CTRL-BREAK.

WARNING: This is a development server. Do not use it in a production setting. Use a production WSGI or ASGI server instead.
For more information on production servers see: https://docs.djangoproject.com/en/6.1/howto/deployment/
```

Open `http://127.0.0.1:8000/` in a browser. Stop the server with `Ctrl+C`
when finished.

## 5. Run the scheduler

Use a second terminal because this command also blocks:

```powershell
.venv\Scripts\python.exe manage.py run_scheduler
```

```text
Scheduler started with 0 job(s):
Scheduler started with 0 jobs. Real jobs are BLOCKED BY Phase 3; add each JobSpec when the phase is built.
```

> The fake heartbeat was removed on purpose: `JOBS` in
> `core/management/commands/run_scheduler.py` is empty, so the command honestly
> reports 0 jobs. Reservation expiry, reconciliation, SLA and auto-complete are
> **BLOCKED BY Phase 3/5** and are not part of the current demo.

## 6. Run the tests

```powershell
.venv\Scripts\python.exe -m pytest
```

Current output (2026-12-02):

```text
92 passed, 1 warning, 3 subtests passed in 10.07s
```

The warning is the expected Pillow `DecompressionBombWarning` from
`catalog/tests.py::ImageTests::test_reject_bad_images` (the test deliberately
uploads a 6000×6000 image).

```powershell
.venv\Scripts\python.exe manage.py test
```

Current output:

```text
Found 92 test(s).
System check identified no issues (0 silenced).
Ran 92 tests in ...
OK
Destroying test database for alias 'default'...
```

Both runners collect the **same 92 tests**. The `Not Found` / `Forbidden` log
lines that appear during the run are expected: tests deliberately probe
wrong-role and denied URLs.

## 7. Run ruff

```powershell
.venv\Scripts\python.exe -m ruff check .
```

```text
All checks passed!
```

## 8. Inspect the database guards

```powershell
$env:PGPASSWORD = ((Get-Content .env | Where-Object { $_ -match '^DB_PASSWORD=' }) -replace '^DB_PASSWORD=', '')
psql -h localhost -p 5432 -U postgres -d dorm_marketplace -v ON_ERROR_STOP=1 -f scripts\check_db_guards.sql
Remove-Item Env:\PGPASSWORD
```

The script never prints the password and runs every live check inside a
transaction that is rolled back.

```text
1) stock_bounds: CHECK (stock_reserved >= 0 AND stock_reserved <= stock_on_hand) -> physical stock can never be below reserved stock.
 constraint_name |                              definition
-----------------+-----------------------------------------------------------------------
 stock_bounds    | CHECK (((stock_reserved >= 0) AND (stock_reserved <= stock_on_hand)))
(1 row)

2) one_paid_payment_per_order: partial UNIQUE index on payment(order_id) WHERE status = paid -> an order can have at most one paid payment.
         indexname          |                                                       indexdef
----------------------------+-----------------------------------------------------------------------------------------------------------------------
 one_paid_payment_per_order | CREATE UNIQUE INDEX one_paid_payment_per_order ON public.payment USING btree (order_id) WHERE (status = 'paid'::text)
(1 row)

3) Ledger and audit-log immutability triggers -> UPDATE, DELETE and TRUNCATE are rejected by the database.
     table_name     |          trigger_name          |                                                                   definition
--------------------+--------------------------------+------------------------------------------------------------------------------------------------------------------------------------------------
 audit_log          | audit_log_immutable            | CREATE TRIGGER audit_log_immutable BEFORE DELETE OR UPDATE ON public.audit_log FOR EACH ROW EXECUTE FUNCTION forbid_change()
 audit_log          | audit_log_no_truncate          | CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON public.audit_log FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()
 ledger_entry       | ledger_entry_immutable         | CREATE TRIGGER ledger_entry_immutable BEFORE DELETE OR UPDATE ON public.ledger_entry FOR EACH ROW EXECUTE FUNCTION forbid_change()
 ledger_entry       | ledger_entry_no_truncate       | CREATE TRIGGER ledger_entry_no_truncate BEFORE TRUNCATE ON public.ledger_entry FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()
 ledger_transaction | ledger_transaction_immutable   | CREATE TRIGGER ledger_transaction_immutable BEFORE DELETE OR UPDATE ON public.ledger_transaction FOR EACH ROW EXECUTE FUNCTION forbid_change()
 ledger_transaction | ledger_transaction_no_truncate | CREATE TRIGGER ledger_transaction_no_truncate BEFORE TRUNCATE ON public.ledger_transaction FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()
(6 rows)

4) Live check: stock_bounds rejects reserved > on_hand (transaction rolled back).
BEGIN
psql:scripts/check_db_guards.sql:43: NOTICE:  stock_bounds fired: new row for relation "product" violates check constraint "stock_bounds"
DO
ROLLBACK
5) Live check: audit_log UPDATE and DELETE are rejected (transaction rolled back).
BEGIN
psql:scripts/check_db_guards.sql:69: NOTICE:  audit_log UPDATE blocked: UPDATE on audit_log is not allowed: table is append-only
psql:scripts/check_db_guards.sql:69: NOTICE:  audit_log DELETE blocked: DELETE on audit_log is not allowed: table is append-only
DO
ROLLBACK
6) Live check: ledger_transaction / ledger_entry UPDATE are rejected (transaction rolled back).
BEGIN
psql:scripts/check_db_guards.sql:98: NOTICE:  ledger_transaction UPDATE blocked: UPDATE on ledger_transaction is not allowed: table is append-only
psql:scripts/check_db_guards.sql:98: NOTICE:  ledger_entry UPDATE blocked: UPDATE on ledger_entry is not allowed: table is append-only
DO
ROLLBACK
```

One-line meaning of each guard:

- **`stock_bounds`** — reserved stock can never be negative or larger than
  physical stock.
- **`one_paid_payment_per_order`** — an order may have at most one payment whose
  status is `paid`.
- **`audit_log_immutable` / `audit_log_no_truncate`** — audit rows can be
  inserted and read but never updated, deleted or truncated.
- **`ledger_transaction_immutable` / `ledger_entry_immutable`** (and their
  `no_truncate` twins) — ledger rows are append-only; corrections must be new
  compensating entries.

---

## Quick checklist before a demo

1. PostgreSQL service is `Running`.
2. `manage.py migrate` says no migrations to apply.
3. `manage.py seed_demo` completes; a second run says `created this run: none`.
4. `manage.py runserver` is running on `127.0.0.1:8000`.
5. `manage.py run_scheduler` is **not** needed today: it starts with `0 jobs` because the real jobs are BLOCKED BY Phase 3/5. Start it only to prove the honest "0 jobs" message.
6. `pytest` and `manage.py test` are green; `ruff check .` is green.
7. `scripts\check_db_guards.sql` shows all guards.
