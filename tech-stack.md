# Tech Stack: Dorm Marketplace

| Item | Value |
|---|---|
| Version | 1.0 (matches PRD v0.4 and Architecture v1.0) |
| Date | 3 Nov 2026 |
| Status | Proposal. Change it if your team already knows another stack well (Section 9 shows how to map it). |
| Version check | Release lines in Section 2 were read from endoflife.date on 3 Nov 2026. Re-check before you start and pin exact versions in a lockfile. |

---

## 1. Summary

| Layer | Choice |
|---|---|
| Language | Python 3.13 |
| Web framework | Django 5.2 LTS |
| Database | PostgreSQL 17 |
| UI | Django templates + HTMX, Bootstrap 5 (RTL build), Vazirmatn font, self-hosted |
| Background jobs | One scheduler process (APScheduler) started with a management command |
| HTTP client (gateway adapter) | httpx |
| Persian support | `jdatetime` for Jalali dates, `persiantools` for digit conversion |
| Encryption | `cryptography` (AES-GCM or Fernet) |
| Images | Pillow |
| Serving | gunicorn + WhiteNoise for static files, Caddy or Nginx as reverse proxy |
| Packaging | Docker Compose (`web`, `scheduler`, `db`) |
| Testing | pytest, pytest-django, factory_boy, Playwright (smoke only) |
| Code quality | ruff (lint + format), pre-commit, mypy optional |
| CI | GitHub Actions or GitLab CI with a PostgreSQL service |

**Why this stack:** the PRD's hard requirements are database transactions, row locks, partial unique indexes and CHECK constraints (NFR-04), a server-rendered Persian RTL UI (NFR-01), and idempotent background jobs (NFR-05). PostgreSQL and Django provide all of these with the least code, and the team writes in one language.

---

## 2. Versions

| Component | Choose | Support window | Notes |
|---|---|---|---|
| Django | **5.2 LTS** | Security fixes until 30 Apr 2028 | Newer lines (6.0, 6.1) exist, but only 5.2 is an LTS and its support covers the whole project and a live pilot. The 4.2 LTS line is already out of support. |
| PostgreSQL | **17** (18 also fine) | 17: until 8 Nov 2029; 18: until 14 Nov 2030 | Avoid 14: support ends 12 Nov 2026. Use the latest minor release of your major. |
| Python | **3.13** (3.12 also fine) | 3.13: until 31 Oct 2029; 3.12: until 31 Oct 2028 | Pick a release your libraries and Docker images already support; very new Python lines often lag in third-party wheels. Do not use 3.10 or older. |

**Rules**
1. Pin **exact** versions of every dependency in a lockfile (`uv.lock`, `poetry.lock` or `requirements.txt` from `pip-compile`).
2. Use the same Python and PostgreSQL major versions on every laptop, in CI and on the demo machine (Docker enforces this).
3. Only apply minor and patch updates during the project; no major upgrades after week 3.

---

## 3. Backend

### 3.1 Core libraries

| Purpose | Library | Why |
|---|---|---|
| Framework | `Django` | Auth, ORM, migrations, templates, i18n, CSRF, `select_for_update` |
| PostgreSQL driver | `psycopg` (version 3, with binary extra) | Modern, supported driver for Django |
| Configuration | `django-environ` | One place that reads environment variables; keeps `PAYMENT_MODE` out of the database |
| HTTP client | `httpx` | Explicit timeouts; used by the gateway adapter (including the mock, which is called over HTTP) |
| Scheduler | `APScheduler` | In-process timers for jobs; no broker needed (AD-10) |
| Encryption | `cryptography` | National ID and IBAN encrypted at rest (PRV-03) |
| Images | `Pillow` | Verify and re-encode uploads (SEC-05) |
| Jalali dates | `jdatetime` | Display dates in the Jalali calendar (NFR-01) |
| Persian digits | `persiantools` | Convert Persian and Latin digits in input and output |
| Logging | `structlog` (or standard `logging` with a JSON formatter) | Structured logs with request IDs (NFR-06) |
| Static files | `whitenoise` | Serve CSS and JS without extra infrastructure |
| App server | `gunicorn` | Production-style server in the container |

