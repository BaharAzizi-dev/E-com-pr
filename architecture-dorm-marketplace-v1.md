# Architecture Document: Dorm Marketplace

| Item | Value |
|---|---|
| Version | 1.0 (matches PRD v0.4) |
| Date | 3 Nov 2026 |
| Status | Proposal for the Demo Mode MVP. Technology choices in Section 2 are defaults; the structure in Sections 3 to 12 holds for any stack. |
| Audience | The student team building the project, and the instructor reviewing it |

> **How to read this:** PRD IDs (F-xx, BR-xx, AC-xx, T-xx, NFR-xx, SEC-xx) point to PRD v0.4. Diagrams are Mermaid; they render on GitHub, GitLab and most Markdown viewers.

---

## 1. Goals and Constraints

The architecture exists to make four things hard to get wrong:

1. **No overselling:** stock changes happen in one atomic SQL statement (BR-01).
2. **No wrong balances:** every money movement is a balanced, immutable ledger transaction written in the same database transaction as the state change (BR-29).
3. **Safe payments:** `paid` is decided only by a server-to-server verify, and every payment operation is idempotent (BR-16 to BR-19).
4. **Real logic, simulated bank:** the mock gateway sits behind the same adapter interface as a real one, and server code cannot tell the difference (PRD 12.1).

**Constraints (PRD 1.3):** 2 to 4 students, about 12 weeks, one campus, about 500 users, at most 50 orders a day, one server and one database. This is a **small system**; the design favours simplicity over scale.

---

## 2. Technology Choices (proposal)

| Concern | Default | Why | Acceptable alternatives |
|---|---|---|---|
| Architecture style | **Modular monolith**, one deployable | One team, small scale; a single DB transaction can cover order, stock and ledger together | Microservices: rejected, adds distributed-transaction problems the PRD must avoid |
| Language and framework | **Python + Django** | Built-in auth, ORM, migrations, admin, i18n/RTL, `select_for_update`, template rendering; fast for students | Node + NestJS or Express, Laravel, Spring Boot: fine if the team already knows them |
| Database | **PostgreSQL** | Row locks, partial unique indexes, CHECK constraints, `SKIP LOCKED` (NFR-04) | MySQL with InnoDB works; **SQLite is not acceptable** |
| UI | **Server-rendered templates + HTMX** and a little JavaScript | One codebase, RTL and Jalali handled once, no API duplication | A React or Vue single-page app: more work, needs a separate JSON API |
| Background jobs | One **scheduler process** (APScheduler or a management command loop), jobs written as idempotent functions | No broker needed at 50 orders a day (NFR-05) | Celery plus Redis: unnecessary here |
| File storage | Local disk outside the web root, served through a view | Simple (NFR-10) | S3-compatible storage later |
| Sessions | Server-side sessions in the database | Revocation is trivial (SEC-02) | Signed cookies are not suitable for revocation |
| Packaging | **Docker Compose**: `web`, `scheduler`, `db` | Same setup on every laptop and the demo machine | Plain virtualenv plus systemd |

If the team picks another framework, keep the module boundaries (Section 4) and the rules in Sections 7 to 10.

---

## 3. System Context

```mermaid
flowchart LR
    Buyer([Buyer browser]) -->|HTTPS| App
    Seller([Seller browser]) -->|HTTPS| App
    Admin([Admin browser]) -->|HTTPS| App

    subgraph Platform["Dorm Marketplace (one deployment)"]
        App["web app<br/>(Django)"]
        Sched["scheduler<br/>(background jobs)"]
        DB[("PostgreSQL")]
        Files[("Image storage")]
        App --- DB
        Sched --- DB
        App --- Files
    end

    App -->|"createPayment / verify / inquire / refund"| Adapter{{"PaymentGateway Adapter"}}
    Sched -->|"inquire / refund"| Adapter
    Adapter -->|"PAYMENT_MODE=mock"| Mock["Mock Gateway<br/>(own tables, own HTTP endpoints)"]
    Adapter -.->|"PAYMENT_MODE=live (later)"| Real["Real gateway<br/>(e.g. Zarinpal)"]

    App -->|"send OTP"| SMS{{"SMS Adapter"}}
    SMS -->|mock| Inbox["Dev Inbox page"]
    SMS -.->|live| Provider["SMS provider"]
```

