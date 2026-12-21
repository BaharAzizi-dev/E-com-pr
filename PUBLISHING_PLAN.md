# Publishing Plan — public website with a sandbox-only payment gateway

**Status:** planning/audit document only. No application code was changed.
**Audience:** the site owner (not a developer). Everything below is explained in
plain language, with `file:line` references so any claim can be checked.
**Short version:** the repository today has exactly one working money mode:
**mock** (the demo). A public website with real visitors cannot be run safely
in the current state — not because of one bug, but because four things are
deliberately demo-only: **login SMS**, **the admin bootstrap**, **the payment
gateway adapter**, and **production hosting plumbing**. This plan separates
what must be built to publish *at all* from what must be built to accept *real
money*. Provider prices, provider APIs and legal conclusions are **not**
written here; where I could not verify something I say so explicitly.

---

## 0. What this step checked

Verified on branch `feat/phase10-demo-hardening`, working tree clean:

| Check | Real observed result |
|---|---|
| `git status` | `On branch feat/phase10-demo-hardening` / `nothing to commit, working tree clean` |
| `git log --oneline -n 5` | head `570ec86 docs: add publishing plan and sandbox gateway audit`; then `0fb4c77 docs(phase10): add sandbox walkthrough and smoke script`; `3a584af docs(phase10): final verification, rehearsal sheet and truthful status`; `e59c648 docs(phase10): add human rehearsal sheet for PRD 12.7`; `0a1824c docs(phase10): record step 4 live-safety evidence and SEC-09 gap` |
| `pytest -q -s` | `439 passed, 1 warning, 494 subtests passed in 135.03s (0:02:15)`; the one warning is Pillow `DecompressionBombWarning` in `catalog/tests.py::ImageTests::test_reject_bad_images` |
| `manage.py test` | `Ran 439 tests in 117.549s`, `OK`; printed `COLD START (HTTP-only): ... total=17.02s`, `AC-03 result: 20/20 ...`, `T-02 result: 100/100 ...` |
| `ruff check .` | `All checks passed!` |
| `manage.py check` | `System check identified 1 issue (0 silenced)` — only warning `core.W001`: `PAYOUT_ENCRYPTION_KEY is missing` |
| `makemigrations --check --dry-run` | `No changes detected` (same `core.W001` warning) |

`SANDBOX_WALKTHROUGH.md` and `scripts/sandbox_smoke.py` are tracked and were already
committed together as `0fb4c77 docs(phase10): add sandbox walkthrough and smoke
script`; nothing needed committing for them in this run. No `.env` or secret was
read, printed or committed.

---

## 1. (a) Payment modes: what `PAYMENT_MODE=sandbox` does today

### 1.1 The honest answer

**`PAYMENT_MODE=sandbox` does nothing today — the app refuses to start with
it.** There is **no** sandbox adapter and **no** live adapter. The only real
adapter is the in-process **mock** gateway.

Evidence:

- The PRD lists three modes — `mock | sandbox | live` — in `PRD.md:701`
  (§12.1) and the database `payment.provider` column allows
  `'mock','sandbox','live'` (`core/migrations/0001_initial.py`).
- The code only accepts two. `core/startup.py:32`:
  `VALID_PAYMENT_MODES = ('mock', 'live')`. The startup guard
  (`core/startup.py:35-71`) raises `ImproperlyConfigured` for anything else
  (`PAYMENT_MODE must be one of ('mock', 'live'); got 'sandbox'`). It runs from
  `core/apps.py:15` on every start (web server, WSGI, management commands).
- Adapter selection `payments/gateway.py:127-143`: `mock` → `MockGateway`
  (`payments/mock_gateway.py:20-49`); `live` → `UnavailableGateway`
  (`payments/gateway.py:94-125`), whose every method raises
  `GatewayUnavailable`; any other value raises `GatewayUnavailable`.
- So in `live` mode checkout fails honestly, before any order is created:
  `orders/checkout.py:405-412` catches the gateway error and shows the fixed
  message `پرداخت موقتاً در دسترس نیست؛ لطفاً کمی بعد دوباره تلاش کنید.`
  (`orders/checkout.py:64-66`). Callback verification, reconciliation and
  refunds also call `get_gateway()` (`payments/verify.py:224`,
  `payments/reconciliation.py:124,193`, `refunds/services.py:311`) and get the
  refusing adapter.
- `orders/checkout.py:207-213` maps the provider column as `mock` → `mock`,
  everything else → `live`; there is no `sandbox` branch.
- Tests that pin this behaviour: `core/tests_startup.py` (`test_live_mode_refuses_*`,
  `test_an_unknown_payment_mode_is_refused`, `test_app_ready_runs_the_guard`),
  `payments/tests_gateway.py` (`test_live_mode_returns_an_adapter_that_refuses_every_call`,
  `test_an_unknown_mode_is_refused_not_silently_mocked`,
  `test_no_app_module_imports_a_concrete_adapter`), and
  `core/tests_live_safety.py:39-151` (live startup refusals, every mock / Dev
  Inbox / Demo Controls / reset route returns 404 in live, and live pages never
  read `demo.setting`).

