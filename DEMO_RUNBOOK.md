# Demo Runbook

All commands are PowerShell and run from the repository root (`G:\E-com pr`).
`PAYMENT_MODE` must be `mock` for the seed, the Dev Inbox and every mock-only
feature. The seed command refuses to run in any other mode.

> **verified on 2026-11-20** — the outputs below were produced on this machine
> with Python 3.13.5, Django 6.1.3 and PostgreSQL 18.6.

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
Scheduler started.
INFO 2026-11-20 17:45:41,259 apscheduler.scheduler Adding job tentatively -- it will be properly scheduled when the scheduler starts
INFO 2026-11-20 17:45:41,263 apscheduler.scheduler Added job "Command._heartbeat" to job store "default"
INFO 2026-11-20 17:45:41,264 apscheduler.scheduler Scheduler started
```

> Phase 3+ jobs (reservation expiry, reconciliation, SLA, auto-complete) do not
> exist yet, so today the scheduler only runs the heartbeat. This is
> **BLOCKED BY Phase 3** (jobs) and is not used by the current demo data.

## 6. Run the tests

```powershell
.venv\Scripts\python.exe -m pytest
```

```text
============================= test session starts =============================
platform win32 -- Python 3.13.5, pytest-9.2.0, pluggy-1.7.0
django: version: 6.1.3, settings: config.settings (from ini)
rootdir: G:\E-com pr
configfile: pytest.ini
plugins: django-4.14.0
collected 33 items

accounts\tests_auth.py ....                                              [ 12%]
accounts\tests_isolation.py ...                                          [ 21%]
catalog\tests.py ...................                                     [ 78%]
core\tests.py ....                                                       [ 90%]
core\tests_seed.py ...                                                   [100%]

============================== warnings summary ===============================
catalog/tests.py::ImageTests::test_reject_bad_images
  G:\E-com pr\.venv\Lib\site-packages\PIL\Image.py:3451: DecompressionBombWarning: Image size (36000000 pixels) exceeds limit of 25000000 pixels, could be decompression bomb DOS attack.
    warnings.warn(

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
======================== 33 passed, 1 warning in 8.66s ========================
```

```powershell
.venv\Scripts\python.exe manage.py test
```

```text
Creating test database for alias 'default'...
WARNING 2026-11-20 17:44:31,116 django.request Not Found: /dev/inbox/
.............WARNING 2026-11-20 17:44:31,857 django.request Not Found: /images/4/
WARNING 2026-11-20 17:44:31,872 django.request Not Found: /images/4/
WARNING 2026-11-20 17:44:31,900 django.request Not Found: /images/4/
.G:\E-com pr\.venv\Lib\site-packages\PIL\Image.py:3451: DecompressionBombWarning: Image size (36000000 pixels) exceeds limit of 25000000 pixels, could be decompression bomb DOS attack.
  warnings.warn(
.WARNING 2026-11-20 17:44:32,579 django.request Not Found: /sell/products/20/edit/
WARNING 2026-11-20 17:44:32,590 django.request Not Found: /sell/products/20/edit/
WARNING 2026-11-20 17:44:32,603 django.request Not Found: /sell/products/20/images/
WARNING 2026-11-20 17:44:32,625 django.request Not Found: /sell/store/
WARNING 2026-11-20 17:44:32,629 django.request Not Found: /sell/products/
WARNING 2026-11-20 17:44:32,633 django.request Not Found: /sell/products/new/
.WARNING 2026-11-20 17:44:32,749 django.security.csrf Forbidden (CSRF cookie not set.): /sell/apply/
WARNING 2026-11-20 17:44:32,770 django.security.csrf Forbidden (CSRF cookie not set.): /manage/categories/new/
..WARNING 2026-11-20 17:44:32,952 django.request Not Found: /sell/store/
WARNING 2026-11-20 17:44:32,980 django.request Not Found: /sell/store/
WARNING 2026-11-20 17:44:32,999 django.request Not Found: /sell/store/
.....WARNING 2026-11-20 17:44:33,603 django.request Forbidden (Permission denied): /sell/store/
Traceback (most recent call last):
  File "G:\E-com pr\.venv\Lib\site-packages\django\core\handlers\exception.py", line 56, in inner
    response = get_response(request)
  File "G:\E-com pr\.venv\Lib\site-packages\django\core\handlers\base.py", line 199, in _get_response
    response = wrapped_callback(request, *callback_args, **callback_kwargs)
  File "G:\E-com pr\.venv\Lib\site-packages\django\contrib\auth\decorators.py", line 60, in _view_wrapper
    return view_func(request, *args, **kwargs)
  File "G:\E-com pr\accounts\permissions.py", line 14, in _wrapped
    return view_func(request, *args, **kwargs)
  File "G:\E-com pr\.venv\Lib\site-packages\django\utils\decorators.py", line 191, in _view_wrapper
    result = _process_exception(request, e)
  File "G:\E-com pr\.venv\Lib\site-packages\django\utils\decorators.py", line 189, in _view_wrapper
    response = view_func(request, *args, **kwargs)
  File "G:\E-com pr\catalog\views.py", line 278, in seller_store
    raise PermissionDenied
django.core.exceptions.PermissionDenied
..........
----------------------------------------------------------------------
Ran 33 tests in 3.962s

OK
Destroying test database for alias 'default'...
Found 33 test(s).
System check identified no issues (0 silenced).
```

The `Not Found` / `Forbidden` warnings are expected: those tests deliberately
probe wrong-role and denied URLs. The Pillow warning is the intentional huge
image in `test_reject_bad_images`.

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
5. `manage.py run_scheduler` runs in a second terminal (heartbeat only today).
6. `pytest` and `manage.py test` are green; `ruff check .` is green.
7. `scripts\check_db_guards.sql` shows all guards.
