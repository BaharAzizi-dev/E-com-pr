# PRESENTATION_NOTES.md — Dorm Marketplace

Prepared for: a student who must defend this project in front of a professor who
questions like an investor.
Based on: the actual state of the code as audited on 19 Nov 2026 (see `AUDIT.md`).
**Rule used throughout: no exaggeration. If it isn't built, we say it isn't built.**

---

## 1. The 1-minute elevator pitch

> **Problem:** Students who run small businesses from their dorm rooms — home food,
> cosmetics, handmade goods — sell through chaotic Telegram groups and Instagram DMs.
> There's no trust: the buyer pays first and hopes, the seller ships first and hopes,
> and nobody can prove what was agreed.
>
> **Users:** student sellers and student buyers inside one university dormitory.
>
> **Solution:** *Dorm Marketplace* — a small marketplace where students browse and buy
> from verified dorm sellers, **pay online**, and collect **in person**. The platform
> holds the money in **escrow**: the seller only gets paid after the buyer confirms
> receipt, and the platform keeps a **5% commission** on completed sales. Because
> payment happens before handover, neither side has to trust a stranger — the system
> holds the money and the rules.
>
> **Status:** the foundation is real and tested — OTP login, seller approval, catalog,
> stock management, a full database schema with financial constraints — while the
> money-flow half (cart → checkout → payment → ledger → payout) is designed in detail
> and not yet coded.

---

## 2. Tech stack, and WHY each choice was reasonable

| Piece | What it is (plain) | Why it's a reasonable choice |
|---|---|---|
| **Python 3.13** | The programming language | Current, well-supported until 2029, and the whole team works in one language |
| **Django 6.1.3** | The web framework (builds pages, handles login, DB) | Gives us auth, sessions, CSRF, an ORM and migrations for free — a small team gets security basics without writing them from scratch |
| **PostgreSQL 17/18** | The database | The project's core promises (no overselling, locked rows during payment, check constraints like `stock_reserved ≤ stock_on_hand`) *require* a real transactional database; SQLite literally cannot do this |
| **Django templates + a little JS** | Server-rendered HTML pages | One codebase, right-to-left Persian and Jalali dates handled once, no separate API to keep in sync — fastest correct path for a 12-week student project |
| **Raw SQL migrations** | The schema is created by SQL inside Django migrations | Some rules (partial unique indexes, append-only triggers, zero-sum ledger checks) can only be expressed in SQL, so the database itself enforces them — not just the code |
| **APScheduler** | The background-job runner (`run_scheduler`) | We need timed jobs (expire reservations, auto-complete orders) but 50 orders/day doesn't justify Redis + Celery — one small process is easier to run and demo |
| **Pillow** | Image processing library | Re-encodes every uploaded photo (strips hidden metadata), enforces size/pixel limits — prevents the classic malicious-file upload attack |
| **pytest + pytest-django** | The test framework | Runs the suite against a real PostgreSQL, exactly like production, so tests catch concurrency/SQL issues that an in-memory fake would hide |
| **GitHub Actions CI** | Automatic tests on every push | The "tests actually run" proof; the workflow file exists and runs migrate + pytest against a real PostgreSQL service |
| **HMAC-hashed OTP instead of passwords** | Login = phone + one-time code | No password database to leak; codes are stored hashed, expire in 2 minutes, and lock after 5 wrong tries |

*Honest note if asked:* the design doc proposed Django **5.2 LTS**; the built project
uses **6.1.3**. That's a documented drift — flag it rather than hide it.

---

## 3. Architecture overview in simple words

Imagine one building (a **modular monolith** — one program, clearly separated rooms):

1. **The lobby (presentation):** HTML pages rendered by the server. Buyer pages,
   seller pages, admin pages. Persian, right-to-left.
2. **The rooms (apps):**
   - `accounts` — who are you? phone → OTP → session; roles (buyer / seller / admin).
   - `catalog` — stores, products, images, search, seller applications.
   - `core` — the shared floor: the custom user model, the audit log, the raw database
     schema, Persian/Jalali formatting, the scheduler, the Dev Inbox.
3. **The vault (database):** PostgreSQL holds *everything*, including rules the
   database itself enforces — e.g. a CHECK that reserved stock can never exceed real
   stock, and triggers that make the audit log and ledger **impossible to edit or
   delete**.