**What this means for your sentence "publish the website and use a sandbox only
for the payment gateway":** there are two different things people call
"sandbox":
1. **This repo's mock gateway** (`PAYMENT_MODE=mock`, the demo buttons S1–S12,
   no real money, no card fields). It works today but is only safe on a private
   demo machine, because login codes appear on a public web page (`/dev/inbox/`)
   and there is no real SMS.
2. **A payment provider's official test/sandbox environment** (a real adapter
   configured with the provider's test merchant credentials). It does **not
   exist** in this repo; it needs the work in 1.2. Whether your chosen provider
   even offers a sandbox, and on what terms, is **unverified** — see Appendix A
   PV-10 in `PRD.md:905`; ask the provider (question list in section 5).

You must tell me which of these two you mean (question Q1 in section 6).

### 1.2 What a real adapter needs behind the existing interface

The interface is already defined and tested: `payments/gateway.py:65-91`
(abstract methods) and `payments/gateway.py:26-63` (result objects). A new
adapter must implement **five** methods (the PRD names four; `inquire_refund`
is the inquiry half of refund, added for delayed refunds):

| Method | Input | Must return | Used by |
|---|---|---|---|
| `create_payment` | `amount` (rials), `callback_url`, `order_id`, `description` | `authority`, `pay_url` | `orders/checkout.py:441-445` |
| `verify` | `authority`, `expected_amount` | `status` (`paid` / `not_paid` / `already_verified` / `error`), `ref_id`, `fee` (gateway fee in rials) | `payments/verify.py` server-to-server callback check |
| `inquire` | `authority` | `status` (`paid` / `failed` / `abandoned` / `pending`), `ref_id`, `fee` | lost-callback reconciliation `payments/reconciliation.py:124` |
| `refund` | `ref_id` (original payment reference), `amount`, `reason` | `status` (`success` / `pending` / `failed`), `refund_ref` | `refunds/services.py:311` |
| `inquire_refund` | `ref_id` | `status` (`success` / `pending` / `failed` / `not_found`), `refund_ref` | `refunds/services.py:311` polling |

In addition the repo needs:

1. **Registration in `get_gateway()`** (`payments/gateway.py:127-143`) for the
   chosen mode, with mode-specific settings read from environment variables
   (never the database, per NFR-09 `PRD.md:637`).
2. **A real HTTP client and timeouts** — `requirements.txt` has **no** HTTP
   client library (no `requests`, `httpx`, etc.); only Django, psycopg,
   APScheduler, Pillow, cryptography, pytest, ruff, playwright. The adapter
   needs a client, connect/read timeouts, retry policy and a way to map
   provider/network errors to `GatewayError` (so the existing compensation and
   "unknown" handling works: `orders/checkout.py:447-451`,
   `payments/verify.py`, `refunds/services.py`).
3. **Provider credentials/config** in environment variables (merchant id, API
   key, callback base/domain, sandbox-vs-production flag or URL); secrets never
   logged.
4. **If a separate `sandbox` mode is wanted:** add it to `VALID_PAYMENT_MODES`
   (`core/startup.py:32`), update `orders/checkout.py:207-213` to write
   `provider='sandbox'`, and add startup guard rules for it (the PRD says server
   logic is identical and only the adapter changes, `PRD.md:701`). Note that
   mock-only routes (`config/urls.py:36-43`), Dev Inbox (`config/urls.py:30-31`)
   and demo settings (`core/settings_reader.py:40-42`) are switched on only for
   `mock`, so they would be off in both `sandbox` and `live`.
5. **Contract tests** for the new adapter: amount mismatch, unpaid, duplicate
   verify, lost callback/inquire, refund success/pending/failed/not_found,
   timeout/malformed response, no card data stored or logged (SEC-07,
   `PRD.md:649`). The existing suite already tests the interface and the
   mock adapter (`payments/tests_gateway.py`, `payments/tests_mock_gateway.py`,
   `payments/tests_callback.py`) and can be reused as the contract.

### 1.3 What the startup guard requires

`validate_live_payment_mode` (`core/startup.py:35-71`) runs at app startup
(`core/apps.py:15`). Currently:

- **In any mode:** `PAYMENT_MODE` must be `mock` or `live`, otherwise the app
  refuses to start (`core/startup.py:47-51`).
- **In `live` mode it refuses to start if any of these is true:**
  - `SECRET_KEY` is empty or the default `dev-secret-key-change-in-production`
    (`core/startup.py:56-58`; default in `config/settings.py:12`);
  - `DEV_INBOX_ENABLED` is true (`core/startup.py:27-30,60-62`);
  - `MOCK_PAYMENT_GATEWAY_ENABLED` is true (`core/startup.py:27-30,60-62`);
  - any of `DEMO_RESERVATION_TTL_MIN`, `DEMO_SELLER_SLA_MIN`,
    `DEMO_AUTO_COMPLETE_MIN`, `MOCK_REFUND_MODE` is set non-empty
    (`core/startup.py:19-24,64-66`).
- **In `mock` mode** the guard returns early (`core/startup.py:52-53`); demo
  features and the default dev key are allowed.

**Gaps in the live guard (observed, not yet changed):**

- It does **not** check `DEBUG`: `config/settings.py:13` defaults
  `DEBUG=True`, and HTTPS redirect/HSTS/secure cookies are switched on only
  when `DEBUG` is off (`config/settings.py:22-25,116,120`). A live-mode start
  with `DJANGO_DEBUG` unset would run over plain HTTP settings. The operator
  must set `DJANGO_DEBUG=False`; better to make the live guard require it.