Check each Persian library for compatibility with Django 5.2 in week 1 (Section 8). Both are small and easy to replace with a few helper functions if one lags.

### 3.2 Conventions

- **Money:** Python `int` rials only; a single `money.py` holds `round_half_up`, commission and fee functions, with unit tests (T-18). No floats and no `Decimal` in money paths.
- **Services:** business logic in `services.py` per module; views stay thin (Architecture 4.2).
- **Transactions:** `transaction.atomic()` around every service that changes state; `select_for_update()` for rows named in Architecture 9.1; atomic stock update through one `UPDATE ... WHERE` statement via the ORM `update()` or raw SQL.
- **Migrations:** raw SQL migrations (`RunSQL`) for the partial unique indexes and CHECK constraints, so they exist exactly as written in Architecture 5.2.
- **Signals:** do not use Django signals for business rules; call services explicitly.
- **Django admin:** may be used for non-financial data such as categories and reading users. Ledger, audit and payout tables are **read-only** or hidden there; all financial actions go through the custom admin pages that require a reason and write the Audit Log.

### 3.3 Rate limiting and OTP

OTP limits (per phone and per IP) must survive restarts, so store counters in a **database table** (or a database-backed cache). A small custom limiter is simpler than adding Redis for this project. Keep the rules in one module: 5 attempts, 2 minute expiry, 60 second resend.

### 3.4 Background jobs

- A management command `run_scheduler` starts APScheduler with the five jobs in Architecture Section 10.
- Jobs are plain functions that call service functions; they can also be run by hand from Demo Controls ("Run jobs now").
- Each job opens its own transaction, selects a small batch with `SKIP LOCKED`, and is safe to run twice.
- Run **exactly one** scheduler process. If you later scale the web process, the scheduler stays single.

---

## 4. Database

| Item | Choice |
|---|---|
| Engine | PostgreSQL 17 |
| Extensions | None required |
| Isolation | Default (read committed) with explicit row locks (Architecture 9.2) |
| Constraints | CHECK, UNIQUE and partial unique indexes from Architecture 5.2, created by migrations |
| Roles | Two roles in `live`: a migration role (owner) and an app role with no `UPDATE`/`DELETE` on ledger and audit tables; a single role is acceptable in `local` and `demo` |
| Money columns | `BIGINT` |
| Time columns | `timestamptz` in UTC |
| Backups | `pg_dump` before every demo and daily in live; restore tested once (NFR-07) |
| Tools | `psql`, and a GUI such as pgAdmin or DBeaver for inspecting evidence in tests |

**Never use SQLite**, not even for quick local runs: it hides the concurrency bugs the project is designed to prevent.

---

## 5. Frontend

| Purpose | Choice | Notes |
|---|---|---|
| Rendering | Django templates | Server-rendered pages; one codebase |
| Interactivity | **HTMX** via `django-htmx` | Cart updates, SLA countdowns, payout forms without a JavaScript framework |
| Small behaviours | Plain JavaScript or Alpine.js | Locking the pay button after click, countdown timers |
| CSS framework | **Bootstrap 5 with the official RTL stylesheet** | RTL works out of the box; students can use it quickly. Tailwind with logical properties is a fine alternative if the team prefers it. |
| Persian font | **Vazirmatn** (open-source) | Self-hosted font files |
| Icons | Bootstrap Icons or inline SVG, self-hosted | |
| Charts (admin dashboard) | None in P0; plain tables | Add a small chart library only if time remains |

**Self-host all assets** (CSS, JS, fonts, icons). Do not depend on public CDNs: they can be slow or unreachable from some networks, and the demo must work offline on a laptop.