**Boundaries that matter:**
- The browser never talks to the gateway about results; it is only **redirected** to the pay page and back.
- The app talks to the mock **over HTTP**, exactly as it would to a real gateway. The adapter does not call mock code directly, so a bug that only a real network call would reveal cannot hide in the demo.
- Money never moves outside the ledger: the only outside actions are the buyer's card payment (simulated) and the admin's bank transfer for payouts (simulated).

---

## 4. Module Structure

```mermaid
flowchart TB
    subgraph UI["Presentation (views and templates)"]
        BuyerUI[Buyer pages]
        SellerUI[Seller pages]
        AdminUI[Admin pages]
        DemoUI["Demo Controls, Dev Inbox<br/>(mock mode only)"]
    end

    subgraph Domain["Domain services (all business rules live here)"]
        Accounts[accounts<br/>OTP, sessions, roles]
        Catalog[catalog<br/>categories, stores, products]
        Inventory[inventory<br/>reservations, stock movements]
        Cart[cart]
        Orders[orders<br/>state machine, history]
        Payments[payments<br/>attempts, verify, refunds]
        Ledger[ledger<br/>postings only]
        Wallet[wallet<br/>balances, payouts]
        Reports[reports<br/>read-only queries]
        Audit[audit<br/>append-only log]
        Settings[settings<br/>rates and limits]
        Jobs[jobs<br/>expiry, reconcile, SLA]
    end

    subgraph Infra["Infrastructure"]
        Gateway["gateway adapters<br/>(mock, live)"]
        SmsA["sms adapters"]
        Repo["data access<br/>(seller_id scoping)"]
    end

    UI --> Domain
    Orders --> Inventory
    Orders --> Payments
    Orders --> Wallet
    Payments --> Ledger
    Wallet --> Ledger
    Orders --> Audit
    Wallet --> Audit
    Jobs --> Orders
    Jobs --> Payments
    Domain --> Repo
    Payments --> Gateway
    Accounts --> SmsA
    Reports --> Ledger
    Settings -.-> Orders
```

### 4.1 Module responsibilities

| Module | Owns | Must never |
|---|---|---|
| `accounts` | Users, roles, OTP issue and check, sessions, seller application | Reveal whether a number is registered |
| `catalog` | Categories, stores, products, images, search | Change stock numbers |
| `inventory` | `stock_on_hand`, `stock_reserved`, reservations, stock movements | Decide payment or order outcomes |
| `cart` | Server-side cart, price breakdown preview | Hold stock |
| `orders` | Order, items, three status axes, transition table, history | Write ledger rows directly |
| `payments` | Payment attempts and events, verify, idempotency, refunds, adapter calls | Trust callback parameters |
| `ledger` | Ledger transactions and entries, posting functions, zero-sum check | Offer update or delete |
| `wallet` | Wallet views, payout requests, payout identity details | Move money without a ledger posting |
| `reports` | Read-only queries over ledger and orders | Keep separate counters |
| `audit` | Append-only Audit Log | Offer update or delete |
| `settings` | Rates, limits and timers, with history | Let `payment_mode` be edited |
| `jobs` | Scheduled idempotent functions that call other modules' services | Contain business rules of their own |

### 4.2 Layering rules

1. **Views are thin.** They parse input, check permissions, call one service function, and render. No business rule lives in a view or template.
2. **Services own transactions.** A service function that changes state opens one DB transaction and does all of its work inside it (state change, ledger posting, audit entry).
3. **Only the `ledger` module writes ledger tables**, and only through named posting functions (Section 8).
4. **Only the `orders` module changes order status**, and only through `transition(order, to_status, actor, reason)`, which checks the transition table (PRD 5.2) and writes history.
5. **Only the `inventory` module changes stock columns**, using the atomic statement.
6. **Only the `payments` module talks to a gateway adapter.**
7. **Data access enforces ownership.** Seller-scoped queries go through a repository function that requires `seller_id` and adds it to the WHERE clause (SEC-12). A raw query by ID without scope is a code-review failure.
8. **Modules call each other through service functions, never each other's tables**, except `reports`, which reads views.

---

## 5. Data Architecture

### 5.1 Entity relationships