- It does **not** require `PAYOUT_ENCRYPTION_KEY`: missing/invalid key is only
  a startup log warning and the `core.W001` system-check warning
  (`core/startup.py:74-88`, `core/checks.py`). Payout details simply cannot be
  saved. For a live site this should be a startup failure.
- `MOCK_PAYMENT_GATEWAY_ENABLED` is defined (`config/settings.py:132-134`) and
  checked by the guard, but I found **no other code that reads it**; the mock
  routes are gated on `PAYMENT_MODE == 'mock'` only (`config/urls.py:36-37`).
- `ALLOWED_HOSTS` default is `localhost,127.0.0.1` (`config/settings.py:14`);
  it is not validated by the guard, Django itself rejects unknown hosts.

---

## 2. (b) Login: Dev Inbox must be off on a public site, and what replaces it

### 2.1 How login works today

- Login is phone + one-time code, no passwords (OD-01, `PRD.md:805`).
- Request: `POST /accounts/otp/request/` (`config/urls.py:20`,
  `accounts/views.py:31-56`) creates a challenge and always answers the same
  page (status 200) whether or not the number is known.
- `accounts/otp.py:59-103`: checks rate limits, writes a **hashed** code (HMAC
  with `SECRET_KEY` + phone, `accounts/otp.py:24-28`) to `otp_challenge` with a
  **2-minute expiry** (`accounts/otp.py:79`), a **60-second resend cooldown**
  (`accounts/otp.py:68-75`), request limits of **5 per phone per hour** and
  **10 per IP per hour** (`accounts/otp.py:63-66`). Verify limits are 10 per
  IP and 5 per phone per hour, with **5 wrong attempts** invalidating the code
  (`accounts/backends.py:26-61`). A first successful login auto-creates a
  `buyer` account (`accounts/backends.py:68-80`).
- **Delivery:** only inside `mock` mode, the plain code is also inserted into
  `demo.dev_inbox` (`accounts/otp.py:35-40,91-93`) and shown at `/dev/inbox/`
  (`core/dev_views.py:6-13`). That route exists only when
  `DEV_INBOX_ENABLED` is true (`config/urls.py:30-31`), and the view itself
  returns 404 unless `PAYMENT_MODE == 'mock'`. `DEV_INBOX_ENABLED` defaults to
  true only in mock mode and false otherwise (`config/settings.py:129-131`).
- **Outside mock mode, nothing sends the code.** `create_otp` simply returns it
  (`accounts/otp.py:91-103`) and the view discards the return value
  (`accounts/views.py:43`). There is **no SMS code anywhere in the repo** (I
  searched all non-test `.py` files for sms/provider names — zero matches) and
  no SMS library in `requirements.txt`. So in `live`/`sandbox` mode **no user
  can log in at all** until an SMS sender is built.
- **Warning you must understand:** if you publish the site in `mock` mode with
  `DEV_INBOX_ENABLED=true`, **anyone on the internet can read everyone's login
  codes**, including the seeded admin's (all seeded phone numbers are printed
  in the seed output and `SANDBOX_WALKTHROUGH.md`). That is not publishable for
  real users, even with fake money. Options: build a real SMS sender first, or
  keep mock mode on a private/access-restricted demo host and never on the open
  internet (and there is no code-level way to switch Dev Inbox off while keeping
  mock mode login working, because no other delivery exists).

### 2.2 What a real SMS provider integration needs

1. **An SMS adapter interface** (for example a `send_otp(phone, code)` service)
   called from `create_otp` only after the challenge is stored, and only when
   not in mock mode. Keep the existing rule that SMS is used **only for OTP**
   (OD-17, `PRD.md:813`). Failure handling: if the provider call fails, the
   user should get the same neutral response and the error must be logged
   without the phone number or code.
2. **Configuration in environment variables:** API key, sender line / template
   (pattern) id, base URL, timeout, and a switch between provider test mode and
   production. Never in the database or code.
