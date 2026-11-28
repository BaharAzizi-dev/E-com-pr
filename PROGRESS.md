# PROGRESS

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