4. **The safe (designed, not yet built):** orders, payments, the double-entry ledger,
   wallets, payouts. Their *tables and constraints already exist in the database*
   (29 tables, all verified), but the code that writes to them is the next phase.

**The money story (built as design, to be coded):**
```
Buyer pays → platform holds the money (escrow)
          → order completed (buyer taps "Received") → seller's wallet: pending → available
          → seller asks for payout → admin pays by bank and records the reference
Platform keeps 5% commission (only on completed orders; refunds reverse it).
```
Every money movement must be a **balanced double-entry ledger transaction** (all
entries sum to zero), written in the same database transaction as the state change —
so the books can never disagree with reality.

---

## 4. Answers to likely questions

**Q: How do you do version control?**
Git, one `main` branch, 4 phase-sized commits, `.gitignore` that keeps `.env` and
uploads out (verified: no secrets were ever committed). *Honest gap:* our written rule
(`BRANCHING.md`) says feature branches + pull requests, but so far everything went
straight to `main` with no PRs, and there's no GitHub remote yet — so our CI workflow
has likely never actually run. That's on the fix list first.

**Q: What's your testing strategy?**
Three layers exist in the test files: unit tests (Persian formatting, settings),
integration tests through the real HTTP views against a real PostgreSQL (seller
application flow, image-upload security, isolation between sellers), and security tests
(XSS escaping, CSRF enforcement). Concurrency tests (the "100 simultaneous buyers of
the last unit" test T-02) are **planned but not written yet** — they gate our "stock"
milestone.

**Q: How do I run the tests?**
```powershell
.venv\Scripts\python.exe -m pytest            # 23 passed
.venv\Scripts\python.exe manage.py test       # 30 tests OK
```
Both were run and pass today. *Known issue we found in the audit:* the pytest config
doesn't collect 7 of the auth tests, so `pytest` shows 23 while Django's runner shows
30 — we know about it and it's on the fix list.

**Q: How do you deploy?**
Currently: one laptop — PostgreSQL + `manage.py runserver` + `manage.py run_scheduler`.
That is deliberately enough for the PRD's demo mode (50 orders/day, one campus).
Next step: push to GitHub (activates existing CI) and add the `docker-compose.yml`
already sketched in our tech-stack doc, so anyone can clone and run in one command.
No Docker/hosting config exists *today* — that's honest status, not a plan we pretend
is done.

**Q: Is it secure?**
On the implemented surface: OTP login (hashed codes, 2-minute expiry, 5-attempt lock,
per-phone and per-IP rate limits), server-side session cookies, CSRF on every POST,
role checks on every admin/seller endpoint, ownership filtering (seller A can never
read seller B's data), parameterized SQL everywhere (no injection), auto-escaped
templates (XSS test passes), image uploads content-verified and stored outside the web
root, audit log physically immutable at the database level. *Not yet:* HTTPS (local
only), encryption of national ID/IBAN (feature not built), and the payment-security
tests (forged/duplicate callbacks) — because payments aren't built yet.

**Q: Will it scale?**
It doesn't need to: the PRD targets one campus, ~500 users, ≤50 orders/day. The design
chose a single server and a single database *on purpose* (documented decision AD-01),
with row locks and atomic SQL statements so correctness never depends on load. If we
needed more: more web workers behind a reverse proxy is the natural next step; the
scheduler stays a single process.

**Q: Show me the database design.**
29 tables created by raw SQL with real constraints — I can show them in `psql`:
`CHECK(0 <= stock_reserved <= stock_on_hand)`, one-`paid`-payment-per-order partial
unique index, one-open-payout-per-seller index, unique idempotency keys on orders and
refunds, `A = S + C + B` money-split invariant on every order, append-only triggers on
the audit log and ledger, and a deferred trigger that refuses to commit any ledger
transaction whose entries don't sum to zero. All verified live during the audit.

**Q: What's done vs planned?**
Done and tested: project setup/CI/config, OTP login + roles + audit log, seller
application with admin approval, categories/home/search/product pages, store and
product management with stock tracking, secure image uploads.
Designed but not coded: cart, checkout, payment adapter + mock gateway, background
jobs, order fulfilment, refunds, wallet/payouts, reports, demo tooling.
The checklist and our own audit agree on this split.

**Q: What are the biggest risks?**
1. Schedule — the entire money-flow half is still to build (it's the demo's core story).
2. The demo seed script is a stub, so there's no admin/seller demo data yet.
3. No committed branching/PR discipline and CI never verified as passing.
4. Single-developer knowledge concentration — docs are strong, but the code is AI-assisted
   and the team must be able to explain every line (see AUDIT.md for what's real).

**Q: How does it make money?**
5% commission (`commission_bps = 500`, seeded in the database, admin-changeable) on
completed orders, plus an optional buyer service fee that defaults to 0%. Worked
example from the PRD: a 1,200,000-rial order → 60,000 rials commission, of which the
platform nets ~48,000 after the (mock) gateway fee. Profitability is protected by a
minimum order of 100,000 rials so commission always covers the gateway fee.

---

## 5. 15 hard questions an investor might ask — honest answers

1. **"Is this live?"** — No. It runs locally in "mock payment" demo mode. No real
   money, no real bank, no real SMS. That's by design for a student project.
2. **"How many users does it have?"** — Zero real users. There are 4 test user rows in
   my local database from running the tests. Nothing more.
3. **"Can I buy something with it right now?"** — Not yet. Browsing, search, seller
   sign-up and product management work; the cart and checkout are the next build phase.
4. **"Where's the payment code?"** — Not written. The *interface*, the mock-gateway
   design, and the database tables/constraints for payments exist; the code that calls
   a gateway does not.
5. **"What if two students buy the last item at once?"** — The design (one atomic SQL
   statement, enforced by a DB CHECK) prevents overselling, and there's a plan for a
   100-run concurrency test — but **that test is not written yet**, so I can't claim
   it's proven.
6. **"Is my money safe in this system?"** — In demo mode no real money exists. In the
   design, yes: money moves only through a double-entry ledger that must balance to
   zero or the whole transaction rolls back — but that code isn't built yet.
7. **"Who can see my data?"** — Sellers see only their own store/products/orders
   (tested); the dorm building is hidden from everyone except admins (tested); phone
   numbers never appear on public pages.
8. **"What's your test coverage?"** — 30 tests pass (23 in pytest, 7 more that pytest
   currently misses — a bug we found and reported). I can't give you a line-coverage
   percentage; we don't measure that yet.
9. **"Do you have CI/CD?"** — CI yes (GitHub Actions: real PostgreSQL, migrate, test
   on every push). CD (automatic deployment) no — nothing is deployed anywhere.
   Also, with no GitHub remote, CI has never actually executed — we verified the same
   commands pass locally instead.
10. **"What's your git history like?"** — 4 commits, one branch, sensible phase
    messages, no secrets ever committed. Weaknesses: no pull requests despite our own
    written rule, and 12 files of finished work currently sitting uncommitted.
11. **"What happens if the payment provider is down mid-transaction?"** — In design:
    the reservation is released, the order cancelled with a clear message, and a
    reconciliation job recovers lost callbacks. In code: not implemented yet.
12. **"Can the admin steal from the ledger?"** — The ledger and audit log have database
    triggers that reject any UPDATE/DELETE/TRUNCATE (verified live), and every admin
    action requires a written reason. What's missing: two-admin separation of duties.
13. **"Why is half the checklist unticked?"** — Because the project is ~4 weeks into a
    12-week plan and we tick only what works end-to-end with evidence. The honest
    ratio: 3 of 14 checklist sections have code (one partial), the rest is designed.
14. **"What would you do first with more time?"** — In order: (a) commit the pending
    work + activate CI on GitHub, (b) fix the test-collection bug so all 30 tests run
    in CI, (c) write the demo seed so an admin can log in, (d) build cart → checkout →
    mock payment → ledger, since that's the demo's spine.
15. **"How much of this did you write yourself?"** — I'll be straight: much of this
    codebase was generated with AI assistance. I can explain every line of what's
    built (OTP flow, catalog, constraints), the documentation set (PRD, architecture,
    database design) is thorough, and this audit file (`AUDIT.md`) is my honest map of
    what's real versus planned. The design work is defensible; the remaining risk is
    that I must be able to defend the code itself, question by question.

---

## 6. Suggested 30-second closing line

> "What you're seeing is the verified foundation: a real PostgreSQL schema with
> financial-grade constraints, tested OTP authentication, and a working seller
> onboarding flow — with the payment and ledger architecture fully designed and
> specified down to the SQL. The next milestone is the money flow, and our gate says
> we don't call it done until the 100-run concurrency test and the balanced-ledger
> tests pass."