```mermaid
erDiagram
    USER ||--o| SELLER_PROFILE : has
    USER ||--o{ ORDER : "places (buyer)"
    USER ||--o{ CART : owns
    SELLER_PROFILE ||--|| STORE : runs
    STORE ||--o{ PRODUCT : lists
    CATEGORY ||--o{ PRODUCT : groups
    PRODUCT ||--o{ PRODUCT_IMAGE : has
    STORE ||--o{ ORDER : receives
    ORDER ||--|{ ORDER_ITEM : contains
    ORDER ||--o{ ORDER_STATUS_HISTORY : logs
    ORDER ||--o{ PAYMENT : "paid by"
    ORDER ||--o{ REFUND : "refunded by"
    ORDER_ITEM ||--o| STOCK_RESERVATION : reserves
    PRODUCT ||--o{ STOCK_MOVEMENT : records
    PAYMENT ||--o{ PAYMENT_EVENT : traces
    LEDGER_TRANSACTION ||--|{ LEDGER_ENTRY : contains
    SELLER_PROFILE ||--o{ PAYOUT_REQUEST : files
    USER ||--o{ AUDIT_LOG : acts
```

The full field list is PRD Section 11. This section only records the rules that shape the design.

### 5.2 Constraints the database must enforce

Never rely on application code alone for these.

| Rule | How |
|---|---|
| `0 <= stock_reserved <= stock_on_hand` | `CHECK` on `product` |
| One payment per `authority`; one per `ref_id` | `UNIQUE` (and `ref_id` nullable) |
| At most one `paid` payment per order | Partial unique index on `payment(order_id) WHERE status = 'paid'` |
| One order per checkout key | `UNIQUE(order.idempotency_key)` |
| One refund per order and type | `UNIQUE(refund.idempotency_key)` |
| One open payout request per seller | Partial unique index on `payout_request(seller_id) WHERE status = 'requested'` |
| Unique payout reference | `UNIQUE(payout_request.payout_ref)` |
| Ledger transactions sum to zero | Application check inside the posting function plus an automated test; optionally a deferred constraint trigger |
| Ledger and audit rows are never changed | No update or delete code path; database role used by the app has no `UPDATE`/`DELETE` on these tables if the team can manage it |

### 5.3 Money representation

- All amounts are `BIGINT` **rials**. No floats anywhere in money code.
- Rates are integer **basis points**.
- Rounding helper in one place: `round_half_up(x * y / 10000) = (x * y + 5000) // 10000`.
- Display conversion (rials to tomans, digit grouping, Persian digits) happens only in the presentation layer.

### 5.4 Time

Store UTC timestamps. Show Asia/Tehran and Jalali dates in the UI only. Job and TTL arithmetic uses UTC.

### 5.5 Sensitive data

National ID and IBAN are encrypted at rest with a key from the environment (application-level encryption, for example AES-GCM). They are decrypted only in the payout screens for the owner and admins, and masked everywhere else (PRV-03). OTP codes are stored as hashes (SEC-03).

---

## 6. Order State Machine

All transitions go through one function that checks this table; anything else raises a conflict (HTTP 409), changes nothing, and is logged (BR-12).

```mermaid
stateDiagram-v2
    [*] --> pending_payment : checkout
    pending_payment --> awaiting_seller : payment verified paid
    pending_payment --> cancelled : failure, TTL, buyer
    awaiting_seller --> accepted : seller
    awaiting_seller --> rejected : seller + reason
    awaiting_seller --> cancelled : buyer or SLA expiry
    accepted --> ready_for_handover : seller
    accepted --> cancelled : seller or admin + reason
    ready_for_handover --> completed : buyer Received or auto after 48 h
    ready_for_handover --> disputed : buyer (P1)
    disputed --> completed : admin (P1)
    disputed --> cancelled : admin + refund (P1)
    completed --> [*]
    cancelled --> [*]
    rejected --> [*]
```

Every transition triggers side effects **inside the same transaction**:

| Transition | Side effects |
|---|---|
| `pending_payment → awaiting_seller` | Reservation committed, stock deducted; ledger "paid" posting; settlement `held` |
| `pending_payment → cancelled` | Reservation released |
| `awaiting_seller → rejected` or `cancelled`, `accepted → cancelled` | Refund created (idempotent); ledger "refund" posting after adapter confirmation; stock returned |
| `ready_for_handover → completed` | Ledger "completed" posting; settlement `credited` |