**Persian and RTL checklist**
- `<html lang="fa" dir="rtl">` on every page.
- Jalali dates through one template filter; stored values stay UTC.
- Amounts through one template filter: rials in the database, tomans on screen, digit grouping, Persian digits.
- Accept Persian and Latin digits in every numeric and phone input and normalize them on the server.
- Test every page at phone width.

---

## 6. Payment and SMS Adapters

| Item | Choice |
|---|---|
| Interface | `PaymentGateway` base class with `create_payment`, `verify`, `inquire`, `refund` (Architecture 11.1) |
| Mock implementation | `MockGatewayAdapter` using `httpx` against the mock endpoints, with its own tables and pay page |
| Live implementation | Added later in `adapters/live.py` for the chosen provider; sandbox first |
| Selection | A factory reads `PAYMENT_MODE` once at startup from the environment |
| Mock routes | Registered only when `PAYMENT_MODE=mock`; 404 otherwise (T-36) |
| SMS | `SmsAdapter.send_otp`; mock writes to the `dev_inbox` table; live provider later |

---

## 7. Infrastructure and Tooling

### 7.1 Containers

```yaml
# docker-compose.yml (sketch)
services:
  db:
    image: postgres:17
    environment:
      POSTGRES_DB: dorm
      POSTGRES_USER: dorm
      POSTGRES_PASSWORD: ${DB_PASSWORD}
    volumes: [pgdata:/var/lib/postgresql/data]
  web:
    build: .
    command: gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3
    env_file: .env
    depends_on: [db]
    ports: ["8000:8000"]
  scheduler:
    build: .
    command: python manage.py run_scheduler
    env_file: .env
    depends_on: [db]
volumes:
  pgdata:
```

`.env.example` is committed with `PAYMENT_MODE=mock` and dummy values; the real `.env` never is.

### 7.2 Environments

| Environment | Payment mode | Where | Purpose |
|---|---|---|---|
| `local` | mock | Each developer's laptop | Daily work |
| `demo` | mock | One laptop or small server | Rehearsal and the presentation |
| `live` | sandbox, then live | Later, only after Appendix A of the PRD | Pilot |

### 7.3 Reverse proxy and HTTPS

Use Caddy (automatic HTTPS) or Nginx in front of `web` for any environment reachable by other people. `local` can use plain HTTP. HSTS is enabled only when HTTPS is real.

### 7.4 CI pipeline

| Step | Command (example) | Runs |
|---|---|---|
| Lint and format | `ruff check`, `ruff format --check` | Every push |
| Unit and integration tests | `pytest -m "not concurrency"` against a PostgreSQL service container | Every push |
| Ledger and invariant checks | Part of the integration tests | Every push |
| Concurrency tests | `pytest -m concurrency` (T-02, T-05, T-21, T-22) | Every push if fast, else nightly |
| Migrations check | `python manage.py makemigrations --check` | Every push |
| Smoke test | Playwright against the demo build: login, buy, pay (S1) | Before each demo |

### 7.5 Developer tooling

| Tool | Purpose |
|---|---|
| `uv` or `pip-tools` | Dependency locking |
| `pre-commit` | Runs ruff and basic checks before each commit |
| `Makefile` | `make up`, `make test`, `make seed`, `make reset-demo` |
| Git | Short feature branches, pull requests with at least one reviewer, tests required |
| Mermaid | Diagrams in docs (rendered by GitHub or GitLab) |

---

## 8. Week 1 Spike (verify the stack before building on it)

Do this in the first days; it prevents surprises.

