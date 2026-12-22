"""Mock-only one-click demo reset (PRD 12.5, F-17, AC-12).

The design and its limits are documented in ``PROGRESS.md`` (Phase 9 work log,
"Step 6 reset design"). In short: this service refuses to run outside
``PAYMENT_MODE=mock`` and for any non-admin. Inside one PostgreSQL transaction
it temporarily disables the append-only USER triggers on exactly
``ledger_entry``, ``ledger_transaction`` and ``audit_log``, deletes all domain
and demo rows with plain ``DELETE`` statements in foreign-key order (never
``TRUNCATE ... CASCADE`` and never dropping constraints/trigger definitions),
immediately re-enables the same triggers, restores the eight default
``system_setting`` rows and calls the real ``seed_demo`` command. PostgreSQL
DDL is transactional, so a failure rolls back both the deletes and the trigger
state.

After the seed the service appends one ``demo.reset`` Audit Log row with the
actor, reason, old/new counts and IP. Nothing outside this mock-only path can
disable the append-only triggers.
"""
from contextlib import contextmanager
from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.db import connection, transaction

from accounts.mixins import get_user_roles
from core.audit import write_audit

CONFIRMATION_TOKEN = 'RESET-DEMO'

# Exact defaults inserted by core/0001_initial (schema.sql).
SYSTEM_SETTING_DEFAULTS = (
    ('commission_bps', 500, 'Platform commission on the seller side, in basis points (5%)'),
    ('buyer_fee_bps', 0, 'Buyer service fee, in basis points'),
    ('commission_min', 0, 'Minimum commission per order, rials (C_min)'),
    ('min_order_amount', 100000, 'Minimum order amount, rials'),
    ('min_payout_amount', 500000, 'Minimum payout request, rials'),
    ('reservation_ttl_min', 15, 'Reservation time-to-live, minutes (demo: 3)'),
    ('seller_sla_hours', 12, 'Seller acceptance deadline, hours (demo: 5 min via override)'),
    ('auto_complete_hours', 48, 'Auto-complete after ready_for_handover, hours (demo: 5 min via override)'),
)

# All domain + mock/demo tables. Framework tables (migrations, sessions,
# permissions) are deliberately not touched.
ALL_TABLES = (
    'app_user',
    'password_reset_token',
    'user_role',
    'otp_challenge',
    'otp_rate_counter',
    'seller_profile',
    'category',
    'store',
    'product',
    'product_image',
    'cart',
    'cart_item',
    'shop_order',
    'order_item',
    'order_status_history',
    'stock_reservation',
    'stock_movement',
    'payment',
    'payment_event',
    'refund',
    'ledger_transaction',
    'ledger_entry',
    'payout_request',
    'system_setting',
    'system_setting_history',
    'audit_log',
    'dispute',
    'notification',
    'reconciliation_run',
    'reconciliation_mismatch',
    'mock_gateway.mock_transaction',
    'demo.dev_inbox',
    'demo.setting',
)

# Leaf tables first, then parents. Plain DELETE only; no CASCADE.
DELETE_ORDER = (
    'mock_gateway.mock_transaction',
    'demo.dev_inbox',
    'demo.setting',
    'cart_item',
    'cart',
    'stock_reservation',
    'stock_movement',
    'refund',
    'payment_event',
    'payout_request',
    'ledger_entry',
    'ledger_transaction',
    'payment',
    'order_status_history',
    'order_item',
    'dispute',
    'shop_order',
    'notification',
    'reconciliation_mismatch',
    'reconciliation_run',
    'product_image',
    'product',
    'store',
    'seller_profile',
    'system_setting_history',
    'system_setting',
    'audit_log',
    'user_role',
    'password_reset_token',
    'otp_challenge',
    'otp_rate_counter',
    'app_user',
    'category',
)

APPEND_ONLY_TABLES = ('ledger_entry', 'ledger_transaction', 'audit_log')


class ResetRefused(ValueError):
    """The reset request was rejected before changing anything."""


def _is_mock_mode():
    return str(getattr(settings, 'PAYMENT_MODE', '')).lower() == 'mock'


@contextmanager
def _append_only_triggers_temporarily_disabled():
    """Disable the three append-only USER trigger sets on this connection.

    Callers must already be inside a transaction. The same transaction
    re-enables the triggers right after the deletes; if anything raises before
    that point, PostgreSQL rolls back the whole transaction and the triggers
    remain enabled exactly as before. Trigger definitions are never changed.
    """
    with connection.cursor() as cur:
        for table in APPEND_ONLY_TABLES:
            cur.execute(f'ALTER TABLE "{table}" DISABLE TRIGGER USER')
    completed = False
    try:
        yield
        completed = True
    finally:
        # In the normal path the connection is healthy and this re-enables the
        # triggers before any later write. If the body raised an SQL error the
        # transaction is aborted, so the savepoint/outer rollback restores the
        # enabled state; no extra SQL is attempted on the aborted connection.
        if completed:
            with connection.cursor() as cur:
                for table in APPEND_ONLY_TABLES:
                    cur.execute(f'ALTER TABLE "{table}" ENABLE TRIGGER USER')
                # Restore the schema's DEFERRABLE INITIALLY DEFERRED mode that
                # the reset flushes to IMMEDIATE before altering the tables.
                cur.execute('SET CONSTRAINTS ALL DEFERRED')