The payment and settlement axes are changed by their owning services, and a periodic consistency check (P1 Invariant Checker) compares the three axes against the allowed-combination table (PRD 5.2).

---

## 7. Key Flows

### 7.1 Checkout and payment (the core flow)

```mermaid
sequenceDiagram
    autonumber
    actor B as Buyer
    participant W as Web app
    participant DB as PostgreSQL
    participant A as Gateway Adapter
    participant G as Mock or real gateway

    B->>W: POST /checkout (idempotency_key)
    W->>DB: BEGIN
    W->>DB: validate lines, create order (pending_payment), snapshot P,b,B,A,r,C,S
    W->>DB: atomic reserve (UPDATE ... WHERE on_hand - reserved >= q)
    W->>DB: create Payment (initiated) with idempotency_key
    W->>DB: COMMIT
    W->>A: createPayment(A, callback_url, order_id)
    A->>G: request
    G-->>A: authority, pay_url
    W->>DB: store authority (UNIQUE)
    W-->>B: redirect to pay_url
    B->>G: pay or abandon
    G-->>B: redirect to /payments/callback?authority=...
    B->>W: GET /payments/callback
    Note over W: query parameters are only a trigger
    W->>DB: BEGIN, SELECT payment WHERE authority FOR UPDATE
    alt already paid
        W-->>B: show stored result (no side effects)
    else not yet paid
        W->>A: verify(authority, expected amount)
        A->>G: verify (server to server)
        G-->>A: status, ref_id, fee
        alt paid and amount matches
            W->>DB: payment paid, order awaiting_seller, reservation committed, ledger posting, audit
        else error or timeout
            W->>DB: payment unknown (reconciliation will retry)
        else not paid
            W->>DB: payment failed
        end
        W->>DB: COMMIT
    end
    W-->>B: result page read from the database
```

**Notes**
- The gateway call is **outside** the first transaction so a slow gateway never holds locks. If the request to the gateway fails, the order is cancelled and the reservation released (PRD 5.3.3).
- The verify step holds the payment row lock for the duration of the verify call. That is acceptable at this scale and is what guarantees one outcome for concurrent callbacks. Keep the verify timeout short (for example 10 s).
- If the process crashes after the gateway confirmed but before commit, the transaction rolls back and the reconciliation job completes it later; the operation is safe to repeat.

### 7.2 Lost callback recovery

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant DB as PostgreSQL
    participant A as Adapter
    participant G as Gateway

    loop every 5 min (demo 30 s)
        S->>DB: payments in initiated/verifying/unknown older than X minutes (FOR UPDATE SKIP LOCKED)
        S->>A: inquire(authority)
        A->>G: inquire
        G-->>A: paid / failed / abandoned / pending
        alt paid
            S->>DB: run the same "mark paid" service as the callback
        else failed or abandoned
            S->>DB: mark failed (reservation released by expiry job after TTL)
        end
    end
```

The callback handler and the reconciliation job both call **one** `mark_payment_paid(payment_id)` service function. There is no second code path for "paid".

### 7.3 Completion and wallet credit

```mermaid
sequenceDiagram
    participant U as Buyer or scheduler
    participant O as orders service
    participant L as ledger
    participant DB as PostgreSQL

    U->>O: complete(order_id)
    O->>DB: BEGIN, lock order row
    O->>O: check transition ready_for_handover to completed
    O->>L: post_order_completed(order)
    L->>DB: entries: pending down S, available up S, fees pending to earned (sum 0)
    O->>DB: order completed, settlement credited, history, audit
    O->>DB: COMMIT
