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
