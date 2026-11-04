# Database Design: Dorm Marketplace

| Item | Value |
|---|---|
| Version | 1.0 (matches PRD v0.4, Architecture v1.0, Tech Stack v1.0) |
| Date | 3 Nov 2026 |
| Engine | PostgreSQL 17 (works on 15 and later) |
| Status | Proposal. The SQL below is written to be run, but it has **not** been executed or load-tested; run it in the week 1 spike (Tech Stack Section 8) and fix any typo before building on it. |

> **How to read this:** PRD IDs (BR-xx, AC-xx, T-xx, F-xx) point to PRD v0.4. "P1" marks tables that only exist if that feature is built. The SQL is the source of truth for constraints; if you use Django, create models for the tables and add every constraint, index, trigger and view below with `RunSQL` migrations (Section 11).

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Names | `snake_case`, singular table names; the order table is `shop_order` because `order` is a reserved word |
| Primary keys | `bigint GENERATED ALWAYS AS IDENTITY` (except where a natural key is clearer) |
| Money | `bigint` **rials**, never floats or numerics (PRD 3.2). Rates are integer **bps** |
| Time | `timestamptz`, stored in UTC; Jalali and Asia/Tehran only in the UI |
| Status columns | `text` with a `CHECK (... IN (...))`, not PostgreSQL enum types (easier to change in a migration) |
| Booleans | `is_` prefix |
| Foreign keys | Always declared; `ON DELETE` defaults to `NO ACTION` (nothing important is ever deleted) |
| Sensitive data | National ID and IBAN as `bytea`, encrypted by the application (AES-GCM or Fernet) before insert |
| Deletion | Business rows are never deleted; ledger and audit tables are physically append-only (Section 5) |
| Schemas | `public` for the app; `mock_gateway` and `demo` exist **only** when `PAYMENT_MODE=mock` |

---

## 2. Table Inventory

| Table | Purpose | Owner module | Pri |
|---|---|---|:--:|
| `app_user` | Accounts (phone is the identity) | accounts | P0 |
| `user_role` | Roles per user | accounts | P0 |
| `otp_challenge`, `otp_rate_counter` | OTP codes and rate limits | accounts | P0 |
| `seller_profile` | Seller application and payout identity | accounts / wallet | P0 |
| `category` | Flat category list | catalog | P0 |
| `store` | One store per seller | catalog | P0 |
| `product`, `product_image` | Products, stock numbers, images | catalog / inventory | P0 |
| `cart`, `cart_item` | Server-side cart | cart | P0 |
| `shop_order`, `order_item`, `order_status_history` | Orders, snapshots, transition log | orders | P0 |
| `stock_reservation`, `stock_movement` | Reservations and stock audit trail | inventory | P0 |
| `payment`, `payment_event` | Payment attempts and their trace | payments | P0 |
| `refund` | Full refunds | payments | P0 |
| `ledger_transaction`, `ledger_entry` | Double-entry ledger | ledger | P0 |
| `payout_request` | Seller payout requests | wallet | P0 |
| `system_setting`, `system_setting_history` | Editable rates, limits, timers | settings | P0 |
| `audit_log` | Append-only audit trail | audit | P0 |
| `dispute` | Order disputes | orders | P1 |
| `notification` | In-app notifications | notifications | P1 |
| `reconciliation_run`, `reconciliation_mismatch` | Daily gateway reconciliation | payments | P1 |
| `mock_gateway.mock_transaction` | Mock gateway's own records | mockgateway | demo |
| `demo.dev_inbox` | OTPs shown instead of SMS | demo | demo |
| Views `v_seller_wallet`, `v_platform_summary`, `v_wallet_transaction` | Balances and reports derived from the ledger | ledger / reports | P0 |

Django also creates its own session and migration tables; they are not listed here.

---

## 3. Schema (DDL)

Run in this order. Part A: accounts and catalog.

### 3.1 Accounts

```sql
CREATE TABLE app_user (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    phone         text        NOT NULL UNIQUE
                  CONSTRAINT phone_format CHECK (phone ~ '^09[0-9]{9}$'),
    display_name  text        NOT NULL DEFAULT '',
    status        text        NOT NULL DEFAULT 'active'
                  CONSTRAINT user_status_valid CHECK (status IN ('active','blocked')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz
);

CREATE TABLE user_role (
    user_id    bigint NOT NULL REFERENCES app_user(id),
    role       text   NOT NULL CHECK (role IN ('buyer','seller','admin')),
    status     text   NOT NULL DEFAULT 'active' CHECK (status IN ('active','revoked')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, role)
);

CREATE TABLE otp_challenge (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    phone          text        NOT NULL,
    code_hash      text        NOT NULL,                       -- never the plain code (SEC-03)
    created_at     timestamptz NOT NULL DEFAULT now(),
    expires_at     timestamptz NOT NULL,                       -- created_at + 2 minutes
    attempts       smallint    NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    consumed_at    timestamptz,
    invalidated_at timestamptz,
    ip             inet
);
CREATE INDEX otp_phone_recent ON otp_challenge (phone, created_at DESC);

CREATE TABLE otp_rate_counter (
    counter_key  text        NOT NULL,                        -- e.g. 'phone:09...' or 'ip:1.2.3.4'
    window_start timestamptz NOT NULL,
    hits         integer     NOT NULL DEFAULT 0,
    PRIMARY KEY (counter_key, window_start)
);
```

### 3.2 Seller profile and payout identity

