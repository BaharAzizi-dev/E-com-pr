"""Double-entry ledger posting service (F-14, PRD 5.4, AC-08).

Only the payment-``paid`` event is posted in Phase 5. The other PRD 5.4 events
(completed, payouts, refunds, adjustments) belong to Phase 6/7/8 and are
deliberately absent rather than stubbed: a fake posting would corrupt balances.

Every posting is written in the caller's database transaction (PRD 5.4 rule 1).
The service rejects a transaction whose entries do not sum to zero and an order
whose snapshotted amounts violate ``A = S + C + B`` (PRD 3.2, BR-29).
"""
from django.db import connection, transaction

from core.money import invariant_holds
from ledger.models import LedgerEntry, LedgerTransaction

# PRD 5.4 account list. Keeping it here means a typo is a LedgerError instead
# of a database CHECK violation with a less useful message.
ACCOUNTS = frozenset({
    'gateway_cash',
    'gateway_fee_expense',
    'seller_pending',
    'seller_available',
    'seller_payout_hold',
    'platform_fees_pending',
    'platform_fees_earned',
    'platform_adjustments',
})

SELLER_ACCOUNTS = frozenset({
    'seller_pending',
    'seller_available',
    'seller_payout_hold',
})


class LedgerError(Exception):
    """A posting that would break the financial invariants."""


def _validate_order_snapshot(order):
    """Reject an order whose stored money does not satisfy PRD 3.2."""
    a = int(order.amount_a)
    p = int(order.subtotal_p)
    b = int(order.buyer_fee_b)
    c = int(order.commission_c)
    s = int(order.seller_net_s)
    if a != p + b:
        raise LedgerError('order violates A = P + B')
    if not invariant_holds(a, s, c, b):
        raise LedgerError('order violates A = S + C + B')
    if c < 0 or c > p or s < 0 or b < 0:
        raise LedgerError('order amounts are outside the allowed range')


def _write_transaction(*, event_type, ref_type, ref_id, description, entries):
    """Insert one balanced transaction; return it (idempotent by business key).

    ``entries`` is a sequence of ``(account, seller_id, amount)``. Zero lines
    are skipped because the schema forbids them. The caller must already hold
    the row lock that serialises this business event.
    """
    normalised = []
    for account, seller_id, amount in entries:
        amount = int(amount)
        if account not in ACCOUNTS:
            raise LedgerError(f'unknown ledger account {account!r}')
        if (account in SELLER_ACCOUNTS) != (seller_id is not None):
            raise LedgerError(f'{account} needs exactly the matching seller_id')
        if amount:
            normalised.append((account, seller_id, amount))

    if sum(amount for _, _, amount in normalised) != 0:
        raise LedgerError('ledger transaction does not sum to zero')
    if len(normalised) < 2:
        # PostgreSQL's balance trigger also demands at least two lines.
        raise LedgerError('a ledger transaction needs at least two entries')

    existing = LedgerTransaction.objects.filter(
        event_type=event_type, ref_type=ref_type, ref_id=ref_id
    ).first()
    if existing is not None:
        return existing

    with transaction.atomic():
        tx = LedgerTransaction.objects.create(
            event_type=event_type,
            ref_type=ref_type,
            ref_id=ref_id,
            description=description,
        )
        LedgerEntry.objects.bulk_create([
            LedgerEntry(tx_id=tx.id, account=account, seller_id=seller_id, amount=amount)
            for account, seller_id, amount in normalised
        ])
    return tx


def post_payment_paid(*, payment, order):
    """Post the PRD 5.4 "Payment paid" entries for one verified payment.

    ``gateway_cash`` +(A−G); ``gateway_fee_expense`` +G;
    ``seller_pending`` −S; ``platform_fees_pending`` −(C+B).

    ``G`` is the fee the gateway reported and is stored on the payment
    (BR-28); it is never estimated. The entries sum to zero because the order
    satisfies ``A = S + C + B``.
    """
    _validate_order_snapshot(order)
    gateway_fee = payment.gateway_fee
    if gateway_fee is None:
        raise LedgerError('the gateway fee is required before posting a paid event')
    gateway_fee = int(gateway_fee)
    if gateway_fee < 0:
        raise LedgerError('the gateway fee cannot be negative')

    seller_id = int(order.seller_id)
    return _write_transaction(
        event_type='payment_paid',
        ref_type='order',
        ref_id=int(order.id),
        description=f'payment {payment.id} verified for order {order.order_number}',
        entries=[
            ('gateway_cash', None, int(order.amount_a) - gateway_fee),
            ('gateway_fee_expense', None, gateway_fee),
            ('seller_pending', seller_id, -int(order.seller_net_s)),
            (
                'platform_fees_pending',
                None,
                -(int(order.commission_c) + int(order.buyer_fee_b)),
            ),
        ],
    )