3. **Rate limiting and abuse/cost control.** The app already limits requests
   (see 2.1), but two things matter on a public server:
   - `TRUSTED_PROXY_COUNT` defaults to `0` (`config/settings.py:122`) and the
     client IP is taken from `X-Forwarded-For` only when it is > 0
     (`accounts/mixins.py:22-32`). Behind a reverse proxy with the default 0,
     **every visitor has the proxy's IP**, so the "10 per IP per hour" limit
     becomes a global limit of 10 OTP requests per hour for the whole site. It
     must be set to the real number of proxies.
   - SMS costs money per message; public OTP endpoints attract abuse ("SMS
     pumping"). You may need a per-phone daily cap, a global cap/alerts, or a
     provider-side firewall. Provider features for this are **unverified**.
4. **Provider choice — options, not a recommendation.** Common Iranian SMS
   providers include (in no particular order) **Kavenegar, Ghasedak, SMS.ir,
   Melipayamak** and others. I have **not verified** any of their current
   prices, APIs, OTP "pattern" message rules, delivery rates, uptime, or
   whether they require business documents. Ask each provider (at least 2–3):
   - price per OTP/pattern SMS, package validity, minimum top-up, VAT;
   - whether OTP/pattern messages need pre-approval and how long it takes;
   - rate limits, delivery reports/webhooks, sender line requirements;
   - test-mode availability and whether test messages are free;
   - contract/identity documents needed for an individual or a business;
   - what happens on failed delivery and whether failed messages are billed.
5. **Tests:** a fake SMS backend in tests asserting the provider is called once
   with the right phone/code, that nothing is sent in mock mode except Dev
   Inbox, that provider failure does not leak the code or phone into logs, that
   the existing cooldown/attempt/rate-limit tests still pass, and that in
   `live` mode `/dev/inbox/` is 404 (already tested in
   `core/tests_live_safety.py:90`).
6. **Cost:** I cannot give a number; only the provider quotes can. The
   database already records every request attempt in `otp_challenge` /
   `otp_rate_counter`, so spend can be estimated after launch.

---

## 3. (c) Demo-only features that disappear outside mock mode, and replacements

| Demo-only thing (mock only) | Where it is switched off | What replaces it outside mock |
|---|---|---|
| `/dev/inbox/` login-code page | Route only registered if `DEV_INBOX_ENABLED` (`config/urls.py:30-31`), view 404 unless mock (`core/dev_views.py:6-8`), code written to it only in mock (`accounts/otp.py:91-93`) | **Nothing yet** — needs the real SMS sender in section 2.2 |
| Demo Controls `/demo/` (scenario selector, refund mode, timer overrides, "Run jobs now", forged callback, reset demo data) | Routes only in mock (`config/urls.py:42-43`, `core/demo_urls.py`); views re-check mode and admin role | **Nothing** — timers use the real defaults from `system_setting` (15 min reservation TTL, 12 h seller SLA, 48 h auto-complete; `core/sql/schema.sql` inserts in `core/migrations/0001_initial.py`); refund behaviour comes from the real gateway; jobs are driven only by the scheduler (`run_scheduler`) |
| Mock gateway `/mock-gateway/*` | Registered only in mock (`config/urls.py:36-37`, `payments/mock_urls.py`) | **Nothing yet** — needs the real (or provider-sandbox) adapter in section 1.2 |
| Demo timer/refund overrides (`DEMO_*`, `MOCK_REFUND_MODE`) | Refused at startup in live (`core/startup.py:19-24,64-66`); readers return defaults outside mock (`core/settings_reader.py:40-42,71-97,114-126`) | Real intervals: scheduler runs reservation expiry, seller SLA, auto-complete and refund polling every **60 s**, reconciliation every **300 s** (`core/management/commands/run_scheduler.py:45-51`) |
| Seeded demo accounts, categories, stores, products, wallets (`seed_demo`) | Command refuses to run unless `PAYMENT_MODE=mock` (`core/management/commands/seed_demo.py:162-169`) | **Nothing** — real users self-register by OTP; sellers register at `/sell/apply/` and are approved by an admin; categories are created by an admin at `/manage/categories/` (`catalog/urls.py:22-24`) |
| **How the first admin exists** | `seed_demo` is the **only** place in the repo that creates admin users/roles: `ADMINS` (`core/management/commands/seed_demo.py:33-36`) and `_ensure_user(..., ('buyer','admin'))` (`:174-176`, `:230-277`). I found no other non-test code that grants the `admin` role. Django's built-in admin site is not installed (`config/settings.py:27-44`), and the custom `User` model has `password = None` and `managed = False` over the hand-written `app_user` table (`core/models.py:7-22`), while admin pages check the `user_role` table via `role_required` (`accounts/permissions.py:8-18`) | **Nothing exists** — a new one-off management command (e.g. "create first admin for phone X with reason") is required. Do **not** rely on `createsuperuser`; it was not tested and would not grant the role. SEC-09 recommends at least two admins in live mode (`PRD.md:651`); nothing in code enforces two |
| "Mark paid (simulated)" payout | Library `wallet/services.py:475-535`: in mock an empty bank reference becomes `DEMO-<id>` and is written; in non-mock a bank reference is **required** and any reference starting with `DEMO-` is refused | Real bank transfer by the admin outside the system, then the admin types the real bank transfer reference. **There is no automated bank payout or payout API call** (payouts are manual by design, OD-04 `PRD.md:800`; the app only records the state/ledger) |
| One-click "Reset demo data" | Mock + admin only (`config/urls.py:42-43`, `core/demo_reset.py:1-20`) | **Nothing** — a live database is never reset; use DB backup/restore instead |
| Demo schemas/tables (`demo.dev_inbox`, `demo.setting`, `mock_gateway.mock_transaction`) | Migrations skip creation when `PAYMENT_MODE` is not `mock` at migrate time (`core/migrations/0002_create_demo_inbox.py:6-8`, `core/migrations/0003_create_demo_setting.py:6-8`, `payments/migrations/0001_create_mock_gateway.py:31-34`) — note they check the environment variable directly, so run `migrate` with `PAYMENT_MODE=live` (or sandbox) set | Not needed; live code never reads them (`core/tests_live_safety.py:154-218`) |
| Admin nav "کنترل‌های نمایش" link | Hidden unless `demo_mode` (`templates/base.html:102`) | Admin still sees the real admin pages: applications, orders, payouts, refunds, reports, audit log |

Things that **do not** disappear and stay the same in live/sandbox: OTP logic
and sessions, seller application/approval, catalog/cart/reservations, order
state machine, ledger/wallet/encryption, manual payout workflow, reports,
append-only Audit Log, security alerts. Security alert thresholds are project
design values (not PRD numbers): payout-detail changes > 3 per 24 h per seller,
failed payments > 3 per 24 h per buyer, refunds > 5 per 24 h platform-wide
(`core/alerts.py:14-18`); alerts are shown on `/manage/orders/`
(`templates/admin_orders.html:95-102`).

---

## 4. (d) Deployment checklist

This is what a public server would need. Items marked **GAP** are missing or
incomplete in the repository and would need code or configuration work.

### 4.1 Hosting type

- The app is a standard Django WSGI application (`config/wsgi.py`); an ASGI
  entry point also exists (`config/asgi.py`) but the stack is synchronous.
- **GAP:** `requirements.txt` has **no production web server** (no gunicorn,
  uvicorn, waitress, mod_wsgi) and **no static-file server** (no WhiteNoise).
  `manage.py runserver` is a development server and must not face the public
  internet.
- Plan: one server running a production WSGI server + one PostgreSQL database
  matches the PRD assumption (≈500 users, ≤50 orders/day, OD-18 `PRD.md:814`).
  Pick a reverse proxy (nginx/Caddy/IIS/other) for HTTPS termination and
  static files, or add a WSGI server and static solution to requirements.

### 4.2 HTTPS, HSTS and proxy awareness

- When `DJANGO_DEBUG=False`: HTTP→HTTPS redirect on, HSTS for 1 year including
  subdomains and preload, secure session/CSRF cookies
  (`config/settings.py:22-25,116,120`). SameSite=Lax, HttpOnly on.
- **GAP:** no `SECURE_PROXY_SSL_HEADER` is defined. If HTTPS is terminated at a
  reverse proxy and the proxy forwards plain HTTP to Django, Django will think
  the request is HTTP and redirect forever (or use wrong scheme). Either
  terminate TLS inside the WSGI server, or add the proxy header setting.
- **GAP:** `TRUSTED_PROXY_COUNT` must be set to the number of trusted proxies
  so client IPs (used by OTP/callback rate limits and audit IP) are real;
  default `0` (`config/settings.py:122`, `accounts/mixins.py:22-32`).
- **GAP:** `CSRF_TRUSTED_ORIGINS` is not set; if the public URL uses a scheme or
  proxy setup that changes the Origin, Django's CSRF check may reject forms
  until it is configured.
- `ALLOWED_HOSTS` must list the real domain (`DJANGO_ALLOWED_HOSTS`,
  `config/settings.py:14`).
- `DJANGO_DEBUG=False` must be set (not enforced by the live guard).
- Hosting/HTTPS certificate specifics (domain, certificate authority, server
  OS) are your decisions; I cannot verify any hosting provider's terms.

### 4.3 Secrets and `PAYOUT_ENCRYPTION_KEY`

- `.env` is gitignored (`.gitignore`); `.env.example` contains placeholders
  only. Copy and replace every placeholder on the server.
- Required secrets: `DJANGO_SECRET_KEY` (long random; default refused in live
  and when DEBUG is off, `config/settings.py:16-17`), `DB_PASSWORD`, provider
  API keys, `PAYOUT_ENCRYPTION_KEY` (Fernet key).
- `PAYOUT_ENCRYPTION_KEY` encrypts sellers' national ID and IBAN at rest
  (`wallet/crypto.py`); a missing/invalid key blocks saving/decrypting payout
  details and currently only produces warning `core.W001` (`core/checks.py`)
  and a startup warning (`core/startup.py:74-88`). **GAP / recommendation:**
  make it a hard startup failure in live mode.
- **Key custody:** if this key is lost, already-stored national IDs/IBANs
  cannot be decrypted (no recovery path, no rotation tool exists). Store it in
  a password manager/secret store separately from the database backup, and
  never commit or print it.
- Change of `DJANGO_SECRET_KEY` invalidates active sessions and pending OTP
  hashes (HMAC uses it, `accounts/otp.py:24-28`); that is acceptable during
  setup, just do it before launch.

### 4.4 PostgreSQL

- Connection settings from env (`config/settings.py:77-86`): `DB_NAME`,
  `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`.
- PostgreSQL is required (row locks, constraints, triggers, views — NFR-04
  `PRD.md:632`); don't substitute SQLite.
- Run migrations **with `PAYMENT_MODE=live` (or sandbox) in the environment**
  so demo/mock schemas are not created; then verify with
  `manage.py migrate --check` / `showmigrations`. Backup before migrating.
- Use a dedicated database role with only the rights it needs rather than the
  `postgres` superuser; `scripts/check_db_guards.sql` exists to verify the
  append-only triggers/guards are installed.
- The append-only triggers on ledger/audit live in the schema
  (`core/migrations/0001_initial.py`); never disable them.

### 4.5 `run_scheduler` as a separate always-on process

- Run `.venv\Scripts\python.exe manage.py run_scheduler` (or the Linux
  equivalent) **as its own supervised, always-on process**, independent of the
  web server. It is a blocking in-process scheduler
  (`core/management/commands/run_scheduler.py:69-83`) with **exactly one
  instance** — do not run it on multiple web workers or twice.
- Jobs and intervals (`run_scheduler.py:45-51`): `expire_reservations`,
  `enforce_seller_sla`, `auto_complete_orders`, `poll_refunds` every 60 s
  (live) and `reconcile_payments` every 300 s (live).
- If it stops: reservations never expire, unpaid orders stay open, seller SLA
  never triggers, orders never auto-complete, refunds awaiting gateway
  confirmation never finish, lost callbacks are never reconciled. Supervise it
  (systemd/Windows service/pm2/etc.) and alert on its exit.

### 4.6 Static files and private image storage

- CSS/fonts are served with Django's static tag (`templates/base.html:2,9-10`)
  from `static/` (`config/settings.py:95-96`). **GAP:** `STATIC_ROOT` is not
  configured and no production static server/WhiteNoise is installed, so with
  `DEBUG=False` the site would render without CSS/fonts until you either set
  `STATIC_ROOT`, run `collectstatic`, and let the reverse proxy serve it, or
  add WhiteNoise/another static solution.
- Product images: uploaded files are validated/re-encoded and stored under
  `PRIVATE_UPLOADS_ROOT` (`config/settings.py:98`, default `private_uploads/`,
  gitignored), and served through the app view `/images/<image_id>/`
  (`catalog/urls.py:10`, `catalog/views.py:465-483`). Image is public when
  product is active and store active; otherwise only admin/owning seller.
- **GAP:** `PRIVATE_UPLOADS_ROOT` must be a persistent directory on the server
  (not inside a deploy directory that gets replaced) with correct permissions,
  and it must be **included in backups** — the current database backup scripts
  do not copy uploads.

### 4.7 Backups and restore

- Existing scripts: `scripts/backup_db.ps1` (PostgreSQL custom-format
  `pg_dump`), `scripts/restore_db.ps1` (restores to a scratch DB by default;
  refuses to overwrite the configured DB without `-Force`),
  `scripts/test_backup_restore.ps1` and `scripts/test_restore.ps1`. The DB
  password is passed via `PGPASSWORD` and not printed.
- Needed for production: scheduled automated backups, copies **off the same
  server/disk**, a retention period, monitoring that backups succeed, and a
  **tested restore** on a schedule (PRD NFR-07 `PRD.md:635`). Back up both the
  database and `PRIVATE_UPLOADS_ROOT`.
- Note: the restore scripts are PowerShell — they run on Windows as-is; on
  Linux you would use `pg_dump`/`pg_restore` equivalents.

### 4.8 Logging and monitoring

- Logging is one JSON object per line to the console via Django's `LOGGING`
  (`config/settings.py:136-163`), with a request id and a redaction filter that
  masks Iranian mobile numbers, 16-digit card-like numbers and `otp/code=...`
  patterns (`core/logging_filters.py`). There is no file handler or log
  shipping configured — capture stdout/stderr in the process supervisor or a
  log collector, and rotate there.
- Business/audit events are in the database: `audit_log` (append-only via
  triggers), `payment_event`, `order_status_history`; security alerts are rows
  in `audit_log` with `security.alert.*` actions (`core/alerts.py`).
- **GAP:** alerts only appear on `/manage/orders/`; there is no email/SMS/push
  notification and no external monitoring. Someone must look at the admin
  pages or query `audit_log`; add uptime and error monitoring if you need to be
  told about failures.
- Operational checks: `manage.py check` (expect no warnings once
  `PAYOUT_ENCRYPTION_KEY` is set), `manage.py makemigrations --check --dry-run`
  (`No changes detected`), and run the test suite on the deployed commit.

---

## 5. (e) Open legal and business items from the PRD

All of these are in `PRD.md` §13 and Appendix A. **I am not a lawyer or
accountant and did not verify any legal or tax rule; treat the PRD text and
this plan as a list of questions for a qualified adviser and the payment
provider, not as conclusions.**

| Item | Where | What is open | Does it block a **sandbox-only** public site? |
|---|---|---|---|
| **OD-14** legal/tax owner, VAT, seller terms | `PRD.md:810,829-836` | Who holds the gateway account (individual student / registered business / partner)? How are commission and escrow treated for VAT/income/tax? What seller terms are needed? | Only partly: no real money means gateway/tax/escrow questions wait, but if real users register and sellers list goods, **privacy notice, terms and data-retention choices** (PRV-05/PRV-06, `PRD.md:663-664`) still matter. Get advice before real users or real money. |
| **OD-15** dormitory regulations | `PRD.md:811,838` | Which handover places and goods are allowed? Does dorm administration need to approve? Must be reflected on `/rules/` and in store delivery instructions. | **Yes for content, not for money:** if real students will use it, dorm rules/permission should be settled first. For an internal demo with fake data, no. |
| **PV-09** marketplace collecting funds for third parties | `PRD.md:904` | May a marketplace merchant collect on behalf of several sellers under Shaparak/central-bank rules and the provider contract? Is a special merchant type needed? The PRD itself flags "risk of suspension; blocks the escrow model if no". | **Blocks real money** (and any provider sandbox tied to a real merchant account). Does not block a mock-payment demo with no real funds. Must be asked in writing to the provider. |
| **Appendix A.1–A.3 provider prerequisites** | `PRD.md:881-915` | Website with complete information (products, prices, contact, about, return/refund policy), e-Namad, tax file/code, owner identity verification, settlement bank account in gateway owner's name, maybe intermediary gateway until e-Namad. PRD notes these are based on public sources searched 29 Oct 2026 and **not re-verified in v0.4**. | The repo has zero products/terms pages beyond `/rules/` (`config/urls.py:19`) — no about/contact page; adding complete website pages is needed for a real gateway application. Not needed for a mock demo. |
| **PV-01 … PV-10** unverified provider facts | `PRD.md:893-905` | Split `wages` rules (PV-01), unverified transaction path/verify deadline (PV-02), session timeout (PV-03), refund of split transactions (PV-04), refund methods/timing/cost (PV-05), exact tariff — sources conflict, e.g. 0.5% + 350 tomans capped at 12,000 tomans vs 1% capped at 3,000/4,000/6,000 tomans (PV-06), split recipient IBAN conditions (PV-07), payout timing/minimums/fees (PV-08), PV-09, sandbox availability/limits (PV-10). | Only PV-10 and provider sandbox terms matter if you want the provider's official sandbox; all others matter only for real money. **None of these were verified by me.** |
| **PRD §12.8 "Switching to Live Mode"** | `PRD.md:780-787` | Complete OD-14/OD-15/Appendix A answers, implement real adapter (sandbox first), live mode env, real SMS, restore live timers, re-check commission/minimum against real tariff (PV-06), small real-money pilot, launch with few sellers. | Use as the gate before any real money. |

**What is fine for a sandbox-only launch (no real money):** fake products or
clearly labelled demo listings, fake payment page with no card fields, mock
refund scenarios, test accounts, using providers' test environments where
allowed. **What is not fine even in a sandbox on the public internet:** leaving
the Dev Inbox on (account takeover), using default secrets, exposing admin
with a seeded default admin account, or collecting real people's national
IDs/IBANs without a privacy notice and lawful basis (PRV-05/06). If no real
identity data is collected in the sandbox, the privacy burden is small; the
payout-details form encrypts and masks data, but the legal basis/notice is
still your decision with advice.

---

## 6. (f) Recommended order of work, tests, and questions for you

No work starts until you answer section 6.2. Each phase is deliberately small;
phases 1–3 make a site safe to publish with **no real money**. Phases 4–6 are
needed before **any real money** moves.

### Phase 1 — Safe publication baseline (no money)

Scope: add production WSGI server + static serving (WhiteNoise or reverse
proxy + `STATIC_ROOT`/`collectstatic`), document/set `DJANGO_DEBUG=False`,
`DJANGO_ALLOWED_HOSTS`, proxy header and `TRUSTED_PROXY_COUNT`, harden the live
startup guard (require non-default `SECRET_KEY`, `DEBUG` off, valid
`PAYOUT_ENCRYPTION_KEY`, no mock/demo flags), add a first-admin bootstrap
command (with audit + reason; run once, then create the second admin), and a
written deployment runbook (separate scheduler process, backups including
uploads, restore drill).
Tests: live startup guard cases (missing/weak key, DEBUG on, mock flags on);
admin bootstrap command creates exactly one active admin role, is idempotent or
refuses duplicates, writes an audit row, does not work without explicit
confirmation; `manage.py check` clean in simulated production settings;
smoke test of every real page renders CSS; existing 439 tests still pass.

### Phase 2 — Real SMS delivery for OTP

Scope: SMS adapter/service called only from OTP creation outside mock mode,
provider configuration from env, error handling and neutral responses, abuse
caps (per-phone/IP/global), confirm `TRUSTED_PROXY_COUNT` behaviour, logging
without phone/code.
Tests: fake provider captures one message with correct code; provider failure
leaves user response unchanged and stores no secret in logs; mock mode still
uses Dev Inbox and sends no SMS; live mode `/dev/inbox/` is 404; rate-limit,
cooldown, expiry and attempt-lock tests pass; redaction tests.

### Phase 3 — Public sandbox (provider test environment or mock?) — decision from Q1

If Q1 = "provider sandbox": implement the gateway adapter (Phase 4 item) with
sandbox credentials and publish with `PAYMENT_MODE=sandbox` (or live with
sandbox credentials) after the provider answers PV-10 and PV-09 in writing.
If Q1 = "mock gateway on a public demo": do **Phase 2 first** (real SMS), then
publish in mock mode with seeded data clearly marked demo, no real payouts, and
consider a clear banner "پرداخت آزمایشی" on checkout/pay pages.
Tests: same journey as `scripts/sandbox_smoke.py` against the chosen mode;
confirm no Dev Inbox/mock routes (if live) or banner + no real-money language
(if mock); the test suite.

### Phase 4 — Real/sandbox payment adapter behind the existing interface

Scope: implement `PaymentGateway` for the chosen provider
(`create_payment`, `verify`, `inquire`, `refund`, `inquire_refund`), HTTP
client + timeouts + error mapping, env config, optional `sandbox` mode in
`VALID_PAYMENT_MODES` and provider mapping, callback URL/domain handling,
reconciliation in live intervals.
Tests: unit tests with a fake HTTP layer for every status and error branch,
amount/authority mismatch, duplicate callback, lost callback + inquire, refund
paths including `pending`/`failed`/`not_found`, no card data in DB/logs,
compensation on create failure, startup guard behaviour for the mode, full
order/payout/ledger invariants as in the existing smoke script.

### Phase 5 — Legal/business answers (parallel, non-code)

Send the provider questions from Appendix A.5 (`PRD.md:923-931`), get written
answers on PV-09/refund/tariff/sandbox/settlement, get OD-14 (accountant/
lawyer) and OD-15 (dorm administration) answers, put real terms, about/contact
and refund policy pages on the site, and a privacy notice. No code gate, but a
hard gate before Phase 6.

### Phase 6 — Small real-money pilot (only after Phases 1–5)

Scope: real gateway credentials in env, real payout process (admin transfers
from the platform bank account to the seller's approved IBAN, records the real
bank reference — blank/`DEMO-` already refused in non-mock,
`wallet/services.py:475-535`), daily reconciliation check of gateway
settlements vs. ledger/orders, restore drill, monitoring/alert review, start
with a few trusted sellers (PRD §12.8). Tests: one real small payment and its
refund per Appendix A.4; end-to-end smoke adapted to the live adapter;
verify ledger zero-sum and wallet-vs-ledger invariants.

### 6.2 Questions you must answer before I start

1. **What does "sandbox only for the payment gateway" mean?** (a) Keep this
   repo's mock gateway (fake payment buttons, no real money), or (b) integrate a
   real provider's official test/sandbox environment (requires choosing a
   provider and building the adapter)? They are very different projects.
