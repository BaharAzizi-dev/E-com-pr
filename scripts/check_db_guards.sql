-- Database guard checks for the demo runbook.
-- Run with:
--   psql -h localhost -p 5432 -U postgres -d dorm_marketplace -f scripts\check_db_guards.sql
-- The script only reads definitions; the live checks run inside transactions and roll back.

\echo '1) stock_bounds: CHECK (stock_reserved >= 0 AND stock_reserved <= stock_on_hand) -> physical stock can never be below reserved stock.'
SELECT conname AS constraint_name, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE conname = 'stock_bounds';

\echo '2) one_paid_payment_per_order: partial UNIQUE index on payment(order_id) WHERE status = paid -> an order can have at most one paid payment.'
SELECT indexname, indexdef
FROM pg_indexes
WHERE indexname = 'one_paid_payment_per_order';

\echo '3) Ledger and audit-log immutability triggers -> UPDATE, DELETE and TRUNCATE are rejected by the database.'
SELECT c.relname AS table_name, t.tgname AS trigger_name, pg_get_triggerdef(t.oid) AS definition
FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid
WHERE t.tgname IN (
    'ledger_transaction_immutable', 'ledger_entry_immutable', 'audit_log_immutable',
    'ledger_transaction_no_truncate', 'ledger_entry_no_truncate', 'audit_log_no_truncate'
)
ORDER BY c.relname, t.tgname;

\echo '4) Live check: stock_bounds rejects reserved > on_hand (transaction rolled back).'
BEGIN;
DO $$
DECLARE
    pid bigint;
BEGIN
    SELECT id INTO pid FROM product ORDER BY id LIMIT 1;
    IF pid IS NULL THEN
        RAISE NOTICE 'no product rows; run seed_demo first';
        RETURN;
    END IF;
    BEGIN
        UPDATE product SET stock_reserved = stock_on_hand + 1 WHERE id = pid;
        RAISE NOTICE 'UNEXPECTED: stock_bounds did not fire';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'stock_bounds fired: %', SQLERRM;
    END;
END $$;
ROLLBACK;

\echo '5) Live check: audit_log UPDATE and DELETE are rejected (transaction rolled back).'
BEGIN;
DO $$
DECLARE
    aid bigint;
BEGIN
    INSERT INTO audit_log (action, reason)
    VALUES ('runbook.trigger_check', 'runbook immutability check')
    RETURNING id INTO aid;

    BEGIN
        UPDATE audit_log SET action = 'tampered' WHERE id = aid;
        RAISE NOTICE 'UNEXPECTED: audit_log UPDATE succeeded';
    EXCEPTION WHEN OTHERS THEN
        RAISE NOTICE 'audit_log UPDATE blocked: %', SQLERRM;
    END;

    BEGIN
        DELETE FROM audit_log WHERE id = aid;
        RAISE NOTICE 'UNEXPECTED: audit_log DELETE succeeded';
    EXCEPTION WHEN OTHERS THEN
        RAISE NOTICE 'audit_log DELETE blocked: %', SQLERRM;
    END;
END $$;
ROLLBACK;

\echo '6) Live check: ledger_transaction / ledger_entry UPDATE are rejected (transaction rolled back).'
BEGIN;
DO $$
DECLARE
    tx bigint;
BEGIN
    INSERT INTO ledger_transaction (event_type, ref_type, ref_id, description)
    VALUES ('admin_adjustment', 'adjustment', 999999999, 'runbook immutability check')
    RETURNING id INTO tx;

    INSERT INTO ledger_entry (tx_id, account, amount)
    VALUES (tx, 'gateway_cash', 100), (tx, 'platform_adjustments', -100);

    BEGIN
        UPDATE ledger_transaction SET description = 'tampered' WHERE id = tx;
        RAISE NOTICE 'UNEXPECTED: ledger_transaction UPDATE succeeded';
    EXCEPTION WHEN OTHERS THEN
        RAISE NOTICE 'ledger_transaction UPDATE blocked: %', SQLERRM;
    END;

    BEGIN
        UPDATE ledger_entry SET amount = amount + 1 WHERE tx_id = tx;
        RAISE NOTICE 'UNEXPECTED: ledger_entry UPDATE succeeded';
    EXCEPTION WHEN OTHERS THEN
        RAISE NOTICE 'ledger_entry UPDATE blocked: %', SQLERRM;
    END;
END $$;
ROLLBACK;