def post_order_completed(*, order):
    """Post the PRD 5.4 "Order completed" entries for one order (T-20).

    ``seller_pending`` +S, ``seller_available`` -S, ``platform_fees_pending``
    +(C+B), ``platform_fees_earned`` -(C+B). The seller's liability moves from
    pending to available; the platform's fee liability becomes earned. The
    unique business key makes a repeated completion a no-op.
    """
    _validate_order_snapshot(order)
    seller_id = int(order.seller_id)
    fees = int(order.commission_c) + int(order.buyer_fee_b)
    return _write_transaction(
        event_type='order_completed',
        ref_type='order',
        ref_id=int(order.id),
        description=f'order {order.order_number} completed',
        entries=[
            ('seller_pending', seller_id, int(order.seller_net_s)),
            ('seller_available', seller_id, -int(order.seller_net_s)),
            ('platform_fees_pending', None, fees),
            ('platform_fees_earned', None, -fees),
        ],
    )


def post_refund_before_completion(*, refund, order):
    """Post the PRD 5.4 "Refund before completion" entries (F-13, BR-37/38/39).

    ``gateway_cash`` -A, ``seller_pending`` +S, ``platform_fees_pending``
    +(C+B). The gateway fee expense entry stays exactly as the paid event wrote
    it (BR-38): only the returned amount leaves the gateway cash account, and
    the platform bears the fee. Because the completion event never posted, the
    seller has nothing available to claw back and ``platform_fees_earned``
    stays empty, so no commission is earned on a refunded order (BR-39).

    The unique business key ``(refund_before_completion, refund, refund.id)``
    and the caller's refund-row lock make a duplicate confirmation post one set.
    """
    _validate_order_snapshot(order)
    seller_id = int(order.seller_id)
    amount = int(order.amount_a)
    fees = int(order.commission_c) + int(order.buyer_fee_b)
    return _write_transaction(
        event_type='refund_before_completion',
        ref_type='refund',
        ref_id=int(refund.id),
        description=f'refund {refund.id} for order {order.order_number}',
        entries=[
            ('gateway_cash', None, -amount),
            ('seller_pending', seller_id, int(order.seller_net_s)),
            ('platform_fees_pending', None, fees),
        ],
    )


def _payout_amount(payout):
    amount = int(payout.amount)
    if amount <= 0:
        raise LedgerError('a payout amount must be positive')
    return int(payout.seller_id), amount


def post_payout_requested(*, payout):
    """Post the PRD 5.4 "Payout requested (X)" entries (F-15, T-21).

    ``seller_available`` +X; ``seller_payout_hold`` -X. The unique business key
    ``(payout_requested, payout, payout.id)`` and the caller's payout lock make
    a repeated request a no-op.
    """
    seller_id, amount = _payout_amount(payout)
    return _write_transaction(
        event_type='payout_requested',
        ref_type='payout',
        ref_id=int(payout.id),
        description=f'payout {payout.payout_ref} requested',
        entries=[
            ('seller_available', seller_id, amount),
            ('seller_payout_hold', seller_id, -amount),
        ],
    )


def post_payout_paid(*, payout):
    """Post the PRD 5.4 "Payout marked paid" entries (F-15, T-22).

    ``seller_payout_hold`` +X; ``gateway_cash`` -X. The business key prevents a
    second click from posting a second set.
    """
    seller_id, amount = _payout_amount(payout)
    return _write_transaction(
        event_type='payout_paid',
        ref_type='payout',
        ref_id=int(payout.id),
        description=f'payout {payout.payout_ref} marked paid ({payout.bank_reference})',
        entries=[
            ('seller_payout_hold', seller_id, amount),
            ('gateway_cash', None, -amount),
        ],
    )


