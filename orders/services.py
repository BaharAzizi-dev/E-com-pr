"""Order state machine and fulfilment transitions (PRD 5.2, BR-12, F-11/F-12).

Every accepted transition is applied in one row-locked transaction, updates all
three status axes in one statement where they change, and writes exactly one
``order_status_history`` row with actor, time and reason. Anything outside the
PRD 5.2 table raises :class:`OrderTransitionError` before touching the order;
callers turn that into HTTP 409 and the attempt is logged (BR-12).

Disputes (P1, F-21) are deliberately absent from the allowlist. Refund *money*
belongs to Phase 7; a paid order cancelled or rejected here moves to
``refund_pending`` and returns its stock, but no Refund row or refund ledger
posting is faked.
"""
import logging
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from core.audit import write_audit
from core.settings_reader import get_demo_timer_override, get_system_setting
from inventory.services import release_reservation, return_committed_reservation
from ledger.services import post_order_completed
from orders.models import Order, Payment

logger = logging.getLogger(__name__)


class OrderTransitionError(Exception):
    """A transition outside PRD 5.2, or one whose conditions are not met."""


# PRD 5.2 transition table. ``actors`` is the complete set allowed for that
# edge; ``reason_required`` is enforced on top of the database CHECK.
ALLOWED_TRANSITIONS = {
    ('pending_payment', 'awaiting_seller'): {'actors': {'system'}},
    ('pending_payment', 'cancelled'): {
        'actors': {'buyer', 'system', 'admin'},
        'reason_required': True,
        # PRD 7.5: the buyer cancels free; seller/admin cancellations need a
        # reason. The system always supplies one (gateway_unavailable, TTL).
        'reason_exempt_actors': {'buyer'},
    },
    ('awaiting_seller', 'accepted'): {'actors': {'seller'}},
    ('awaiting_seller', 'rejected'): {
        'actors': {'seller'}, 'reason_required': True,
    },
    ('awaiting_seller', 'cancelled'): {
        'actors': {'buyer', 'system', 'admin'},
        'reason_required': True,
        'reason_exempt_actors': {'buyer'},
    },
    ('accepted', 'ready_for_handover'): {'actors': {'seller'}},
    ('accepted', 'cancelled'): {
        'actors': {'seller', 'admin'}, 'reason_required': True,
    },
    # Admin may cancel any non-terminal order (PRD 5.2 last rows). Nobody
    # cancels ready_for_handover directly except admin with a reason.
    ('ready_for_handover', 'cancelled'): {
        'actors': {'admin'}, 'reason_required': True,
    },
    ('ready_for_handover', 'completed'): {'actors': {'buyer', 'system'}},
}

TERMINAL_STATUSES = frozenset({'completed', 'cancelled', 'rejected'})

# A cancelled/rejected order may carry these payment statuses (PRD 5.2 axes).
CANCELABLE_PAYMENT_STATUSES = frozenset({'none', 'failed'})
PAID_LIKE_STATUSES = frozenset({'paid'})
IN_FLIGHT_PAYMENT_STATUSES = frozenset({'initiated', 'verifying', 'unknown'})


def _seller_sla_deadline(now):
    """Deadline for the seller to accept, honouring the demo override.

    ``settings_reader`` documents ``DEMO_SELLER_SLA_MIN`` as *minutes* and the
    stored ``seller_sla_hours`` as *hours*; this helper keeps that distinction.
    """
    override = get_demo_timer_override('seller_sla_hours')
    if override is not None:
        return now + timedelta(minutes=override)
    hours = get_system_setting('seller_sla_hours', 12)
    return now + timedelta(hours=int(hours))


def _auto_complete_deadline(now):
    """Deadline for auto-completion after ``ready_for_handover`` (PRD 5.5)."""
    override = get_demo_timer_override('auto_complete_hours')
    if override is not None:
        return now + timedelta(minutes=override)
    hours = get_system_setting('auto_complete_hours', 48)
    return now + timedelta(hours=int(hours))


def _write_history(order_id, from_status, to_status, *, actor_type, actor_user_id, reason):
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO order_status_history '
            '(order_id, from_status, to_status, actor_type, actor_user_id, reason, created_at) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s)',
            [order_id, from_status, to_status, actor_type, actor_user_id, reason, timezone.now()],
        )


def _log_rejection(order, to_status, actor_type, reason):
    """Log and audit a refused transition; the order itself stays untouched."""
    logger.warning(
        'order_transition_rejected order=%s from=%s to=%s actor=%s reason=%s',
        order.id, order.order_status, to_status, actor_type, reason,
    )
    write_audit(
        None,
        'order.transition_rejected',
        target_type='order',
        target_id=order.id,
        reason=reason,
        after_state={
            'from_status': order.order_status,
            'to_status': to_status,
            'actor_type': actor_type,
        },
    )