2. **Public audience:** will real students/visitors register and see the site,
   or is it still a demo for a limited audience (with access restriction)?
3. **SMS provider and budget:** which provider(s) do you want quotes from, who
   will own the account, and roughly what monthly SMS budget is acceptable?
   (I have not verified any prices/APIs.)
4. **Payment provider and legal entity:** have you decided who owns the
   gateway/merchant account (individual, business, university/association,
   partner)? Have you received written answers on PV-09 and Appendix A items?
   (Do not publish real-money payments before these are answered.)
5. **Hosting:** where will it run (Iranian host? Windows or Linux? domain name?
   HTTPS certificate? who administers the server?), and can it run a separate
   always-on scheduler process?
6. **Admins:** who are the two admin people (phone numbers must be real and
   under their control before launch)? How should the first admin be
   bootstrapped (I propose a one-off management command)?
7. **Identity data:** will the public sandbox collect real national IDs/IBANs?
   If yes, what privacy notice and retention rule do you want? (OD-14/PRV-05.)
8. **Dorm rules and content:** is dorm administration approval needed, and who
   writes `/rules/`, terms, about/contact and refund policy pages (OD-15)?
9. **Backups and key custody:** who holds the `PAYOUT_ENCRYPTION_KEY` and
   database backups, where are off-site copies kept, and how often should a
   restore be tested?
