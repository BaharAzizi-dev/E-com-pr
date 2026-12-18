"""Mock gateway's own transaction store (PRD 12.3, Demo Mode only).

This is the **gateway side**: it owns ``mock_gateway.mock_transaction`` and is
the only module that touches that table. The app never reads it — the app goes
through ``payments.gateway.PaymentGateway``, exactly like it would with a real
provider. ``Django`` cannot model a schema-qualified ``db_table`` (it would
quote ``mock_gateway.mock_transaction`` as a single identifier), so every query
here is deliberate raw SQL.

Rules enforced like a real gateway (PRD 12.3): ``verify`` succeeds only when
the transaction is actually ``paid`` **and** the amount matches; before payment
it returns ``not_paid``; a second ``verify`` returns ``already_verified``; an
authority can be paid once. Mock fee: ``min(round(amount * 1%), 60000)``.
No card data is collected, stored or logged anywhere (BR-23).
"""
import secrets

from django.db import connection, transaction

from core.money import round_half_up_bps
from core.settings_reader import get_mock_refund_mode
from payments.gateway import GatewayError

# Scenarios the pay page may trigger (PRD 12.3). S7-S9 and S11 are P1 and are
# not built in Phase 4; S12 (refund modes) is exercised through refund().
PAYABLE_SCENARIOS = frozenset({'S1', 'S2', 'S3', 'S4', 'S5', 'S6'})
# S10 does not change the transaction: it only fires a forged callback.
FORGED_SCENARIO = 'S10'


def mock_fee(amount):
    """Illustrative mock fee ``min(round(amount * 1%), 60000)`` (PRD 12.3)."""
    return min(round_half_up_bps(int(amount), 100), 60_000)


def create_transaction(*, amount, callback_url, order_ref):
    """Create a pending gateway transaction; return ``(authority, pay_url)``."""
    amount = int(amount)
    if amount <= 0:
        raise GatewayError('amount must be positive')
    authority = secrets.token_hex(16)
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO mock_gateway.mock_transaction '
            '(authority, order_ref, amount, callback_url) '
            'VALUES (%s, %s, %s, %s)',
            [authority, str(order_ref), amount, callback_url],
        )
    return authority, f'/mock-gateway/pay/{authority}'


def get_transaction(authority):
    """Return the raw transaction row as a dict, or ``None``."""
    with connection.cursor() as cur:
        cur.execute(
            'SELECT authority, order_ref, amount, callback_url, scenario, status, '
            'ref_id, fee, verify_count, refund_status, refund_ref, '
            'created_at, paid_at, refunded_at '
            'FROM mock_gateway.mock_transaction WHERE authority = %s',
            [authority],
        )
        row = cur.fetchone()
        if row is None:
            return None
        columns = [c[0] for c in cur.description]
    return dict(zip(columns, row, strict=True))


def recent_transactions(limit=20):
    """Most recent gateway-side transactions for the Demo Controls link page."""
    with connection.cursor() as cur:
        cur.execute(
            'SELECT authority, order_ref, amount, status, scenario, created_at '
            'FROM mock_gateway.mock_transaction ORDER BY created_at DESC, authority DESC LIMIT %s',
            [int(limit)],
        )
        rows = cur.fetchall()
    keys = ('authority', 'order_ref', 'amount', 'status', 'scenario', 'created_at')
    return [dict(zip(keys, row, strict=True)) for row in rows]


def pay(authority, scenario):
    """Apply one pay-page scenario. Returns the updated transaction dict.

    ``S1``/``S5``/``S6`` mark the transaction paid (generating ``ref_id`` and
    ``fee``), ``S2`` fails it, ``S3`` cancels it, ``S4`` abandons it. An
    authority can be paid once: any second attempt on a non-``created``
    transaction raises :class:`GatewayError`.
    """
    if scenario not in PAYABLE_SCENARIOS:
        raise GatewayError(f'unknown scenario {scenario!r}')
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            'SELECT status, amount FROM mock_gateway.mock_transaction '
            'WHERE authority = %s FOR UPDATE',
            [authority],
        )
        row = cur.fetchone()
        if row is None:
            raise GatewayError('unknown authority')
        status, amount = row
        if status != 'created':
            raise GatewayError(f'transaction already {status}; an authority can be paid once')

        if scenario in ('S1', 'S5', 'S6'):
            new_status = 'paid'
            cur.execute(
                'UPDATE mock_gateway.mock_transaction '
                'SET status = %s, scenario = %s, ref_id = %s, fee = %s, paid_at = now() '
                'WHERE authority = %s',
                [new_status, scenario, secrets.token_hex(12), mock_fee(amount), authority],
            )
        else:
            new_status = {'S2': 'failed', 'S3': 'cancelled', 'S4': 'abandoned'}[scenario]
            cur.execute(
                'UPDATE mock_gateway.mock_transaction '
                'SET status = %s, scenario = %s WHERE authority = %s',
                [new_status, scenario, authority],
            )
    return get_transaction(authority)