- [ ] `docker compose up` starts `web`, `scheduler`, `db` on every team member's laptop
- [ ] A migration creates one table with a CHECK constraint and a partial unique index (via `RunSQL`)
- [ ] A test proves the atomic stock `UPDATE` refuses the second of two concurrent buyers (threads, real PostgreSQL)
- [ ] A test proves `select_for_update` blocks a concurrent second transaction on the same payment row
- [ ] `jdatetime` and `persiantools` install and work with Django 5.2; a template filter shows a Jalali date and tomans with Persian digits
- [ ] A page renders correctly in RTL at phone width with Bootstrap RTL and Vazirmatn
- [ ] `httpx` calls a stub endpoint from the web container (proves the adapter-over-HTTP design)
- [ ] APScheduler runs a dummy job in the `scheduler` container and writes a log line
- [ ] All dependencies install without internet access to a public registry, or a mirror or local wheel cache is prepared (check this early; registry access can be unreliable on some networks)
- [ ] CI runs the tests on a pushed commit

If any item fails, fix it or replace that library now; do not carry the problem into week 2.

---

## 9. If Your Team Prefers Another Stack

The architecture does not depend on Django. Keep PostgreSQL and the rules in Architecture Sections 4 to 12; swap the rest using this map.

| Need | Django default | Node alternative | PHP alternative |
|---|---|---|---|
| Framework | Django | NestJS or Express | Laravel |
| ORM and migrations | Django ORM | Prisma or Drizzle (use raw SQL for the atomic stock update and partial indexes) | Eloquent (use `DB::update` for atomic stock) |
| Row lock | `select_for_update()` | `SELECT ... FOR UPDATE` in a transaction | `lockForUpdate()` |
| Templates and UI | Templates + HTMX | A React or Vue app plus a JSON API (more work) | Blade + Livewire or HTMX |
| Auth and sessions | Django auth | Passport, lucia or custom | Laravel session guard |
| Scheduler | APScheduler | `node-cron` or BullMQ without Redis is not possible; keep one process with `node-cron` | Laravel scheduler + `schedule:work` |
| Encryption | `cryptography` | Node `crypto` AES-GCM | Laravel `Crypt` |
| Tests | pytest | Jest or Vitest | Pest or PHPUnit |

**Decision rule:** choose the stack the team already knows best, as long as it offers real transactions, row locking, raw SQL for the atomic stock statement, and a way to render Persian RTL pages. Do not switch to a stack only to gain a feature the PRD does not need.

---

## 10. What We Deliberately Do Not Use (and why)

| Technology | Reason it is out |
|---|---|
| SQLite | No real row locking; hides concurrency bugs (NFR-04) |
| Redis, Celery, RabbitMQ | Unneeded at 50 orders a day; more things to run and break (AD-10) |
| Microservices | Would require distributed transactions across order, stock and ledger (AD-01) |
| A single-page app framework | Duplicates validation in an API and complicates RTL and Jalali handling (AD-09) |
| Public CDNs | Demo must work offline and on unreliable networks |
| Floating-point or `Decimal` money | Integer rials remove rounding bugs (PRD 3.2) |
| Real payment SDKs in the demo | The mock gateway is the demo's payment provider (OD-03) |
| Django signals for business rules | Hidden control flow makes ledger and state-machine bugs hard to trace |

---

## 11. Team Skills and Learning Plan

| Skill | Needed by | Quick way to learn |
|---|---|---|
| Python and Django basics | Week 1 | Official Django tutorial |
| SQL transactions and locks | Week 3 | Read about `SELECT ... FOR UPDATE`, `SKIP LOCKED`, partial indexes; run the week 1 spike tests |
| HTMX basics | Week 2 | Official HTMX docs |
| Bootstrap RTL | Week 1 | Official Bootstrap RTL page |
| pytest with a real database and threads | Week 3 | pytest-django docs on `transactional_db` |
| Docker Compose | Week 1 | One person sets it up; others use it |

---

## 12. References

- Django release and support dates: https://endoflife.date/django
- PostgreSQL release and support dates: https://endoflife.date/postgresql
- Python release and support dates: https://endoflife.date/python
- Django download and release notes: https://www.djangoproject.com/download/

---

*End of document. Update the versions table and the lockfile if the stack changes, and keep this file consistent with the architecture and the PRD.*