10. **Should mock-only leftovers stay in the code** (as test/demo tooling,
    already locked out in live mode by `core/startup.py` and 404 routes), or do
    you want them removed from production builds? My recommendation is to keep
    them (they are well tested and already refused in live mode), not delete
    them.

---

## 7. Audit evidence index (for reference)

- Settings/security: `config/settings.py:12-25` (secrets, debug, HTTPS),
  `:77-86` (database), `:95-102` (static/private uploads),
  `:112-134` (cookies, proxy count, payment mode, mock switches),
  `:136-163` (logging).
- Startup guard: `core/startup.py:15-88`; `core/apps.py:7-16`;
  `core/checks.py`; `wallet/crypto.py`.
- Payment interface/adapters: `payments/gateway.py:26-63,65-143`;
  `payments/mock_gateway.py:20-49`; `orders/checkout.py:64-66,207-213,405-451`;
  `payments/verify.py:39-41,224`; `payments/reconciliation.py:124,193`;
  `refunds/services.py:291-311`.
- Routes: `config/urls.py:9-44`; `catalog/urls.py`; `orders/urls.py`;
  `wallet/urls.py`; `reports/urls.py`; `payments/mock_urls.py`;
  `core/demo_urls.py`.
- OTP/login: `accounts/views.py:31-77`; `accounts/otp.py:24-103`;
  `accounts/backends.py:16-119`; `core/dev_views.py:6-13`;
  `accounts/mixins.py:22-32`.
- Admin bootstrap: `core/management/commands/seed_demo.py:33-36,162-176,230-277`;
  `accounts/permissions.py:8-18`; `core/models.py:7-45`.
- Payouts: `wallet/services.py:475-565`.
- Scheduler/jobs: `core/management/commands/run_scheduler.py:33-83`.
- Migrations that create mock/demo schemas only in mock mode:
  `core/migrations/0002_create_demo_inbox.py:6-8`,
  `core/migrations/0003_create_demo_setting.py:6-8`,
  `payments/migrations/0001_create_mock_gateway.py:31-34`.
- Live-safety tests: `core/tests_live_safety.py:39-218`;
  `core/tests_startup.py`; `payments/tests_gateway.py`.
- Backups: `scripts/backup_db.ps1`, `scripts/restore_db.ps1`,
  `scripts/test_backup_restore.ps1`, `scripts/test_restore.ps1`,
  `scripts/check_db_guards.sql`.
- PRD: `PRD.md:624-664` (NFR/security/privacy), `:697-764` (Demo Mode and
  what is real vs simulated), `:780-787` (§12.8 live switch),
  `:791-838` (decisions, OD-14/OD-15), `:877-935` (Appendix A live readiness
  and provider questions).