```sql
CREATE TABLE seller_profile (
    user_id         bigint PRIMARY KEY REFERENCES app_user(id),
    store_name      text   NOT NULL,
    description     text   NOT NULL DEFAULT '',
    activity_category text NOT NULL,
    dorm_building   text   NOT NULL,                          -- private, admin-only (PRV-01)
    review_status   text   NOT NULL DEFAULT 'pending_review'
                    CHECK (review_status IN ('pending_review','approved','rejected')),
    reviewed_by     bigint REFERENCES app_user(id),
    reviewed_at     timestamptz,
    review_reason   text,
    terms_accepted_at timestamptz NOT NULL,                   -- BR-41
    -- payout identity, collected only at the first payout request (OD-02)
    payout_legal_name  text,
    national_id_enc    bytea,                                 -- encrypted by the app (PRV-03)
    iban_enc           bytea,                                 -- encrypted by the app (PRV-03)
    iban_masked        text,                                  -- e.g. 'IR62**************1234' for the UI
    payout_details_status text NOT NULL DEFAULT 'none'
                    CHECK (payout_details_status IN ('none','pending','approved')),
    payout_approved_by bigint REFERENCES app_user(id),
    payout_approved_at timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT rejected_needs_reason CHECK (review_status <> 'rejected' OR review_reason IS NOT NULL),
    CONSTRAINT approved_payout_complete CHECK (
        payout_details_status <> 'approved'
        OR (payout_legal_name IS NOT NULL AND national_id_enc IS NOT NULL AND iban_enc IS NOT NULL
            AND payout_approved_by IS NOT NULL AND payout_approved_at IS NOT NULL))
);
```

### 3.3 Catalog

```sql
CREATE TABLE category (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name       text    NOT NULL UNIQUE,
    is_active  boolean NOT NULL DEFAULT true,
    sort_order integer NOT NULL DEFAULT 0
);

CREATE TABLE store (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    seller_id             bigint NOT NULL UNIQUE REFERENCES seller_profile(user_id), -- one store per seller
    category_id           bigint NOT NULL REFERENCES category(id),
    name                  text   NOT NULL,
    description           text   NOT NULL DEFAULT '',
    image_path            text,
    status                text   NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive')),
    delivery_instructions text   NOT NULL DEFAULT '',          -- shown to buyer from 'accepted' (OD-20)
    delivery_contact      text,                                -- optional, same visibility
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE product (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    store_id       bigint  NOT NULL REFERENCES store(id),
    category_id    bigint  NOT NULL REFERENCES category(id),
    name           text    NOT NULL,
    description    text    NOT NULL DEFAULT '',
    price          bigint  NOT NULL CONSTRAINT price_positive CHECK (price > 0),
    stock_on_hand  integer NOT NULL DEFAULT 0,
    stock_reserved integer NOT NULL DEFAULT 0,
    is_active      boolean NOT NULL DEFAULT true,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT stock_bounds CHECK (stock_reserved >= 0 AND stock_reserved <= stock_on_hand)   -- BR-01
);
CREATE INDEX product_store ON product (store_id) WHERE is_active;
CREATE INDEX product_category ON product (category_id) WHERE is_active;
CREATE INDEX product_newest ON product (created_at DESC) WHERE is_active;

CREATE TABLE product_image (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id bigint  NOT NULL REFERENCES product(id),
    file_path  text    NOT NULL,
    sort_order smallint NOT NULL CHECK (sort_order BETWEEN 1 AND 3),      -- max 3 images
    UNIQUE (product_id, sort_order)
);
```

Search by name (P0) can start with `ILIKE` on `product.name` and `store.name`. At this scale no extra index is needed; add a `pg_trgm` index only if search is slow.

### 3.4 Cart

```sql
CREATE TABLE cart (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    bigint NOT NULL UNIQUE REFERENCES app_user(id),
    store_id   bigint NOT NULL REFERENCES store(id),                      -- one store per cart
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE cart_item (
    cart_id    bigint  NOT NULL REFERENCES cart(id) ON DELETE CASCADE,
    product_id bigint  NOT NULL REFERENCES product(id),
    quantity   integer NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (cart_id, product_id)
);
```