```

Because the order row is locked, pressing "Received" and the auto-complete job at the same moment produce exactly one completion.

### 7.4 Refund before completion

1. Service creates a `Refund` (unique idempotency key), payment status `refund_pending`.
2. After commit, the adapter's `refund` is called outside the transaction.
3. On `success`: in one transaction set `refunded`, post the refund ledger entries, return stock if allowed, notify. On `pending`: leave `refund_pending`; the reconciliation job polls. On `failed`: set `refund_failed` and put it in the admin queue.

`refunded` is set only from an adapter response, never assumed (BR-37).

### 7.5 Payout

1. **Request:** lock the seller's payout row, check preconditions, post `available → payout_hold`, create `PayoutRequest(requested)`. All in one transaction; the partial unique index blocks a second open request.
2. **Admin marks paid:** lock the request row; if already `paid`, return success without changes; otherwise post `payout_hold → gateway_cash out`, set `paid`, record bank reference and date.
3. **Reject or bank return:** post the compensating entries and return the amount to available.

---

## 8. Ledger Architecture

### 8.1 Rules

- Signed amounts; **every ledger transaction sums to zero**. Assets and expenses increase with `+`; liabilities and revenue increase with `−`.
- Entries are immutable. Corrections are new transactions that reverse or adjust.
- Posting functions are the only writers. Each takes the business object and builds all entries at once.

### 8.2 Posting functions

| Function | Called by | Entries (sum = 0) |
|---|---|---|
| `post_payment_paid` | payment verified | `gateway_cash +(A−G)`; `gateway_fee_expense +G`; `seller_pending −S`; `platform_fees_pending −(C+B)` |
| `post_order_completed` | order completed | `seller_pending +S`; `seller_available −S`; `platform_fees_pending +(C+B)`; `platform_fees_earned −(C+B)` |
| `post_payout_requested` | payout request | `seller_available +X`; `seller_payout_hold −X` |
| `post_payout_paid` | admin mark paid | `seller_payout_hold +X`; `gateway_cash −X` |
| `post_payout_rejected` | admin reject | `seller_payout_hold +X`; `seller_available −X` |
| `post_payout_returned` | bank return | `gateway_cash +X`; `seller_available −X` |
| `post_refund_before_completion` | refund confirmed | `gateway_cash −A`; `seller_pending +S`; `platform_fees_pending +(C+B)` |
| `post_adjustment` (P1) | admin | `seller_available ∓Y`; `platform_adjustments ±Y` |

Wallet balances shown to a seller are the **negated sums** of that seller's liability accounts (`seller_pending`, `seller_available`, `seller_payout_hold`), computed by database views or queries, never stored as editable columns.

### 8.3 Integrity checks

| Check | Where it runs |
|---|---|
| Entries in one transaction sum to zero | Inside every posting function; failing it aborts the whole database transaction |
| Sum of all entries = 0 | Automated test and the P1 data-health page |
| Per seller: `pending + available + hold` = sum of that seller's entries | Automated test (AC-09) and P1 data-health page |
| `gateway_cash` matches the amount the gateway reports (mock table in demo) | P1 daily reconciliation |
| Order amounts satisfy `A = S + C + B` | At order creation and in tests (T-18) |

---

## 9. Concurrency and Idempotency

### 9.1 Locking strategy

| Operation | Concurrency risk | Mechanism |
|---|---|---|
| Reserve stock | Two buyers, last unit | Atomic conditional `UPDATE`; zero rows updated means refuse; products locked in ID order |
| Checkout double click | Two orders | `UNIQUE(order.idempotency_key)`; second request returns the first order |
| Payment callback repeated or concurrent | Double credit | `SELECT ... FOR UPDATE` on the payment row; return stored result if already `paid`; partial unique index on `paid` |
| Complete order (button and job together) | Double wallet credit | Lock the order row; transition table rejects a second completion |
| Payout request double click | Over-withdrawal | Lock the seller's wallet row (or the seller profile row); partial unique index on open requests; balance recomputed under lock |
| Mark payout paid twice | Double ledger posting | Lock the payout row; idempotent state check |
| Refund requested twice | Two refunds | `UNIQUE(refund.idempotency_key)` |
| Jobs overlapping | Double processing | `SELECT ... FOR UPDATE SKIP LOCKED` on the rows each job handles; each job step is idempotent |

### 9.2 Transaction rules

1. Default isolation (read committed) is enough **because** every critical decision is made either by a single atomic statement or under an explicit row lock.
2. Keep transactions short. Never call a gateway inside a transaction except the verify call, which is deliberate (Section 7.1).
3. Lock order, to avoid deadlocks: product (by ID) → order → payment → seller wallet row → payout request.
4. Every retried operation (job, callback, refund) must be safe to run again; each service function begins by reading current state under lock and doing nothing if the work is already done.

---

## 10. Background Jobs

One scheduler process runs these functions on a timer. They contain no business rules; they select rows and call the same services the web app uses.

| Job | Live / demo tick | Selects | Calls |
|---|---|---|---|
| `expire_reservations` | 1 min / 15 s | Active reservations past `expires_at` | `orders.cancel_unpaid`, `inventory.release` |
| `reconcile_payments` | 5 min / 30 s | Payments `initiated`, `verifying`, `unknown`, older than X min | `payments.mark_paid` or `mark_failed`; alert if `unknown` beyond Y hours |
| `poll_refunds` | 5 min / 30 s | Refunds `refund_pending` | `payments.apply_refund_result` |
| `enforce_seller_sla` | 1 min / 15 s | `awaiting_seller` past SLA | `orders.system_cancel` (full refund) |
| `auto_complete_orders` | 1 min / 15 s | `ready_for_handover` past 48 h (demo 5 min) | `orders.complete` |

Design rules: each job processes a **small batch per tick**, uses `SKIP LOCKED`, logs what it did, and can be triggered manually from Demo Controls ("Run jobs now"). There is no fake clock; demo timers are just short values from `settings`.

---

## 11. Gateway Adapter and Demo Mode

### 11.1 Adapter interface

```text
interface PaymentGateway:
    create_payment(amount, callback_url, order_id, description) -> {authority, pay_url}
    verify(authority, expected_amount)  -> {status: paid|not_paid|already_verified|error, ref_id, fee}
    inquire(authority)                  -> {status: paid|failed|abandoned|pending, ref_id, fee}
    refund(ref_id, amount, reason)      -> {status: success|pending|failed, refund_ref}
