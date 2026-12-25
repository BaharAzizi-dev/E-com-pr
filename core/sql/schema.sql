CREATE TABLE app_user (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    phone         text        NOT NULL UNIQUE
                  CONSTRAINT phone_format CHECK (phone ~ '^09[0-9]{9}$'),
    display_name  text        NOT NULL DEFAULT '',
    telegram_id   text        NOT NULL DEFAULT '',              -- optional, owner/admin only
    status        text        NOT NULL DEFAULT 'active'
                  CONSTRAINT user_status_valid CHECK (status IN ('active','blocked')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz,
    password      text
);

CREATE TABLE password_reset_token (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    token_hash   text   NOT NULL UNIQUE,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    consumed_at  timestamptz,
    issued_by_id bigint REFERENCES app_user(id) ON DELETE SET NULL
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
    status                text   NOT NULL DEFAULT 'active'
                          CHECK (status IN ('active','inactive','deleted')),
    deleted_at            timestamptz,                        -- set only for permanent soft delete
    delivery_instructions text   NOT NULL DEFAULT '',          -- shown to buyer from 'accepted' (OD-20)
    delivery_contact      text,                                -- optional, same visibility
    public_room_label     varchar(30) NOT NULL DEFAULT '',     -- optional opt-in public label
    show_public_room      boolean NOT NULL DEFAULT false,      -- seller consent, default OFF
    room_consent_prompted boolean NOT NULL DEFAULT false,      -- first-open modal state
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT store_deleted_consistent CHECK ((status = 'deleted') = (deleted_at IS NOT NULL))
);

CREATE TABLE product (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    store_id       bigint  NOT NULL REFERENCES store(id),
    category_id    bigint  NOT NULL REFERENCES category(id),
    name           text    NOT NULL,
    description    text    NOT NULL DEFAULT '',
    price          bigint  NOT NULL CONSTRAINT price_positive CHECK (price > 0),
    unit           varchar(15) NOT NULL DEFAULT '',
    badge          varchar(20) NOT NULL DEFAULT '',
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
    sort_order smallint NOT NULL CHECK (sort_order BETWEEN 1 AND 5),      -- max 5 images
    UNIQUE (product_id, sort_order)
);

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
    created_at timestamptz NOT NULL DEFAULT now(),
    event_key  text,
    message    text   NOT NULL DEFAULT '',
    link       text   NOT NULL DEFAULT ''
);
CREATE INDEX notification_unread ON notification (user_id, created_at DESC) WHERE NOT is_read;
CREATE UNIQUE INDEX notification_user_event_key_uniq ON notification (user_id, event_key);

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