def post_payout_rejected(*, payout):
    """Post the PRD 5.4 "Payout rejected" entries (F-15, T-22).

    ``seller_payout_hold`` +X; ``seller_available`` -X: the held amount moves
    back to the seller's available balance.
    """
    seller_id, amount = _payout_amount(payout)
    return _write_transaction(
        event_type='payout_rejected',
        ref_type='payout',
        ref_id=int(payout.id),
        description=f'payout {payout.payout_ref} rejected',
        entries=[
            ('seller_payout_hold', seller_id, amount),
            ('seller_available', seller_id, -amount),
        ],
    )


def post_payout_returned(*, payout):
    """Post the PRD 5.4 "Payout returned by bank (after paid)" entries.

    ``gateway_cash`` +X; ``seller_available`` -X: a paid payout returned by the
    bank credits the seller's available balance again (F-15, T-22).
    """
    seller_id, amount = _payout_amount(payout)
    return _write_transaction(
        event_type='payout_returned',
        ref_type='payout',
        ref_id=int(payout.id),
        description=f'payout {payout.payout_ref} returned by bank',
        entries=[
            ('gateway_cash', None, amount),
            ('seller_available', seller_id, -amount),
        ],
    )


def post_admin_adjustment(*, seller_id, amount, reason, adjustment_id):
    """Post one compensating admin adjustment (PRD 5.4, F-15, P1 UI).

    ``amount`` is signed: positive credits the seller's available balance
    (``seller_available`` -Y, ``platform_adjustments`` +Y); negative debits it.
    A reason is mandatory and the transaction must sum to zero. The admin UI
    and negative-balance rules (BR-36) remain P1 and are not built here.
    """
    reason = (reason or '').strip()
    if not reason:
        raise LedgerError('reason is required for an admin adjustment')
    amount = int(amount)
    if amount == 0:
        raise LedgerError('an admin adjustment cannot be zero')
    seller_id = int(seller_id)
    return _write_transaction(
        event_type='admin_adjustment',
        ref_type='adjustment',
        ref_id=int(adjustment_id),
        description=f'admin adjustment: {reason}',
        entries=[
            ('seller_available', seller_id, -amount),
            ('platform_adjustments', None, amount),
        ],
    )


def seller_wallet(seller_id):
    """Read the ledger-backed wallet view for one seller (PRD 5.5)."""
    with connection.cursor() as cur:
        cur.execute(
            'SELECT pending, available, payout_hold, lifetime_paid_out '
            'FROM v_seller_wallet WHERE seller_id = %s',
            [seller_id],
        )
        row = cur.fetchone()
    if row is None:
        return {'pending': 0, 'available': 0, 'payout_hold': 0, 'lifetime_paid_out': 0}
    return {
        'pending': row[0],
        'available': row[1],
        'payout_hold': row[2],
        'lifetime_paid_out': row[3],
    }


def seller_entries_total(seller_id):
    """Return the sum of one seller's ledger entries (negative = owed)."""
    with connection.cursor() as cur:
        cur.execute(
            'SELECT COALESCE(SUM(amount), 0) FROM ledger_entry WHERE seller_id = %s',
            [seller_id],
        )
        return cur.fetchone()[0]


def wallet_matches_ledger(seller_id):
    """PRD 5.4 check 5 / AC-09: wallet buckets equal the seller's entries."""
    wallet = seller_wallet(seller_id)
    buckets = wallet['pending'] + wallet['available'] + wallet['payout_hold']
    # Liability entries are negative; the displayed balance is their negation.
    return buckets == -seller_entries_total(seller_id)


def all_seller_wallets():
    """Ledger-backed balances for every seller (admin reports, PRD 5.6)."""
    with connection.cursor() as cur:
        cur.execute(
            'SELECT seller_id, pending, available, payout_hold, lifetime_paid_out '
            'FROM v_seller_wallet ORDER BY seller_id'
        )
        return [
            {
                'seller_id': row[0],
                'pending': row[1],
                'available': row[2],
                'payout_hold': row[3],
                'lifetime_paid_out': row[4],
            }
            for row in cur.fetchall()
        ]


