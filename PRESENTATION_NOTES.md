# PRESENTATION_NOTES.md — Dorm Marketplace

Prepared for: a student who must defend this project in front of a professor who
questions like an investor.
Prepared on: **3 Dec 2026**.
Based on: the repository and a fresh verification run on 2 Dec 2026 (tests, ruff,
Django checks, a fresh seeded database, OTP login for all three roles, DB guards and a
backup/restore test). See `AUDIT.md` and the top of `PROGRESS.md`.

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
> **Status:** the foundation is real and tested — OTP login for all three roles, seller
> approval, catalog, stock management, demo seed data, a full database schema with
> financial constraints, JSON logging, backup/restore and a rules page. The money-flow
> half (cart → checkout → payment → ledger → payout) is designed in detail and **not yet
> coded**.

---

## 2. Tech stack, and WHY each choice was reasonable

| Piece | What it is (plain) | Why it is a reasonable choice |
|---|---|---|
| **Python 3.13.5** | The programming language | Current, well-supported, and the whole project is in one language |
| **Django 6.1.3** | The web framework (pages, login, database access) | Gives auth, sessions, CSRF, an ORM and migrations for free — a small team gets security basics without writing them from scratch |
| **PostgreSQL 18.6** | The database | The core promises (no overselling, locked rows during payment, check constraints like `stock_reserved ≤ stock_on_hand`) need a real transactional database; SQLite cannot do this correctly |
| **Django templates + a little JS** | Server-rendered HTML | One codebase; right-to-left Persian and Jalali dates are handled once; no separate API to keep in sync |
| **Raw SQL migrations** | The schema is created by SQL inside Django migrations | Some rules (partial unique indexes, append-only triggers, zero-sum ledger checks) can only be expressed in SQL, so the database enforces them, not just the app |
| **APScheduler** | The background-job runner (`run_scheduler`) | Timed jobs are needed (expire reservations, auto-complete orders), but 50 orders/day does not justify Redis + Celery |
| **Pillow** | Image processing | Re-encodes every uploaded photo (strips hidden metadata) and enforces size/pixel limits — blocks the classic malicious-file upload |
| **pytest + pytest-django** | The test framework | Runs the suite against a real PostgreSQL, so SQL and constraint behaviour is exercised |
| **GitHub Actions CI** | Automatic checks on push/PR | The workflow file exists and runs ruff, Django checks, migration drift, migrate and pytest — but it has **never executed** because there is no remote |
| **HMAC-hashed OTP instead of passwords** | Login = phone + one-time code | No password database to leak; codes are stored hashed, expire in 2 minutes, and lock after 5 wrong tries |

### Django 6.1.3 instead of the LTS named in the design

The design document (`tech-stack.md`) names **Django 5.2 LTS**; the built project uses
**Django 6.1.3** (`requirements.txt`). This is a real, documented drift.

Why it happened: the environment already had 6.1.3 installed when the project was built,
and the project was developed against it. It is not hidden — it is listed here and in
`AUDIT.md`.

What moving to LTS 5.2 would take: pin `Django==5.2.x` in `requirements.txt`, rebuild the
virtual environment, run `manage.py check`, `makemigrations --check`, the full 92-test
suite and the seed/restore checks, then fix any API or template differences. That has
**not** been attempted, so I cannot claim the project runs on 5.2 today.

---

## 3. Architecture overview in simple words

Imagine one building (a **modular monolith** — one program, clearly separated rooms):

1. **The lobby (presentation):** HTML pages rendered by the server. Buyer pages,
   seller pages, admin pages. Persian, right-to-left.
2. **The rooms (apps):**
   - `accounts` — who are you? phone → OTP → session; roles (buyer / seller / admin).
   - `catalog` — stores, products, images, search, seller applications.
   - `core` — the shared floor: the custom user model, the audit log, the raw database
     schema, Persian/Jalali formatting, the scheduler, the Dev Inbox, the startup guard.
3. **The vault (database):** PostgreSQL holds everything, including rules the database
   itself enforces — a CHECK that reserved stock can never exceed real stock, and triggers
   that make the audit log and ledger **impossible to edit or delete**.
4. **The safe (designed, not yet built):** orders, payments, the double-entry ledger,
   wallets, payouts. Their **tables and constraints already exist** (29 tables created by
   `core/migrations/0001_initial.py`), but the code that writes to them is not built.

**The money story (design, to be coded):**