def _reject(order, to_status, actor_type, message, reason=None):
    _log_rejection(order, to_status, actor_type, reason or message)
    raise OrderTransitionError(message)


def _check_actor(order, to_status, actor_type, actor_user_id):
    rule = ALLOWED_TRANSITIONS.get((order.order_status, to_status))
    if rule is None:
        _reject(
            order, to_status, actor_type,
            f'انتقال {order.order_status} به {to_status} مجاز نیست.',
            reason='illegal_transition',
        )
    if actor_type not in rule['actors']:
        _reject(
            order, to_status, actor_type,
            'این نقش اجازهٔ این تغییر وضعیت را ندارد.',
            reason='actor_not_allowed',
        )
    if (
        actor_type == 'seller' and actor_user_id is not None
        and str(actor_user_id) != str(order.seller_id)
    ):
        _reject(
            order, to_status, actor_type,
            'این سفارش به فروشگاه شما تعلق ندارد.',
            reason='not_order_seller',
        )
    if (
        actor_type == 'buyer' and actor_user_id is not None
        and str(actor_user_id) != str(order.buyer_id)
    ):
        _reject(
            order, to_status, actor_type,
            'این سفارش به شما تعلق ندارد.',
            reason='not_order_buyer',
        )


def _return_stock(order, *, reason, actor_user_id):
    """Return stock for a paid order cancelled before handover (BR-06).

    Active reservations are released; committed reservations (paid orders) are
    returned by increasing ``on_hand`` exactly once. Both helpers lock the row
    and are no-ops for an already resolved reservation.
    """
    item_ids = list(order.items.values_list('id', flat=True))
    if not item_ids:
        return
    with connection.cursor() as cur:
        cur.execute(
            "SELECT id FROM stock_reservation "
            "WHERE order_item_id = ANY(%s) AND status IN ('active','committed') "
            "ORDER BY id",
            [item_ids],
        )
        reservation_ids = [row[0] for row in cur.fetchall()]
    for reservation_id in reservation_ids:
        with connection.cursor() as cur:
            cur.execute(
                'SELECT status FROM stock_reservation WHERE id = %s',
                [reservation_id],
            )
            row = cur.fetchone()
        if row is None:
            continue
        if row[0] == 'active':
            release_reservation(
                reservation_id, reason=reason, actor_user_id=actor_user_id
            )
        elif row[0] == 'committed':
            return_committed_reservation(
                reservation_id, reason=reason, actor_user_id=actor_user_id
            )