def platform_summary():
    """Read ``v_platform_summary`` (PRD 5.4/5.6, AC-10)."""
    with connection.cursor() as cur:
        cur.execute(
            'SELECT fees_earned, fees_pending, gateway_fees, cash_held '
            'FROM v_platform_summary'
        )
        row = cur.fetchone()
    if row is None:
        return {
            'fees_earned': 0,
            'fees_pending': 0,
            'gateway_fees': 0,
            'cash_held': 0,
        }
    return {
        'fees_earned': int(row[0] or 0),
        'fees_pending': int(row[1] or 0),
        'gateway_fees': int(row[2] or 0),
        'cash_held': int(row[3] or 0),
    }


def platform_ledger_figures():
    """Derive dashboard figures strictly from ledger entries/transactions.

    Formulas (PRD 5.4/5.6, exact definitions in PROGRESS.md):
    * completed sales volume = ΣA over ``order_completed`` postings, i.e. the
      positive ``seller_pending`` S plus ``platform_fees_pending`` C+B lines
      whose sum is S+C+B=A (BR-29);
    * refunds = ΣA refunded, i.e. ``gateway_cash`` -A on
      ``refund_before_completion`` postings;
    * net revenue N = fees_earned - gateway_fees (earned C+B minus all gateway
      fees G, including fees retained on refunded payments per BR-38);
    * escrow balance = ``cash_held`` (ledger ``gateway_cash`` sum).
    """
    summary = platform_summary()
    with connection.cursor() as cur:
        cur.execute(
            "SELECT COALESCE(SUM(e.amount), 0), COUNT(DISTINCT t.id) "
            "FROM ledger_transaction t JOIN ledger_entry e ON e.tx_id = t.id "
            "WHERE t.event_type = 'order_completed' "
            "AND e.account IN ('seller_pending', 'platform_fees_pending')"
        )
        volume, completed_count = cur.fetchone()
        cur.execute(
            "SELECT COALESCE(-SUM(e.amount), 0), COUNT(DISTINCT t.id) "
            "FROM ledger_transaction t JOIN ledger_entry e ON e.tx_id = t.id "
            "WHERE t.event_type = 'refund_before_completion' "
            "AND e.account = 'gateway_cash'"
        )
        refunds, refund_count = cur.fetchone()
        cur.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM ledger_entry "
            "WHERE account = 'platform_adjustments'"
        )
        adjustments = int(cur.fetchone()[0] or 0)
    wallets = all_seller_wallets()
    seller_pending = sum(w['pending'] for w in wallets)
    seller_available = sum(w['available'] for w in wallets)
    seller_hold = sum(w['payout_hold'] for w in wallets)
    seller_total = seller_pending + seller_available + seller_hold
    fees_earned = summary['fees_earned']
    fees_pending = summary['fees_pending']
    gateway_fees = summary['gateway_fees']
    cash_held = summary['cash_held']
    # Sum of every ledger entry is zero:
    # cash_held + gateway_fees - seller_total - fees_pending - fees_earned
    # + adjustments = 0
    expected_cash_plus_fees = (
        seller_total + fees_pending + fees_earned - adjustments
    )
    return {
        **summary,
        'completed_sales_volume': int(volume or 0),
        'completed_sales_count': int(completed_count or 0),
        'refunds_total': int(refunds or 0),
        'refunds_count': int(refund_count or 0),
        'net_revenue': fees_earned - gateway_fees,
        'escrow_balance': cash_held,
        'seller_pending_total': seller_pending,
        'seller_available_total': seller_available,
        'seller_payout_hold_total': seller_hold,
        'seller_total_liability': seller_total,
        'platform_adjustments_total': adjustments,
        'reconciliation_expected': expected_cash_plus_fees,
        'reconciliation_actual': cash_held + gateway_fees,
        'reconciled': cash_held + gateway_fees == expected_cash_plus_fees,
        'wallets': wallets,
    }


def ledger_is_balanced():
    """Return ``True`` when every ledger transaction sums to zero."""
    with connection.cursor() as cur:
        cur.execute(
            'SELECT COUNT(*) FROM ('
            '  SELECT tx_id FROM ledger_entry GROUP BY tx_id '
            '  HAVING SUM(amount) <> 0 OR COUNT(*) < 2'
            ') AS broken'
        )
        return cur.fetchone()[0] == 0