```text
Buyer pays → platform holds the money (escrow)
          → order completed (buyer taps "Received") → seller wallet: pending → available
          → seller asks for payout → admin pays by bank and records the reference
Platform keeps 5% commission (only on completed orders; refunds reverse it).
```

Every money movement is designed as a **balanced double-entry ledger transaction** (all
entries sum to zero), written in the same database transaction as the state change.

---

## 4. Answers to likely questions

**Q: How do you do version control?**
Git, with **42 commits and 6 local branches** at the time of the 2 Dec check, plus the
documentation commits from this pass (`main`, `docs/truthful-update`,
`feat/demo-seed-runbook`, `feat/phase0-1-hardening`, `feat/repo-hygiene-ci-secrets`,
`feat/security-ops-a11y`). The `.gitignore` keeps `.env`, uploads and caches out;
`git log --all -- .env` is empty, so no `.env` was ever committed.
*Honest gaps:* there is **no remote**, so no pull request has ever been opened and
**CI has never actually run**. At the start of this pass `main` was **38 commits behind**
this branch (36 behind the inherited feature-branch tip) and did not contain this audit.
The written rule (`BRANCHING.md`) says feature branches + PRs; feature branches now exist,
but the PR/merge step is missing.

**Q: What is your testing strategy?**
Unit tests (Persian formatting, settings), integration tests through the real HTTP views
against a real PostgreSQL (OTP login, seller application flow, image-upload security,
session revocation, seller isolation) and security tests (XSS escaping, CSRF, startup
guard, log redaction). `pytest` and `manage.py test` both collect and pass **92 tests**.
Concurrency tests (the "100 simultaneous buyers of the last unit" test, T-02) are
**planned but not written** — they need the cart/reservation code, which is Phase 3.

**Q: How do I run the tests?**
```powershell
.venv\Scripts\python.exe -m pytest            # 92 passed, 1 expected Pillow warning
.venv\Scripts\python.exe manage.py test       # Found 92 tests; Ran 92; OK
.venv\Scripts\python.exe -m ruff check .      # All checks passed! (0 errors)
.venv\Scripts\python.exe manage.py check      # no issues
.venv\Scripts\python.exe manage.py makemigrations --check --dry-run   # No changes detected
```
These were re-run on 2026-12-02. The two runners now see the same 92 tests (the old
pytest/Django mismatch was fixed).

**Q: How do you deploy?**
Today: one laptop — PostgreSQL + `manage.py runserver` (and `run_scheduler` only when
real jobs exist). That is deliberately enough for the PRD's demo mode (one campus,
≤50 orders/day). Next step: push to GitHub (activates the existing CI) and add the
`docker-compose.yml` sketched in the tech-stack doc. No Docker/hosting config exists
today — that is status, not a plan we pretend is done.

**Q: Is it secure?**
On the implemented surface: OTP login (hashed codes, 2-minute expiry, 5-attempt lock,
per-phone and per-IP rate limits), server-side session cookies, session revocation,
CSRF on every POST, role checks on every admin/seller endpoint, seller ownership
filtering, parameterized SQL, auto-escaped templates, image uploads content-verified and
stored outside the web root, JSON logs with phone/card/OTP redaction, HTTPS redirect +
one-year HSTS + secure cookies outside DEBUG, a startup guard that refuses live mode with
mock/demo switches, an append-only audit log and an append-only ledger, and a passing
backup/restore test. *Not yet:* real payment-callback security (payments are not built),
IBAN/national-ID encryption (Phase 8), and a real browser/keyboard/screen-reader audit.
There is no penetration test — I could not verify that claim.

**Q: Will it scale?**
It does not need to: the PRD targets one campus, roughly 500 users and ≤50 orders/day.
The design chose a single server and a single database on purpose (documented decision
AD-01), with row locks and atomic SQL so correctness never depends on load. If load grows,
more web workers behind a reverse proxy is the natural next step; the scheduler should
stay a single process.

**Q: Show me the database design.**
29 tables are created by raw SQL in `core/migrations/0001_initial.py`. I can show these
guards in `psql` with `scripts\check_db_guards.sql`:
`CHECK(0 <= stock_reserved <= stock_on_hand)`, one-`paid`-payment-per-order partial unique
index, one-open-payout-per-seller index, unique idempotency keys on orders and refunds,
the `A = S + C + B` money-split invariant, append-only triggers on the audit log and
ledger, and a deferred trigger that refuses to commit an unbalanced ledger transaction.
The guards were checked live on 2026-12-02. The application code that would write those
financial rows does not exist yet.