def transition_order(order, to_status, *, actor_type, actor_user_id=None, reason=None):
    """Apply one PRD 5.2 transition to ``order``; return the updated order.

    The row is locked with ``SELECT ... FOR UPDATE`` so two concurrent callers
    cannot both apply the transition, and the caller's in-memory status must
    still match the database row. Effects that belong to the transition
    (timestamps, axes, stock return, completion ledger) are written in the same
    transaction as the status change and its history row.
    """
    from_status = order.order_status
    reason = (reason or '').strip() or None
    _check_actor(order, to_status, actor_type, actor_user_id)

    rule = ALLOWED_TRANSITIONS[(from_status, to_status)]
    if (
        rule.get('reason_required') and not reason
        and actor_type not in rule.get('reason_exempt_actors', frozenset())
    ):
        _reject(
            order, to_status, actor_type,
            'این تغییر وضعیت دلیل می‌خواهد.', reason='reason_required',
        )
    if to_status in ('cancelled', 'rejected') and not reason:
        # PRD 7.5: the buyer's cancellation reason is optional, while the DB
        # CHECK ``cancel_needs_reason`` still needs a non-null stored value.
        reason = 'buyer_cancelled' if actor_type == 'buyer' else 'cancelled'

    now = timezone.now()
    # PRD 5.2: only a verified paid payment may advance the order. The real
    # caller marks the payment row paid in the same transaction before calling;
    # the order's own axis is still ``initiated`` then.
    if (
        to_status == 'awaiting_seller'
        and order.payment_status != 'paid'
        and not Payment.objects.filter(
            order_id=order.id, status='paid'
        ).exists()
    ):
        _reject(
            order, to_status, actor_type,
            'پرداخت هنوز تایید نشده است.', reason='payment_not_verified',
        )
    if to_status in ('cancelled', 'rejected'):
        if order.payment_status in IN_FLIGHT_PAYMENT_STATUSES:
            _reject(
                order, to_status, actor_type,
                'سفارش با پرداخت در جریان قابل لغو نیست.',
                reason='payment_in_flight',
            )
        if order.payment_status not in (
            CANCELABLE_PAYMENT_STATUSES | PAID_LIKE_STATUSES
        ):
            _reject(
                order, to_status, actor_type,
                'وضعیت پرداخت اجازهٔ این تغییر را نمی‌دهد.',
                reason='payment_not_cancelable',
            )
    if (
        to_status == 'accepted'
        and order.sla_deadline_at is not None and now > order.sla_deadline_at
    ):
        _reject(
            order, to_status, actor_type,
            'مهلت پذیرش سفارش گذشته است.', reason='sla_expired',
        )
    if to_status == 'completed' and order.payment_status != 'paid':
        _reject(
            order, to_status, actor_type,
            'سفارش پرداخت‌شده نیست.', reason='payment_not_paid',
        )

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.order_status != from_status:
            _reject(
                locked, to_status, actor_type,
                'وضعیت سفارش همزمان تغییر کرده است.', reason='status_changed',
            )

        fields = ['order_status']
        locked.order_status = to_status

        if to_status == 'awaiting_seller':
            # One statement updates all three axes so the DB CHECK
            # ``axes_consistent`` always sees a valid combination.
            locked.payment_status = 'paid'
            locked.settlement_status = 'held'
            locked.paid_at = now
            locked.sla_deadline_at = _seller_sla_deadline(now)
            fields += ['payment_status', 'settlement_status', 'paid_at', 'sla_deadline_at']
        elif to_status == 'accepted':
            locked.accepted_at = now
            fields += ['accepted_at']
        elif to_status == 'ready_for_handover':
            locked.ready_at = now
            locked.auto_complete_at = _auto_complete_deadline(now)
            fields += ['ready_at', 'auto_complete_at']
        elif to_status == 'completed':
            locked.settlement_status = 'credited'
            locked.completed_at = now
            fields += ['settlement_status', 'completed_at']
        elif to_status in ('cancelled', 'rejected'):
            locked.cancel_reason = reason
            locked.cancelled_by = actor_type
            locked.cancelled_at = now
            locked.settlement_status = 'not_applicable'
            fields += [
                'cancel_reason', 'cancelled_by', 'cancelled_at', 'settlement_status',
            ]
            if locked.payment_status == 'paid':
                locked.payment_status = 'refund_pending'
                fields.append('payment_status')

        locked.save(update_fields=fields)
        _write_history(
            locked.id, from_status, to_status,
            actor_type=actor_type, actor_user_id=actor_user_id, reason=reason,
        )

        if to_status in ('cancelled', 'rejected'):
            _return_stock(
                locked, reason=reason or to_status, actor_user_id=actor_user_id
            )
            # PRD 7.5/BR-12: every cancellation or rejection is auditable, with
            # who did it and why (admins must give a reason).
            write_audit(
                actor_user_id if actor_type != 'system' else None,
                'order.rejected' if to_status == 'rejected' else 'order.cancelled',
                target_type='order',
                target_id=locked.id,
                before_state={
                    'order_status': from_status,
                    'payment_status': order.payment_status,
                },
                after_state={
                    'order_status': to_status,
                    'payment_status': locked.payment_status,
                    'settlement_status': locked.settlement_status,
                    'cancelled_by': actor_type,
                },
                reason=reason,
            )
        elif to_status == 'completed':
            post_order_completed(order=locked)
            from catalog.discovery import invalidate_live_feed_cache

            invalidate_live_feed_cache()

        from core.notifications import notify_order

        if to_status == 'accepted':
            notify_order(locked, 'seller_accepted', 'accepted')
        elif to_status == 'ready_for_handover':
            notify_order(locked, 'ready_for_handover', 'ready_for_handover')
        elif to_status == 'completed':
            notify_order(locked, 'order_completed', 'completed')
            notify_order(
                locked, 'seller_order_completed', 'completed', link='/sell/wallet/'
            )
        elif to_status == 'rejected':
            notify_order(locked, 'order_rejected', 'rejected')
        elif to_status == 'cancelled':
            notify_order(locked, 'order_cancelled', 'cancelled')
        if (
            to_status in ('cancelled', 'rejected')
            and locked.payment_status == 'refund_pending'
        ):
            notify_order(locked, 'refund_pending', 'refund_pending')

    return locked


def buyer_can_cancel(order):
    """PRD 7.5: free before payment and in ``awaiting_seller`` (no other stage)."""
    return order.order_status in ('pending_payment', 'awaiting_seller')


def seller_can_cancel(order):
    """PRD 7.5: a seller may cancel only after accepting, with a reason."""
    return order.order_status == 'accepted'


def admin_can_cancel(order):
    """PRD 7.5: admin may cancel any non-terminal order with a reason."""
    return order.order_status not in TERMINAL_STATUSES