def _qualified(table):
    """Quote each part of a possibly schema-qualified table name."""
    return '.'.join(f'"{part}"' for part in table.split('.'))


def _table_counts():
    counts = {}
    with connection.cursor() as cur:
        for table in ALL_TABLES:
            cur.execute(f'SELECT count(*) FROM {_qualified(table)}')
            counts[table] = cur.fetchone()[0]
    return counts


def _delete_all_rows():
    with connection.cursor() as cur:
        for table in DELETE_ORDER:
            cur.execute(f'DELETE FROM {_qualified(table)}')


def _restore_system_settings():
    with connection.cursor() as cur:
        cur.execute('DELETE FROM system_setting')
        for key, value_int, description in SYSTEM_SETTING_DEFAULTS:
            cur.execute(
                'INSERT INTO system_setting (key, value_int, description) '
                'VALUES (%s, %s, %s)',
                [key, value_int, description],
            )


def validate_reset_request(*, confirmation, reason):
    if str(confirmation or '').strip() != CONFIRMATION_TOKEN:
        raise ResetRefused(
            f'type {CONFIRMATION_TOKEN} exactly to confirm the demo reset'
        )
    reason = str(reason or '').strip()
    if not reason:
        raise ResetRefused('a reason is required for the demo reset')
    return reason


def reset_demo_data(
    actor,
    *,
    confirmation,
    reason,
    ip=None,
    stdout=None,
):
    """Reset the mock demo database and re-seed it with ``seed_demo``.

    Returns a summary dict. Raises :class:`ResetRefused` before touching the
    database when the mode, actor, confirmation token or reason is invalid.
    """
    if not _is_mock_mode():
        raise ResetRefused('demo reset is only available when PAYMENT_MODE=mock')
    if actor is None or not getattr(actor, 'is_authenticated', False):
        raise ResetRefused('authentication required')
    if 'admin' not in get_user_roles(actor.id):
        raise ResetRefused('active admin role required')
    reason = validate_reset_request(confirmation=confirmation, reason=reason)
    actor_phone = actor.phone

    seed_output = stdout if stdout is not None else StringIO()
    with transaction.atomic():
        with connection.cursor() as cur:
            # Flush any deferred constraint-trigger events from earlier writes
            # in this transaction; PostgreSQL refuses ALTER TABLE while a
            # table has pending trigger events.
            cur.execute('SET CONSTRAINTS ALL IMMEDIATE')
            table_list = ', '.join(_qualified(table) for table in ALL_TABLES)
            cur.execute(f'LOCK TABLE {table_list} IN ACCESS EXCLUSIVE MODE')

        before_counts = _table_counts()

        # The savepoint guarantees that an error while the append-only
        # triggers are disabled rolls the DDL back to the enabled state before
        # the exception leaves this block.
        with transaction.atomic(), _append_only_triggers_temporarily_disabled():
            _delete_all_rows()
            _restore_system_settings()
        # Context manager exited normally: triggers are enabled again.

        # Recreate the exact fresh-seed state through the real seed command
        # (which itself runs the real order/payment/ledger flow).
        call_command('seed_demo', stdout=seed_output)

        after_counts = _table_counts()
        # The seeded admin account has a new id; point the audit row at it.
        new_actor_id = None
        with connection.cursor() as cur:
            cur.execute(
                'SELECT u.id FROM app_user u '
                'JOIN user_role r ON r.user_id = u.id '
                "WHERE u.phone = %s AND r.role = 'admin' AND r.status = 'active' "
                'AND u.status = %s',
                [actor_phone, 'active'],
            )
            row = cur.fetchone()
            if row is not None:
                new_actor_id = row[0]
        write_audit(
            new_actor_id,
            'demo.reset',
            target_type='demo',
            target_id=None,
            before_state={'counts': before_counts, 'actor_phone': actor_phone},
            after_state={'counts': after_counts, 'actor_phone': actor_phone},
            reason=reason,
            ip=ip,
            requires_reason=True,
        )
    return {
        'actor_phone': actor_phone,
        'reason': reason,
        'before_counts': before_counts,
        'after_counts': after_counts,
        'seed_output': seed_output.getvalue(),
    }