Same-store rule: enforced in the cart service (a product's store must equal `cart.store_id`).

---

## 3b. Schema Part B: Orders, Stock, Payments

### 3.5 Orders

```sql
CREATE SEQUENCE order_number_seq;

CREATE TABLE shop_order (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_number     text   NOT NULL UNIQUE,                  -- e.g. 'D-' || nextval('order_number_seq')
    buyer_id         bigint NOT NULL REFERENCES app_user(id),
    store_id         bigint NOT NULL REFERENCES store(id),
    seller_id        bigint NOT NULL REFERENCES seller_profile(user_id),
    -- three independent status axes (PRD 5.2)
    order_status     text NOT NULL DEFAULT 'pending_payment' CHECK (order_status IN
        ('pending_payment','awaiting_seller','accepted','ready_for_handover',
         'completed','cancelled','rejected','disputed')),
    payment_status   text NOT NULL DEFAULT 'none' CHECK (payment_status IN
        ('none','initiated','verifying','paid','failed','unknown',
         'refund_pending','refunded','refund_failed')),
    settlement_status text NOT NULL DEFAULT 'not_applicable' CHECK (settlement_status IN
        ('not_applicable','held','credited','withheld')),
    -- snapshotted money (PRD 3.2, BR-26), all rials / bps
    subtotal_p       bigint  NOT NULL CHECK (subtotal_p > 0),
    buyer_fee_bps    integer NOT NULL CHECK (buyer_fee_bps BETWEEN 0 AND 10000),
    buyer_fee_b      bigint  NOT NULL CHECK (buyer_fee_b >= 0),
    amount_a         bigint  NOT NULL CHECK (amount_a > 0),
    commission_bps   integer NOT NULL CHECK (commission_bps BETWEEN 0 AND 10000),
    commission_c     bigint  NOT NULL CHECK (commission_c >= 0),
    seller_net_s     bigint  NOT NULL CHECK (seller_net_s >= 0),
    buyer_note       text,
    idempotency_key  text   NOT NULL UNIQUE,                  -- checkout double-click guard
    cancel_reason    text,
    cancelled_by     text CHECK (cancelled_by IN ('buyer','seller','system','admin')),
    -- deadlines used by the jobs
    expires_at       timestamptz NOT NULL,                    -- reservation TTL
    sla_deadline_at  timestamptz,                             -- set at 'awaiting_seller'
    auto_complete_at timestamptz,                             -- set at 'ready_for_handover'
    created_at       timestamptz NOT NULL DEFAULT now(),
    paid_at          timestamptz,
    accepted_at      timestamptz,
    ready_at         timestamptz,
    completed_at     timestamptz,
    cancelled_at     timestamptz,

    CONSTRAINT buyer_is_not_seller CHECK (buyer_id <> seller_id),                       -- BR-10
    CONSTRAINT amount_invariant   CHECK (amount_a = subtotal_p + buyer_fee_b),          -- A = P + B
    CONSTRAINT split_invariant    CHECK (amount_a = seller_net_s + commission_c + buyer_fee_b),
    CONSTRAINT commission_within_subtotal CHECK (commission_c <= subtotal_p),
    CONSTRAINT cancel_needs_reason CHECK (
        order_status NOT IN ('cancelled','rejected')
        OR (cancel_reason IS NOT NULL AND cancelled_by IS NOT NULL)),
    -- allowed combinations of the three axes (PRD 5.2). Update all three columns in ONE statement.
    CONSTRAINT axes_consistent CHECK (
        (order_status = 'pending_payment'
            AND payment_status IN ('none','initiated','verifying','failed','unknown')
            AND settlement_status = 'not_applicable')
     OR (order_status IN ('awaiting_seller','accepted','ready_for_handover')
            AND payment_status = 'paid' AND settlement_status = 'held')
     OR (order_status = 'completed'
            AND payment_status = 'paid' AND settlement_status = 'credited')
     OR (order_status IN ('rejected','cancelled')
            AND payment_status IN ('none','failed','refund_pending','refunded','refund_failed')
            AND settlement_status = 'not_applicable')
     OR (order_status = 'disputed'
            AND payment_status IN ('paid','refund_pending','refunded')
            AND settlement_status IN ('withheld','not_applicable'))
    )
);

CREATE INDEX order_buyer        ON shop_order (buyer_id, created_at DESC);
CREATE INDEX order_seller_status ON shop_order (seller_id, order_status, created_at DESC);
-- job indexes: only the rows each job needs
CREATE INDEX order_expiry_job   ON shop_order (expires_at)        WHERE order_status = 'pending_payment';
CREATE INDEX order_sla_job      ON shop_order (sla_deadline_at)   WHERE order_status = 'awaiting_seller';
CREATE INDEX order_autocomplete ON shop_order (auto_complete_at)  WHERE order_status = 'ready_for_handover';

CREATE TABLE order_item (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id     bigint  NOT NULL REFERENCES shop_order(id),
    product_id   bigint  NOT NULL REFERENCES product(id),
    product_name text    NOT NULL,                            -- snapshot (BR-07)
    unit_price   bigint  NOT NULL CHECK (unit_price > 0),     -- snapshot (BR-07)
    quantity     integer NOT NULL CHECK (quantity > 0),
    line_total   bigint  NOT NULL,
    CONSTRAINT line_total_matches CHECK (line_total = unit_price * quantity),
    UNIQUE (order_id, product_id)
);

CREATE TABLE order_status_history (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id      bigint NOT NULL REFERENCES shop_order(id),
    from_status   text,
    to_status     text   NOT NULL,
    actor_type    text   NOT NULL CHECK (actor_type IN ('buyer','seller','admin','system')),
    actor_user_id bigint REFERENCES app_user(id),
    reason        text,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX order_history_order ON order_status_history (order_id, created_at);
```

The sum of `order_item.line_total` must equal `shop_order.subtotal_p`; the checkout service guarantees it and the integrity query in Section 8 verifies it.

### 3.6 Stock reservations and movements

```sql
CREATE TABLE stock_reservation (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_item_id bigint  NOT NULL UNIQUE REFERENCES order_item(id),
    product_id    bigint  NOT NULL REFERENCES product(id),
    quantity      integer NOT NULL CHECK (quantity > 0),
    status        text    NOT NULL DEFAULT 'active'
                  CHECK (status IN ('active','committed','released','expired')),
    expires_at    timestamptz NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    resolved_at   timestamptz
);
CREATE INDEX reservation_expiry_job ON stock_reservation (expires_at) WHERE status = 'active';
CREATE INDEX reservation_product    ON stock_reservation (product_id) WHERE status = 'active';

CREATE TABLE stock_movement (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id      bigint NOT NULL REFERENCES product(id),
    movement_type   text   NOT NULL CHECK (movement_type IN
        ('seller_edit','reserve','commit','release','expire','return','manual_adjust')),
    delta_on_hand   integer NOT NULL DEFAULT 0,
    delta_reserved  integer NOT NULL DEFAULT 0,
    reason          text,
    ref_type        text,                                     -- 'order' | 'user'
    ref_id          bigint,
    actor_user_id   bigint REFERENCES app_user(id),
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX stock_movement_product ON stock_movement (product_id, created_at DESC);
```

### 3.7 Payments and refunds

```sql
CREATE TABLE payment (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id         bigint NOT NULL REFERENCES shop_order(id),
    provider         text   NOT NULL CHECK (provider IN ('mock','sandbox','live')),
    authority        text   UNIQUE,                           -- set after the gateway answers (nullable until then)
    ref_id           text   UNIQUE,                           -- bank reference, set when verified
    amount           bigint NOT NULL CHECK (amount > 0),
    gateway_fee      bigint CHECK (gateway_fee >= 0),         -- from the gateway, never estimated (BR-28)
    status           text   NOT NULL DEFAULT 'created' CHECK (status IN
        ('created','initiated','verifying','paid','failed','unknown')),
    failure_reason   text,                                    -- e.g. 'amount_mismatch', 'declined', 'cancelled'
    idempotency_key  text   NOT NULL UNIQUE,
    last_inquired_at timestamptz,                             -- see design rule DR-2
    last_inquiry_result text,
    raw_response     jsonb,                                   -- no sensitive data (BR-23)
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    paid_at          timestamptz,
    CONSTRAINT authority_after_created CHECK (status IN ('created','failed') OR authority IS NOT NULL),
    CONSTRAINT paid_is_complete CHECK (
        status <> 'paid' OR (ref_id IS NOT NULL AND gateway_fee IS NOT NULL AND paid_at IS NOT NULL))
);
-- at most one paid payment per order (BR-18)
CREATE UNIQUE INDEX one_paid_payment_per_order ON payment (order_id) WHERE status = 'paid';
CREATE INDEX payment_order ON payment (order_id);
-- reconciliation job reads only unsettled payments
CREATE INDEX payment_reconcile_job ON payment (created_at)
    WHERE status IN ('initiated','verifying','unknown');

CREATE TABLE payment_event (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payment_id  bigint NOT NULL REFERENCES payment(id),
    event_type  text   NOT NULL CHECK (event_type IN
        ('request','callback','verify','inquiry','refund','security')),
    summary     jsonb  NOT NULL DEFAULT '{}'::jsonb,          -- never card data, never secrets
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX payment_event_payment ON payment_event (payment_id, created_at);

CREATE TABLE refund (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id        bigint NOT NULL REFERENCES shop_order(id),
    payment_id      bigint NOT NULL REFERENCES payment(id),
    amount          bigint NOT NULL CHECK (amount > 0),
    status          text   NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','success','failed')),
    provider_ref    text,
    idempotency_key text   NOT NULL UNIQUE,                   -- 'order:<id>:full'
    reason          text   NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT success_has_ref CHECK (status <> 'success' OR provider_ref IS NOT NULL)
);
CREATE INDEX refund_open ON refund (created_at) WHERE status IN ('pending','failed');
```

**Mapping of status columns.** `payment.status` describes one gateway attempt. `shop_order.payment_status` is the order-level summary: it mirrors the paid attempt and adds the refund states (`refund_pending` while the `refund` row is `pending`, `refunded` when `success`, `refund_failed` when `failed`).

---

## 3c. Schema Part C: Ledger, Payouts, Settings, Audit

### 3.8 Ledger

```sql
CREATE TABLE ledger_transaction (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_type  text   NOT NULL CHECK (event_type IN
        ('payment_paid','order_completed','payout_requested','payout_paid',
         'payout_rejected','payout_returned','refund_before_completion','admin_adjustment')),
    ref_type    text   NOT NULL CHECK (ref_type IN ('order','payout','refund','adjustment')),
    ref_id      bigint NOT NULL,
    description text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    -- the same business event can never be posted twice (idempotent postings)
    UNIQUE (event_type, ref_type, ref_id)
);

CREATE TABLE ledger_entry (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tx_id      bigint NOT NULL REFERENCES ledger_transaction(id),
    account    text   NOT NULL CHECK (account IN
        ('gateway_cash','gateway_fee_expense','seller_pending','seller_available',
         'seller_payout_hold','platform_fees_pending','platform_fees_earned','platform_adjustments')),
    seller_id  bigint REFERENCES seller_profile(user_id),
    amount     bigint NOT NULL CHECK (amount <> 0),           -- signed; skip zero lines in the app
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT seller_accounts_need_seller CHECK (
        (account IN ('seller_pending','seller_available','seller_payout_hold')) = (seller_id IS NOT NULL))
);
CREATE INDEX ledger_entry_tx     ON ledger_entry (tx_id);
CREATE INDEX ledger_entry_seller ON ledger_entry (seller_id, account) WHERE seller_id IS NOT NULL;
CREATE INDEX ledger_entry_account ON ledger_entry (account);
```

**Sign convention** (Architecture 8.1): each transaction sums to zero; assets and expenses are `+`; liabilities and revenue are `−`. A seller's wallet balance is therefore the **negated** sum of that seller's entries in a liability account. Postings that would create a zero-amount entry (for example a gateway fee of 0, or commission 0) simply omit that entry.

### 3.9 Payout requests

```sql
CREATE TABLE payout_request (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    seller_id      bigint NOT NULL REFERENCES seller_profile(user_id),
    payout_ref     text   NOT NULL UNIQUE,                    -- e.g. 'PO-000042'
    amount         bigint NOT NULL CHECK (amount > 0),
    status         text   NOT NULL DEFAULT 'requested'
                   CHECK (status IN ('requested','paid','rejected','failed')),
    iban_masked    text   NOT NULL,                           -- snapshot shown in the admin queue
    bank_reference text,
    paid_at        timestamptz,
    reviewed_by    bigint REFERENCES app_user(id),
    reviewed_at    timestamptz,
    reason         text,                                      -- required for rejected / failed
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT paid_is_recorded CHECK (
        status <> 'paid' OR (bank_reference IS NOT NULL AND paid_at IS NOT NULL AND reviewed_by IS NOT NULL)),
    CONSTRAINT negative_outcome_needs_reason CHECK (
        status NOT IN ('rejected','failed') OR reason IS NOT NULL)
);
-- one open request per seller (BR-31)
CREATE UNIQUE INDEX one_open_payout_per_seller ON payout_request (seller_id) WHERE status = 'requested';
CREATE INDEX payout_queue ON payout_request (created_at) WHERE status = 'requested';
```

Note: a request stays open (`requested`) until the admin marks it `paid` or `rejected`. `paid → failed` models a bank return after payment (PRD 5.5). The minimum payout and "no more than available" rules are service-level (they depend on settings and the ledger).

### 3.10 Settings and audit

```sql
CREATE TABLE system_setting (
    key         text PRIMARY KEY,
    value_int   bigint NOT NULL,
    description text,
    updated_by  bigint REFERENCES app_user(id),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT bps_range CHECK (key NOT IN ('commission_bps','buyer_fee_bps') OR value_int BETWEEN 0 AND 10000),
    CONSTRAINT non_negative CHECK (value_int >= 0)
);

CREATE TABLE system_setting_history (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key        text   NOT NULL,
    old_value  bigint,
    new_value  bigint NOT NULL,
    changed_by bigint REFERENCES app_user(id),
    reason     text   NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE audit_log (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_user_id bigint REFERENCES app_user(id),             -- NULL = system or unauthenticated
    action        text   NOT NULL,                            -- e.g. 'payout.mark_paid', 'security.forged_callback'
    target_type   text,
    target_id     bigint,
    before_state  jsonb,
    after_state   jsonb,
    reason        text,
    ip            inet,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_target ON audit_log (target_type, target_id);
CREATE INDEX audit_actor  ON audit_log (actor_user_id, created_at DESC);
CREATE INDEX audit_action ON audit_log (action, created_at DESC);
```

`payment_mode` is **not** a row in `system_setting`; it comes from the environment (PRD Section 11, AD-07).

---

## 4. Optional (P1) Tables

```sql
CREATE TABLE dispute (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id        bigint NOT NULL UNIQUE REFERENCES shop_order(id),
    buyer_text      text   NOT NULL,
    seller_response text,
    status          text   NOT NULL DEFAULT 'open' CHECK (status IN ('open','decided')),
    decision        text   CHECK (decision IN ('complete','refund')),
    decision_reason text,
    decided_by      bigint REFERENCES app_user(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    decided_at      timestamptz,
    CONSTRAINT decided_has_decision CHECK (status <> 'decided' OR (decision IS NOT NULL AND decision_reason IS NOT NULL))
);

CREATE TABLE notification (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    bigint NOT NULL REFERENCES app_user(id),
    type       text   NOT NULL,
    ref_type   text,
    ref_id     bigint,
    is_read    boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX notification_unread ON notification (user_id, created_at DESC) WHERE NOT is_read;

CREATE TABLE reconciliation_run (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_date   date NOT NULL UNIQUE,
    result     text NOT NULL CHECK (result IN ('clean','discrepancies')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE reconciliation_mismatch (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id      bigint NOT NULL REFERENCES reconciliation_run(id),
    payment_id  bigint REFERENCES payment(id),
    mismatch_type text NOT NULL CHECK (mismatch_type IN
        ('gateway_paid_here_missing','here_paid_gateway_missing','amount_difference','surplus')),
    review_status text NOT NULL DEFAULT 'open' CHECK (review_status IN ('open','reviewed')),
    admin_note  text,
    reviewed_by bigint REFERENCES app_user(id),
    reviewed_at timestamptz
);
```

If disputes are built, the `axes_consistent` constraint already allows `disputed` with `withheld`.

---

## 5. Triggers and Functions

### 5.1 Append-only tables

```sql
CREATE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% on % is not allowed: table is append-only', TG_OP, TG_TABLE_NAME;
END $$;

CREATE TRIGGER ledger_transaction_immutable BEFORE UPDATE OR DELETE ON ledger_transaction
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER ledger_entry_immutable BEFORE UPDATE OR DELETE ON ledger_entry
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER audit_log_immutable BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

CREATE TRIGGER ledger_transaction_no_truncate BEFORE TRUNCATE ON ledger_transaction
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
CREATE TRIGGER ledger_entry_no_truncate BEFORE TRUNCATE ON ledger_entry
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
```

### 5.2 Every ledger transaction must balance (checked at COMMIT)

```sql
CREATE FUNCTION check_ledger_tx_balanced() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    total bigint;
    n     integer;
BEGIN
    SELECT COALESCE(SUM(amount), 0), COUNT(*) INTO total, n
      FROM ledger_entry WHERE tx_id = NEW.tx_id;
    IF total <> 0 OR n < 2 THEN
        RAISE EXCEPTION 'ledger transaction % is unbalanced (sum=%, entries=%)', NEW.tx_id, total, n;
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ledger_entry_balanced
    AFTER INSERT ON ledger_entry
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION check_ledger_tx_balanced();

CREATE FUNCTION check_ledger_tx_has_entries() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM ledger_entry WHERE tx_id = NEW.id) THEN
        RAISE EXCEPTION 'ledger transaction % has no entries', NEW.id;
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ledger_transaction_has_entries
    AFTER INSERT ON ledger_transaction
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION check_ledger_tx_has_entries();
```

Because these triggers are **deferred**, a posting function can insert the transaction and all its entries in any order inside one database transaction; the check runs once at commit. If the sum is wrong, the whole transaction (including the order status change) rolls back. This is what guarantees AD-04.

### 5.3 `updated_at` helper (optional)

If you do not set `updated_at` in code, add a small `BEFORE UPDATE` trigger that sets it to `now()` on `store`, `product`, `payment`, `refund` and `payout_request`.

---

## 6. Views

```sql
-- Seller wallet: balances come only from the ledger (BR-34, AD-11)
CREATE VIEW v_seller_wallet AS
SELECT sp.user_id AS seller_id,
       COALESCE(-SUM(le.amount) FILTER (WHERE le.account = 'seller_pending'),     0) AS pending,
       COALESCE(-SUM(le.amount) FILTER (WHERE le.account = 'seller_available'),   0) AS available,
       COALESCE(-SUM(le.amount) FILTER (WHERE le.account = 'seller_payout_hold'), 0) AS payout_hold,
       COALESCE((SELECT SUM(pr.amount) FROM payout_request pr
                  WHERE pr.seller_id = sp.user_id AND pr.status = 'paid'), 0)     AS lifetime_paid_out
FROM seller_profile sp
LEFT JOIN ledger_entry le ON le.seller_id = sp.user_id
GROUP BY sp.user_id;

-- Platform summary: one row
CREATE VIEW v_platform_summary AS
SELECT COALESCE(-SUM(amount) FILTER (WHERE account = 'platform_fees_earned'),  0) AS fees_earned,
       COALESCE(-SUM(amount) FILTER (WHERE account = 'platform_fees_pending'), 0) AS fees_pending,
       COALESCE( SUM(amount) FILTER (WHERE account = 'gateway_fee_expense'),   0) AS gateway_fees,
       COALESCE( SUM(amount) FILTER (WHERE account = 'gateway_cash'),          0) AS cash_held
FROM ledger_entry;

-- Wallet transaction list: a readable view over ledger entries (PRD 11, never an editable table)
CREATE VIEW v_wallet_transaction AS
SELECT le.id,
       le.seller_id,
       lt.event_type,
       le.account,
       -le.amount AS amount,         -- positive = increases the seller's balance in that bucket
       lt.ref_type,
       lt.ref_id,
       lt.created_at
FROM ledger_entry le
JOIN ledger_transaction lt ON lt.id = le.tx_id
WHERE le.seller_id IS NOT NULL;
```

The seller-facing code always queries these views with `WHERE seller_id = :current_seller` (SEC-12). `v_platform_summary` is admin-only.

---

## 7. Key SQL Patterns

### 7.1 Stock (the only legal way, BR-01)

```sql
-- reserve (zero rows updated = not enough stock; abort the checkout)
UPDATE product
   SET stock_reserved = stock_reserved + :q, updated_at = now()
 WHERE id = :product_id AND is_active
   AND stock_on_hand - stock_reserved >= :q;

-- commit on payment paid
UPDATE product
   SET stock_on_hand = stock_on_hand - :q, stock_reserved = stock_reserved - :q, updated_at = now()
 WHERE id = :product_id;

-- release / expire
UPDATE product SET stock_reserved = stock_reserved - :q, updated_at = now() WHERE id = :product_id;

-- return stock after rejection or cancellation before ready_for_handover
UPDATE product SET stock_on_hand = stock_on_hand + :q, updated_at = now() WHERE id = :product_id;
```

Reserve products in ascending `product.id` order to avoid deadlocks (Architecture 9.2). Every statement is followed by a `stock_movement` insert and a `stock_reservation` status update in the same transaction.

### 7.2 Payment callback (verify) under lock

```sql
BEGIN;
SELECT id, order_id, status, amount FROM payment WHERE authority = :authority FOR UPDATE;
-- if no row: reject, write audit_log (security.unknown_authority), COMMIT
-- if status = 'paid': return the stored result, change nothing, COMMIT
-- otherwise call the adapter's verify, then in this same transaction:
UPDATE payment SET status = 'paid', ref_id = :ref_id, gateway_fee = :fee,
                   paid_at = now(), updated_at = now() WHERE id = :payment_id;
UPDATE shop_order
   SET order_status = 'awaiting_seller', payment_status = 'paid', settlement_status = 'held',
       paid_at = now(), sla_deadline_at = now() + (:sla_hours * interval '1 hour')
 WHERE id = :order_id AND order_status = 'pending_payment';
-- reservation: status 'committed'; product stock commit (7.1); stock_movement rows
-- ledger: post 'payment_paid' (transaction + entries); order_status_history; audit_log
COMMIT;
```

The `one_paid_payment_per_order` index is the last line of defense: even if two verifies raced past the lock, the second `UPDATE` to `paid` would fail and roll back.

### 7.3 Ledger postings (shape only)

```sql
-- example: payment paid, A = 1,200,000, G = 12,000, S = 1,140,000, C+B = 60,000
INSERT INTO ledger_transaction (event_type, ref_type, ref_id) VALUES ('payment_paid', 'order', :order_id)
  RETURNING id;                                              -- :tx
INSERT INTO ledger_entry (tx_id, account, seller_id, amount) VALUES
  (:tx, 'gateway_cash',          NULL,       1188000),     -- A - G
  (:tx, 'gateway_fee_expense',   NULL,         12000),     -- G
  (:tx, 'seller_pending',        :seller_id, -1140000),    -- -S
  (:tx, 'platform_fees_pending', NULL,        -60000);     -- -(C + B)
-- sum = 0; the UNIQUE (event_type, ref_type, ref_id) makes a second posting of this event impossible
```

### 7.4 Payout request

```sql
BEGIN;
SELECT user_id FROM seller_profile WHERE user_id = :seller_id FOR UPDATE;   -- serialises this seller's wallet actions
-- available balance, read under the lock:
SELECT available FROM v_seller_wallet WHERE seller_id = :seller_id;
-- service checks: seller approved, payout_details_status = 'approved',
--                 amount >= min_payout_amount, amount <= available
INSERT INTO payout_request (seller_id, payout_ref, amount, iban_masked) VALUES (...);  -- fails if one is already open
-- post 'payout_requested': seller_available +X, seller_payout_hold -X
COMMIT;
```

### 7.5 Mark payout paid (idempotent)

```sql
BEGIN;
SELECT status FROM payout_request WHERE id = :id FOR UPDATE;
-- if already 'paid': do nothing, COMMIT
UPDATE payout_request SET status = 'paid', bank_reference = :ref, paid_at = now(),
                          reviewed_by = :admin_id, reviewed_at = now(), updated_at = now()
 WHERE id = :id AND status = 'requested';
-- post 'payout_paid': seller_payout_hold +X, gateway_cash -X; audit_log
COMMIT;
```

### 7.6 Job selection with `SKIP LOCKED`

```sql
-- reservation expiry job: skip orders that still have an unresolved payment (design rule DR-2)
SELECT o.id
  FROM shop_order o
 WHERE o.order_status = 'pending_payment' AND o.expires_at < now()
   AND NOT EXISTS (
        SELECT 1 FROM payment p
         WHERE p.order_id = o.id
           AND ( p.status IN ('verifying','unknown')
              OR (p.status = 'initiated'
                  AND (p.last_inquired_at IS NULL OR p.last_inquired_at < o.expires_at)) ))
 ORDER BY o.expires_at
 LIMIT 50
 FOR UPDATE OF o SKIP LOCKED;

-- reconciliation job
SELECT id FROM payment
 WHERE status IN ('initiated','verifying','unknown') AND created_at < now() - interval '5 minutes'
 ORDER BY created_at LIMIT 50
 FOR UPDATE SKIP LOCKED;
```

---

## 8. Integrity Check Queries

Each should return **zero rows** (or the stated value). Run them after every integration test and from the P1 data-health page.

```sql
-- 1. Ledger sums to zero overall (expect 0)
SELECT COALESCE(SUM(amount), 0) AS total FROM ledger_entry;

-- 2. No unbalanced ledger transaction
SELECT tx_id, SUM(amount) FROM ledger_entry GROUP BY tx_id HAVING SUM(amount) <> 0;

-- 3. stock_reserved equals the sum of active reservations
SELECT p.id, p.stock_reserved, COALESCE(r.q, 0) AS active_reserved
  FROM product p
  LEFT JOIN (SELECT product_id, SUM(quantity) AS q FROM stock_reservation
              WHERE status = 'active' GROUP BY product_id) r ON r.product_id = p.id
 WHERE p.stock_reserved <> COALESCE(r.q, 0);

-- 4. Order total equals the sum of its lines
SELECT o.id FROM shop_order o
  JOIN order_item i ON i.order_id = o.id
 GROUP BY o.id, o.subtotal_p HAVING SUM(i.line_total) <> o.subtotal_p;

-- 5. Every paid order has exactly one paid payment and one 'payment_paid' ledger transaction
SELECT o.id FROM shop_order o
 WHERE o.payment_status IN ('paid','refund_pending','refunded','refund_failed')
   AND ( (SELECT COUNT(*) FROM payment p WHERE p.order_id = o.id AND p.status = 'paid') <> 1
      OR NOT EXISTS (SELECT 1 FROM ledger_transaction t
                      WHERE t.event_type = 'payment_paid' AND t.ref_type = 'order' AND t.ref_id = o.id) );

-- 6. Completed orders have a completion posting; others do not
SELECT o.id FROM shop_order o
 WHERE (o.order_status = 'completed') <> EXISTS (
        SELECT 1 FROM ledger_transaction t
         WHERE t.event_type = 'order_completed' AND t.ref_type = 'order' AND t.ref_id = o.id);

-- 7. Seller pending balance equals the sum of S of that seller's held orders
SELECT w.seller_id, w.pending, COALESCE(h.s_total, 0) AS expected
  FROM v_seller_wallet w
  LEFT JOIN (SELECT seller_id, SUM(seller_net_s) AS s_total FROM shop_order
              WHERE settlement_status IN ('held','withheld') GROUP BY seller_id) h
         ON h.seller_id = w.seller_id
 WHERE w.pending <> COALESCE(h.s_total, 0);

-- 8. No negative wallet bucket (until adjustments exist, P1)
SELECT seller_id FROM v_seller_wallet WHERE pending < 0 OR available < 0 OR payout_hold < 0;

-- 9. Payout hold equals the sum of open payout requests
SELECT w.seller_id, w.payout_hold, COALESCE(p.open_total, 0) AS open_requests
  FROM v_seller_wallet w
  LEFT JOIN (SELECT seller_id, SUM(amount) AS open_total FROM payout_request
              WHERE status = 'requested' GROUP BY seller_id) p ON p.seller_id = w.seller_id
 WHERE w.payout_hold <> COALESCE(p.open_total, 0);
```

Checks 7 and 9 assume no admin adjustments exist; when adjustments (P1) are added, extend them to include `admin_adjustment` transactions.

---

## 9. Seed Data

```sql
INSERT INTO system_setting (key, value_int, description) VALUES
  ('commission_bps',       500,     'Platform commission on the seller side, in basis points (5%)'),
  ('buyer_fee_bps',        0,       'Buyer service fee, in basis points'),
  ('commission_min',       0,       'Minimum commission per order, rials (C_min)'),
  ('min_order_amount',     100000,  'Minimum order amount, rials'),
  ('min_payout_amount',    500000,  'Minimum payout request, rials'),
  ('reservation_ttl_min',  15,      'Reservation time-to-live, minutes (demo: 3)'),
  ('seller_sla_hours',     12,      'Seller acceptance deadline, hours (demo: 5 min via override)'),
  ('auto_complete_hours',  48,      'Auto-complete after ready_for_handover, hours (demo: 5 min via override)');

INSERT INTO category (name, sort_order) VALUES
  ('Cosmetics', 1), ('Food', 2), ('Clothing', 3), ('Handmade', 4);
```

**Demo data** (PRD 12.4) is created by the seed script, not by SQL in this file: admin `09000000000`; buyers `09000000001` to `09000000003`; sellers `09000000011` ("Glow Room", approved), `09000000012` ("Midnight Bites", approved), `09000000013` (pending); about 8 products including "Last Item Demo" with `stock_on_hand = 1`, one with stock 0 and one inactive; seller 0011 with an already completed order so `available` is above 500,000 rials.

**Sub-hour timers.** `seller_sla_hours` and `auto_complete_hours` are whole hours, but the demo needs minutes. Either store minutes instead of hours (`seller_sla_minutes = 720`, `auto_complete_minutes = 2880`) or let the settings function accept an environment override in mock mode. Using **minutes** in the table is simpler; if you do, rename the two settings before building.

---

## 10. Mock-Mode Tables

Created only when `PAYMENT_MODE=mock`, in their own schemas, with their own migration. In `live` mode neither schema exists.

```sql
CREATE SCHEMA mock_gateway;
CREATE SCHEMA demo;

CREATE TABLE mock_gateway.mock_transaction (
    authority      text PRIMARY KEY,
    order_ref      text   NOT NULL,                           -- the app's order id, as sent by createPayment
    amount         bigint NOT NULL CHECK (amount > 0),
    callback_url   text   NOT NULL,
    scenario       text   NOT NULL DEFAULT 'S1',
    status         text   NOT NULL DEFAULT 'created'
                   CHECK (status IN ('created','paid','failed','cancelled','abandoned')),
    ref_id         text   UNIQUE,
    fee            bigint CHECK (fee >= 0),                   -- min(round(amount * 1%), 60000)
    verify_count   integer NOT NULL DEFAULT 0,
    refund_status  text   CHECK (refund_status IN ('pending','success','failed')),
    refund_ref     text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    paid_at        timestamptz,
    refunded_at    timestamptz
);

CREATE TABLE demo.dev_inbox (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    phone      text   NOT NULL,
    code       text   NOT NULL,                               -- plain text on purpose: demo only
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX dev_inbox_recent ON demo.dev_inbox (phone, created_at DESC);
```

These tables are deliberately **separate from the app's tables**, with no foreign keys into them, so the mock behaves like an outside system (PRD 17.3).

---

## 11. Migrations and Django Notes

**Order of migrations**
1. `0001_accounts`: `app_user`, `user_role`, OTP tables, `seller_profile`
2. `0002_catalog`: `category`, `store`, `product`, `product_image`, `cart`, `cart_item`
3. `0003_orders`: `shop_order`, `order_item`, `order_status_history`, `order_number_seq`, stock tables
4. `0004_payments`: `payment`, `payment_event`, `refund`
5. `0005_ledger`: ledger tables, triggers (Section 5), views (Section 6)
6. `0006_wallet_settings_audit`: `payout_request`, `system_setting*`, `audit_log` and their triggers
7. `0007_seed_settings`: Section 9 inserts
8. Mock-only migration for Section 10, applied only in mock mode
9. P1 tables (Section 4) when those features start

**With Django**
- Make `app_user` the custom user model (`AbstractBaseUser` with phone as `USERNAME_FIELD`, no password; set an unusable password).
- Use models for the tables and `RunSQL` operations for: `CHECK` constraints Django cannot express, **partial unique indexes** (or Django's `UniqueConstraint(condition=...)`, which is supported), triggers, functions and views.
- Declare views as `managed = False` models, read-only.
- Use `bigint` identity keys (`BigAutoField`) and `models.BigIntegerField` for every money column.
- Keep the encryption in a custom field or helper; the database sees only `bytea`.
- Add a test that fails if a migration drops or renames any constraint named in this document.

**Using the schema outside Django:** the SQL runs as written; wrap it in your migration tool of choice.

---

## 12. Roles and Permissions

| Role | Used by | Rights |
|---|---|---|
| `dorm_owner` | Migrations and demo reset only | Owns all objects; can disable triggers |
| `dorm_app` | `web` and `scheduler` | `SELECT`, `INSERT`, `UPDATE` on normal tables; `INSERT` and `SELECT` only on `ledger_transaction`, `ledger_entry`, `audit_log`, `order_status_history`, `stock_movement`, `payment_event`, `system_setting_history`; `USAGE` on sequences |
| `dorm_readonly` (optional) | Reporting, debugging | `SELECT` only |

```sql
-- live mode (a single role is acceptable in local and demo)
REVOKE UPDATE, DELETE, TRUNCATE ON ledger_transaction, ledger_entry, audit_log FROM dorm_app;
```

The append-only triggers in Section 5 protect these tables even if a single role is used.

---

## 13. Design Rules and Decisions

| ID | Rule | Reason |
|---|---|---|
| DR-1 | Update `order_status`, `payment_status` and `settlement_status` **in one `UPDATE`**. | `axes_consistent` is checked per statement; changing the axes in separate statements would fail the check. |
| DR-2 | The expiry job must **not cancel** an order whose payment is `verifying` or `unknown`, or `initiated` and not yet inquired **after** the order's `expires_at`. It asks the adapter (`inquire`) first and cancels only after the answer is "not paid". | Otherwise a payment whose callback was lost (scenario S5) could be cancelled while money was actually taken, leaving a paid-but-cancelled order. Late-payment handling (P1) would normally cover this; this rule closes the gap in P0. **The PRD does not state this explicitly; consider adding it to PRD 5.3.4 and BR-21.** |
| DR-3 | Ledger postings are idempotent through `UNIQUE (event_type, ref_type, ref_id)`. | A retried job or callback can never double-credit. |
| DR-4 | The deferred balance trigger is a **safety net**, not the primary check. The posting functions still validate sums and are unit-tested (T-18). | Fail early in code; fail safe in the database. |
| DR-5 | Wallet balances are views over the ledger. No counter columns for money. | One source of truth (AD-11). |
| DR-6 | Never delete business rows. Cancelled orders, failed payments and rejected payouts stay. | Traceability (PRD G2). |
| DR-7 | `demo reset` recreates the database from a seed dump (or runs as `dorm_owner` and disables the append-only triggers inside one session). It never runs in `live`. | Append-only triggers block `TRUNCATE`, by design. |
| DR-8 | One `payment` row per gateway attempt; retries create a new row with a new `idempotency_key` and `authority`. | Each authority and attempt stays traceable; at most one becomes `paid`. |
| DR-9 | Only IDs in the app's own namespaces cross into the mock schema, as plain text (`order_ref`); no foreign keys. | Keeps the mock an external system. |
| DR-10 | Sub-hour demo timers: store SLA and auto-complete as **minutes** (Section 9). | Demo values are 5 minutes. |

---

## 14. Traceability: PRD Constraint to Database Mechanism

| PRD requirement | Database mechanism |
|---|---|
| BR-01 No overselling | `stock_bounds` CHECK; atomic conditional `UPDATE` (7.1) |
| BR-05 Release exactly once | `stock_reservation.status` guarded `UPDATE ... WHERE status='active'` |
| BR-07 Price snapshot | `order_item.unit_price`, `product_name` |
| BR-10 Seller cannot buy own store | `buyer_is_not_seller` CHECK |
| BR-12 Valid transitions only | Service transition table plus `axes_consistent` CHECK and `order_status_history` |
| BR-16 to BR-19 Payment correctness | `payment` UNIQUE `authority`, `ref_id`; `one_paid_payment_per_order`; `FOR UPDATE` verify |
| BR-25, BR-26 Money math and snapshot | `bigint` columns; `amount_invariant`, `split_invariant` CHECKs |
| BR-29 Ledger append-only and balanced | Immutability triggers; deferred balance trigger; UNIQUE posting key |
| BR-30 Wallet credit timing | Postings `payment_paid` then `order_completed` only |
| BR-31 One open payout, within balance | `one_open_payout_per_seller`; balance check under `seller_profile ... FOR UPDATE` |
| BR-32 Payout idempotency | Row lock; `UNIQUE payout_ref`; `paid_is_recorded` CHECK |
| BR-34, SEC-12 Seller isolation | `seller_id` columns on orders, entries, payouts; views queried with `seller_id` filter |
| BR-35 Identity before payout | `approved_payout_complete` CHECK; service precondition |
| BR-37 Refund idempotency | `refund.idempotency_key` UNIQUE |
| BR-45, SEC-09 Settings and audit | `system_setting_history`; `audit_log` append-only |
| PRV-03 Encrypted identity data | `bytea` columns written by the app; `iban_masked` for display |
| AC-12, T-36 Live-mode lockout | Mock tables in separate schemas created only in mock mode |

---

*End of document. Keep this file and the migrations in sync: any schema change goes in a new migration and updates the matching section here.*