**Q: What is done vs planned?**
Done and tested: setup + config, OTP login and roles, audit log + append-only triggers,
seller application and admin approval, categories/home/search/product pages, store and
product management with stock tracking, secure image uploads, session revocation, demo
seed data, JSON logging, rules page, HTTPS/HSTS settings, backup/restore scripts, and
Jalali/toman template filters.
Designed but not coded: cart, checkout, payment adapter + mock gateway, background jobs,
order fulfilment, refunds, wallet/payouts, reports and Demo Controls.
The checklist and audit agree on this split. Gate G1 (login) is met for all three roles;
G2 (stock), G3 (payment) and G4 (demo) are not.

**Q: What are the biggest risks?**
1. Schedule — the entire money-flow half is still to build; it is the demo's core story.
2. No remote/PR/CI — the work is committed locally but not pushed or reviewed; CI has
   never actually run.
3. The demo cannot run end to end yet: after login/catalog/seller approval, steps 2–11
   of `DEMO_RUNBOOK.md` need cart/payment/order/refund/wallet code that does not exist.
4. Small correctness/documentation gaps: role mismatch returns 404 while AC-01 asks for
   403; `schema.sql` declares a `mock_gateway` table that no migration creates; phone
   width and accessibility are only marker-tested.
5. Knowledge concentration — much of the code was AI-assisted. The honest position is
   that the student has reviewed the parts being presented, not that every line is
   memorized.

**Q: How does it make money?**
5% commission (`commission_bps = 500`, seeded in the database) on completed orders, plus
an optional buyer service fee that defaults to 0%. The PRD's worked example is a
1,200,000-rial order → 60,000 rials commission before the gateway fee. The minimum order
is 100,000 rials. These are **design values, not verified market data** — the business
questions below must be answered by the owner.

---

## 5. 15 hard questions an investor might ask — honest answers

1. **"Is this live?"** — No. It runs locally in "mock payment" demo mode. No real money,
   no real bank, no real SMS. That is by design for a student project.
2. **"How many users does it have?"** — Zero real users. There is no usage data. The demo
   seed creates 8 accounts on a **fresh** database (two admin-mode demo accounts, three
   buyers, three sellers, one pending seller); the runbook's earlier 9 was because three
   buyer rows already existed from manual testing. Neither number is a real user count.
3. **"Can I buy something with it right now?"** — Not yet. Browsing, search, OTP login,
   seller sign-up and product management work; cart and checkout are the next build phase.
4. **"Where is the payment code?"** — Not written. The interface, mock-gateway design and
   database tables/constraints are specified; the code that calls a gateway does not exist.
5. **"What if two students buy the last item at once?"** — The design uses one atomic SQL
   statement and a DB CHECK to prevent overselling, and plan T-02 would run it 100 times —
   but **that test is not written yet**, so I cannot claim it is proven.
6. **"Is my money safe in this system?"** — In demo mode no real money exists. In the
   design, money moves only through a balanced double-entry ledger; the tables and
   triggers exist, but the posting code is not built.
7. **"Who can see my data?"** — Sellers see only their own store/products (tested); the
   dorm building is hidden from everyone except admins (tested); public templates contain
   no phone/room/identity fields (checked on 2026-12-02). This is a code/template check,
   not a penetration test.
8. **"What is your test coverage?"** — 92 tests pass; both runners agree. I cannot give a
   line-coverage percentage because it is not measured.
9. **"Do you have CI/CD?"** — A CI workflow file exists (real PostgreSQL, ruff, Django
   checks, migration drift, migrate, pytest on push/PR to `main`), but it has **never
   executed** because there is no remote. CD (automatic deployment) does not exist.
10. **"What is your git history like?"** — 42 commits and 6 local branches at the 2 Dec
    check, plus the documentation commits from this pass; focused messages, no secrets
    ever committed, clean tree at the start of this pass. Weaknesses: no remote, no PRs,
    and at that check `main` was 38 commits behind this branch.
11. **"What happens if the payment provider is down mid-transaction?"** — In design: the
    reservation is released, the order cancelled with a clear message, and a
    reconciliation job recovers lost callbacks. In code: not implemented yet.