def verify(authority, expected_amount):
    """Server-to-server verification (PRD 12.2).

    Returns ``(status, ref_id, fee)`` with status ``paid`` / ``not_paid`` /
    ``already_verified`` / ``error``. ``paid`` requires the transaction to
    actually be paid **and** its amount to equal ``expected_amount``; a second
    call returns ``already_verified`` with the same stored ``ref_id``/``fee``.
    """
    tx = get_transaction(authority)
    if tx is None:
        return 'error', None, None
    if int(tx['amount']) != int(expected_amount):
        # Amount mismatch never yields money: the app must not advance.
        return 'error', None, None
    if tx['status'] != 'paid':
        return 'not_paid', None, None
    with connection.cursor() as cur:
        cur.execute(
            'UPDATE mock_gateway.mock_transaction SET verify_count = verify_count + 1 '
            'WHERE authority = %s RETURNING verify_count, ref_id, fee',
            [authority],
        )
        verify_count, ref_id, fee = cur.fetchone()
    if verify_count > 1:
        return 'already_verified', ref_id, fee
    return 'paid', ref_id, fee


def inquire(authority):
    """Reconciliation query (PRD 12.2): return ``(status, ref_id, fee)``."""
    tx = get_transaction(authority)
    if tx is None:
        raise GatewayError('unknown authority')
    status = {
        'paid': 'paid',
        'failed': 'failed',
        'cancelled': 'failed',
        'abandoned': 'abandoned',
        'created': 'pending',
    }[tx['status']]
    return status, tx['ref_id'], tx['fee']


def refund(*, ref_id, amount, reason):
    """Full refund honouring ``MOCK_REFUND_MODE`` (PRD S12, 12.3).

    ``success`` marks the refund ``success`` at once, ``delayed`` leaves it
    ``pending`` (the job that later confirms it is Phase 5/6) and ``fail``
    marks it ``failed``. Refunding a non-paid transaction or an amount other
    than the full transaction amount returns ``failed``. Re-refunding an
    already-successful refund returns the stored result without side effects.
    """
    mode = get_mock_refund_mode()
    if mode not in ('success', 'delayed', 'fail'):
        raise GatewayError(f'unknown MOCK_REFUND_MODE {mode!r}')

    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            'SELECT status, amount, refund_status, refund_ref '
            'FROM mock_gateway.mock_transaction WHERE ref_id = %s FOR UPDATE',
            [ref_id],
        )
        row = cur.fetchone()
        if row is None:
            return 'failed', None
        status, tx_amount, refund_status, refund_ref = row
        if refund_status == 'success':
            # Idempotent: one refund_ref, no second side effect.
            return 'success', refund_ref
        if status != 'paid' or int(amount) != int(tx_amount):
            return 'failed', None
        if mode == 'delayed':
            # Leave it pending and schedule the confirmation: about 60 s later
            # the inquiry (poll_refunds) observes success. `refunded_at` holds
            # the due moment while the refund is still pending; the real
            # confirmation time replaces it when inquiry succeeds.
            cur.execute(
                'UPDATE mock_gateway.mock_transaction '
                "SET refund_status = 'pending', refunded_at = now() + interval '60 seconds' "
                'WHERE ref_id = %s',
                [ref_id],
            )
            return 'pending', None
        if mode == 'fail':
            cur.execute(
                'UPDATE mock_gateway.mock_transaction '
                'SET refund_status = %s WHERE ref_id = %s',
                ['failed', ref_id],
            )
            return 'failed', None
        new_refund_ref = secrets.token_hex(12)
        cur.execute(
            'UPDATE mock_gateway.mock_transaction '
            "SET refund_status = 'success', refund_ref = %s, refunded_at = now() "
            'WHERE ref_id = %s',
            [new_refund_ref, ref_id],
        )
        return 'success', new_refund_ref


def inquire_refund(ref_id):
    """Return ``(status, refund_ref)`` for one original payment reference.

    This is the only way a ``delayed`` refund becomes ``success``: once the
    scheduled ``refunded_at`` moment has passed, the gateway itself generates
    the ``refund_ref`` and reports success (BR-37: never assumed by the app).
    ``success`` and ``failed`` are stable; an unknown ``ref_id`` or a payment
    with no refund request returns ``not_found`` so the caller can submit once.
    """
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            'SELECT refund_status, refund_ref, refunded_at '
            'FROM mock_gateway.mock_transaction WHERE ref_id = %s FOR UPDATE',
            [ref_id],
        )
        row = cur.fetchone()
        if row is None:
            return 'not_found', None
        refund_status, refund_ref, refunded_at = row
        if refund_status == 'success':
            return 'success', refund_ref
        if refund_status == 'failed':
            return 'failed', None
        if refund_status == 'pending':
            cur.execute('SELECT now() >= %s', [refunded_at])
            if not cur.fetchone()[0]:
                return 'pending', None
            new_refund_ref = secrets.token_hex(12)
            cur.execute(
                'UPDATE mock_gateway.mock_transaction '
                "SET refund_status = 'success', refund_ref = %s, refunded_at = now() "
                'WHERE ref_id = %s',
                [new_refund_ref, ref_id],
            )
            return 'success', new_refund_ref
        return 'not_found', None
