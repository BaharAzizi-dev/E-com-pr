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