```

A factory returns the adapter for `PAYMENT_MODE` (`mock`, `sandbox`, `live`). Domain code never imports a concrete adapter.

### 11.2 Mock gateway design

- Lives in its **own module and database tables** (`mock_transaction`), with its own HTTP endpoints: request, pay page, verify, inquire, refund.
- `MockGatewayAdapter` calls those endpoints with an HTTP client, so request building, timeouts and error handling are exercised for real.
- The pay page shows buttons and a scenario selector. **No card fields exist.**
- Scenario behaviors (S1 to S12) are implemented in the mock only; the app has no scenario-specific code.
- The mock enforces real gateway rules: verify only after payment and with matching amount; second verify returns `already_verified`; an authority is payable once.

### 11.3 Making mock features impossible in live mode

| Mechanism | Detail |
|---|---|
| Single source of truth | `PAYMENT_MODE` is read once at startup from the environment; it is not a database setting and has no UI |
| Conditional routing | Mock URLs, Demo Controls and Dev Inbox are registered **only** when mode is `mock`; otherwise they do not exist and return 404 |
| Startup guard | In `live`, the app refuses to start if mock modules are configured or demo seed settings are present |
| Test | T-36 starts the app with `live` and requests every mock URL, expecting 404 |

### 11.4 SMS adapter

Same pattern: `send_otp(phone, code)`. The mock writes to a `dev_inbox` table shown at `/dev/inbox` (mock mode only); a live adapter calls the SMS provider.

---

## 12. Security Architecture

| Area | Design |
|---|---|
| Authentication | Phone + OTP; OTP 6 digits, hashed, 2 min expiry, 5 attempts, 60 s resend; limits per phone and per IP; identical responses for known and unknown numbers |
| Sessions | Server-side, expiring, revocable; secure, HTTP-only, same-site cookies |
| Authorization | Role check in a decorator or middleware, then an **ownership check in the service or repository**; defaults to deny |
| IDOR prevention | Seller and buyer lookups always include the owner in the query; not-found and forbidden look the same to the caller |
| CSRF / XSS / SQL injection | Framework CSRF tokens on all POSTs; auto-escaped templates; ORM or parameterized queries only |
| Callback endpoint | Looks up by `authority` only; ignores status parameters for decisions; rate limited; returns the same neutral page for any unknown authority |
| Secrets | Environment variables; never in code, logs, or the database; separate values for mock, sandbox and live |
| Sensitive fields | National ID and IBAN encrypted at rest; masked in UI; access logged |
| Uploads | Type and size limits, image re-encoding, random file names, stored outside web root |
| Audit | Append-only log for role changes, approvals, settings, payout actions, admin cancellations, security events; every admin financial action needs a reason |
| Logging | Structured logs with request ID; no OTPs, secrets or card data (NFR-06) |
| Transport | HTTPS and HSTS outside local development |

---

## 13. Routes (main surface)

| Area | Routes (examples) | Who |
|---|---|---|
| Auth | `POST /auth/otp/request`, `POST /auth/otp/verify`, `POST /auth/logout` | Public |
| Catalog | `GET /`, `/categories/<id>`, `/stores/<id>`, `/products/<id>`, `/search` | Public |
| Cart | `GET/POST /cart`, `POST /cart/items`, `POST /cart/replace` | Buyer |
| Checkout | `GET /checkout`, `POST /checkout` | Buyer |
| Payment | `GET /payments/callback`, `GET /orders/<id>/payment-result` | Public callback (looks up by authority), buyer for result |
| Buyer orders | `GET /orders`, `GET /orders/<id>`, `POST /orders/<id>/cancel`, `POST /orders/<id>/received` | Buyer, own orders only |
| Seller | `/seller/apply`, `/seller/store`, `/seller/products`, `/seller/orders`, `POST /seller/orders/<id>/accept|reject|ready`, `/seller/wallet`, `/seller/payouts` | Seller, own data only |
| Admin | `/admin/seller-applications`, `/admin/orders`, `/admin/payments`, `/admin/refunds`, `/admin/payouts`, `/admin/dashboard`, `/admin/audit` | Admin |
| Mock only | `/mock-gateway/*`, `/dev/inbox`, `/admin/demo-controls` | Exists only when `PAYMENT_MODE=mock` |

Every state-changing route is a POST with a CSRF token; none changes state on GET (the callback is the one GET that triggers work, and it only triggers server-side verification).

---

## 14. Suggested Repository Layout

```text
dorm-marketplace/
├─ docker-compose.yml          web, scheduler, db
├─ .env.example                PAYMENT_MODE=mock, DB url, keys (no real secrets)
├─ docs/
│  ├─ PRD-dorm-marketplace-v4-en.md
│  └─ architecture-dorm-marketplace-v1.md
├─ app/
│  ├─ accounts/      models, otp, sessions, seller application
│  ├─ catalog/       categories, stores, products, images, search
│  ├─ inventory/     reservation SQL, stock movements
│  ├─ cart/
│  ├─ orders/        transitions.py (the only status writer), history
│  ├─ payments/      services.py, refunds.py, adapters/{base,mock_client,live}.py
│  ├─ ledger/        postings.py (the only ledger writer), views.sql
│  ├─ wallet/        payouts.py, identity details (encrypted)
│  ├─ reports/       read-only queries
│  ├─ audit/
│  ├─ settings_store/ rates, limits, timers, history
│  ├─ jobs/          expire, reconcile, refunds, sla, autocomplete
│  ├─ mockgateway/   mock endpoints and tables (loaded only in mock mode)
│  ├─ demo/          demo controls, dev inbox, seed and reset (mock mode only)
│  └─ web/           templates, RTL layout, Jalali and toman helpers
└─ tests/
   ├─ unit/          money math, transition table, posting zero-sum
   ├─ integration/   payment flow, refunds, payouts, isolation
   └─ concurrency/   T-02, T-05, T-21, T-22 scripted with threads
```

---

## 15. Testing Architecture

| Layer | What it covers | Examples |
|---|---|---|
| Unit | Pure functions | Commission and rounding (T-18), transition table, IBAN check, OTP rules |
| Service / integration | Real database, real adapter code against the mock over HTTP | Full purchase (T-01), lost callback (T-32), refunds (T-16, T-17), payouts (T-21, T-22) |
| Concurrency | Threads or processes hitting the same rows | Last-unit purchase (T-02), same callback ×5 (T-05), double payout click (T-21) |
| Security | Request tampering | Seller isolation (T-23), forged callback (T-06), live-mode lockout (T-36) |
| Property-style checks | Invariants after any scenario | Every ledger transaction sums to zero; `reserved <= on_hand`; one `paid` per order |

**Rules:** the concurrency tests run against PostgreSQL, not an in-memory stand-in; the ledger zero-sum and per-seller reconciliation checks run after every integration test; CI runs unit and integration tests on every push and the concurrency tests at least nightly.

---

## 16. Deployment and Operations

| Item | Decision |
|---|---|
| Environments | `local` (mock), `demo` (mock, one small server or laptop), `live` (later; real adapters) |
| Processes | `web` (application server), `scheduler` (jobs), `db`; plus a reverse proxy with HTTPS for non-local use |
| Configuration | Environment variables only; `PAYMENT_MODE`, database URL, encryption key, session secret, gateway keys |
| Migrations | Run automatically on deploy; the first migration creates all tables and constraints in Section 5.2 |
| Backups | Database dump before every demo and daily in live; restore tested once (NFR-07) |
| Monitoring (simple) | Structured logs; the admin dashboard shows queues for unknown payments, failed refunds and pending payouts |
| Demo reset | A management command and a Demo Controls button that restore seed data (mock mode only) |

---

## 17. Extension Points

| Future need | Where it plugs in | Impact |
|---|---|---|
| Real gateway | New adapter class implementing the interface; mock stays for tests | No domain changes |
| Automated payouts | Replace the admin "mark paid" step with a payout adapter behind the same `PayoutRequest` states | Ledger postings unchanged |
| Notifications (P1) | A `notifications` module called after commits, via a simple outbox table | Add table and a job |
| Disputes (P1) | New transition rows and settlement `withheld` | State machine table plus one service |
| Seller bears gateway fee (P2) | Change `post_payment_paid` and the formulas | Ledger postings and snapshots |
| Multiple stores per seller (P2) | `STORE` becomes one-to-many on the seller | Seller scoping already by `seller_id` |
| More admins and roles (P2) | Permissions in `accounts` | Audit log already records the actor |

---

## 18. Architecture Decisions

| ID | Decision | Reason | Consequence |
|---|---|---|---|
| AD-01 | Modular monolith | Small team and scale; one transaction across order, stock and ledger | Strict module rules (Section 4.2) replace network boundaries |
| AD-02 | PostgreSQL only | Row locks, partial unique indexes, CHECK constraints | No SQLite in any environment |
| AD-03 | Atomic conditional SQL for stock | Prevents overselling without trusting application checks | Stock code must go through `inventory` |
| AD-04 | Ledger posted inside the state-change transaction | A state change and its money effect can never disagree | Posting functions are the only ledger writers |
| AD-05 | Single `mark_payment_paid` path for callback and reconciliation | Duplicate, forged and lost callbacks share one tested path | Two entry points, one function |
| AD-06 | Mock gateway reached over HTTP with its own tables | Exercises real client behaviour; keeps mock out of domain code | Slightly more setup |
| AD-07 | `PAYMENT_MODE` from the environment, routes registered conditionally | Mock features cannot be switched on from the UI or a request | Restart required to change mode |
| AD-08 | Gateway calls outside transactions, except verify | No long-held locks from slow external calls | Reconciliation covers crash-after-gateway cases |
| AD-09 | Server-rendered UI | One codebase; RTL and Jalali handled once | Less client-side interactivity |
| AD-10 | Scheduler process, no message broker | 50 orders a day does not justify one | Jobs must be idempotent and `SKIP LOCKED` based |
| AD-11 | Wallet balances derived from the ledger | One source of truth | Reports query ledger views, not counters |
| AD-12 | Application-level encryption for national ID and IBAN | Protects data even if a database dump leaks | Key management through the environment |

---

## 19. Traceability: PRD to Architecture

| PRD capability | Architecture location |
|---|---|
| F-01, F-02 Auth, RBAC, audit | Sections 4 (`accounts`, `audit`), 12 |
| F-03 to F-05 Seller, catalog | Section 4 (`catalog`, `accounts`) |
| F-06 Inventory | Sections 4.2, 9.1, 5.2 |
| F-07, F-08 Cart, checkout | Sections 7.1, 4 (`cart`, `orders`) |
| F-09 Adapter, mock, verify | Sections 7.1, 11 |
| F-10 Jobs | Sections 7.2, 10 |
| F-11, F-12 Fulfilment, timeline | Sections 6, 7.3 |
| F-13 Cancellation and refund | Sections 6, 7.4 |
| F-14 Ledger | Section 8 |
| F-15 Wallet and payouts | Sections 7.5, 8 |
| F-16 Reports | Section 4 (`reports`), 8.3 |
| F-17 Demo tooling | Section 11 |
| NFR and SEC requirements | Sections 5, 12, 15, 16 |

---

*End of document. Update this file whenever a structural decision changes while building, and keep it consistent with the PRD.*