12. **"Can the admin steal from the ledger?"** — The ledger and audit log have database
    triggers that reject UPDATE/DELETE/TRUNCATE (checked live), and admin/security actions
    use an explicit `requires_reason=True` audit contract. Missing: two-admin separation
    of duties and the financial actions themselves.
13. **"Why is so much of the checklist unticked?"** — Because only what works end to end
    is ticked. Phases 0–2 and parts of the cross-cutting section have code; Phases 3–9 are
    designed but have no application code. I am not claiming a timeline or a percentage
    of a plan that I could not verify.
14. **"What would you do first with more time?"** — (a) add a remote, push this branch,
    open a PR and let CI run; (b) close the small correctness gaps (AC-01 403-vs-404 and
    the `mock_gateway` schema drift); (c) build Phase 3 cart + atomic reservation and pass
    T-02; (d) build checkout → mock payment → ledger, the demo's spine.
15. **"How much of this did you write yourself?"** — Much of the codebase was generated
    with AI assistance, and I will say that plainly. I have reviewed the parts I intend to
    present — OTP login, catalog, seller approval, database constraints, the backup/restore
    path and this audit — and I can explain those flows and why they are built this way.
    I do **not** claim to have memorized every line, and I could not verify claims about
    code I have not reviewed.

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

## 7. Live demo script (from `DEMO_RUNBOOK.md`, current state only)

Run every command from the repository root in PowerShell. `PAYMENT_MODE` must be `mock`.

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

```powershell
.venv\Scripts\python.exe manage.py migrate --noinput
.venv\Scripts\python.exe manage.py seed_demo
```

Expected seed output on a fresh database:
`users=8 categories=4 seller_profiles=3 stores=2 products=8`. Run it a second time and
show `created this run: none` to prove idempotency.

Start the server (blocks; use a second terminal):

```powershell
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Do **not** start `run_scheduler` for the current demo: it starts with 0 jobs. If asked,
say the real jobs are Phase 5 and `JOBS` is deliberately empty.

### The clicks (what can actually be shown today)

1. Open `http://127.0.0.1:8000/` → show the Persian RTL home page, search and categories.
2. Go to `http://127.0.0.1:8000/accounts/otp/request/` → enter **09000000000** (admin)
   → submit.
3. Go to `http://127.0.0.1:8000/dev/inbox/` → read the newest code.
4. Open `http://127.0.0.1:8000/accounts/otp/verify/?phone=09000000000` → enter the code
   → you land on `/`. Open `/manage/seller-applications/` → show the pending seller
   **09000000013** and approve it (mandatory reason).
5. Log out. Repeat the OTP flow with **09000000011** (seller) → open `/sell/products/`
   → show stock on hand vs reserved and create/edit a product.
6. Log out. Repeat with **09000000001** (buyer) → show the home page and search.
7. Show `/rules/` (privacy/cancellation notice) and the admin session page.
8. Stop at the disabled cart button: the product page says the cart is the next phase.

**What cannot be shown yet (say so plainly):** add-to-cart, checkout, payment, mock
gateway, order states, ledger, refunds, wallet, payouts, reports and Demo Controls. Those
are Phases 3–9 and are **BLOCKED**.

### Evidence commands to finish

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe manage.py test
.venv\Scripts\python.exe -m ruff check .
```

```powershell
$env:PGPASSWORD = ((Get-Content .env | Where-Object { $_ -match '^DB_PASSWORD=' }) -replace '^DB_PASSWORD=', '')
psql -h localhost -p 5432 -U postgres -d dorm_marketplace -v ON_ERROR_STOP=1 -f scripts\check_db_guards.sql
Remove-Item Env:\PGPASSWORD
```

```powershell
& .\scripts\test_restore.ps1
```

Expected restore line:
`PASS: backup -> restore -> verify (39 tables, 8 system_setting rows).`
Run the script with `&`, not with redirected stderr; redirecting makes PowerShell treat a
harmless `dropdb ... does not exist, skipping` NOTICE as a failure.

---

## 8. Suggested 30-second closing line

> "What you are seeing is the verified foundation: a real PostgreSQL schema with
> financial-grade constraints, tested OTP authentication for all three roles, a working
> seller-onboarding and catalog flow, demo seed data, and backup/restore evidence. The
> money-flow half — cart, checkout, payment, ledger and payouts — is designed but not yet
> built, and I am not calling it done until the 100-run concurrency test and the
> balanced-ledger tests pass."
