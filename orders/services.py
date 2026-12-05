"""Order status transitions owned by Phase 4 (PRD 5.2, BR-12).

Only two transitions exist in this phase:

* ``pending_payment -> awaiting_seller``: the payment was verified ``paid``
  (system actor only). Effect on stock/ledger is applied by the caller in the
  same database transaction.
* ``pending_payment -> cancelled``: gateway unavailable at checkout, the buyer
  gave up before paying, or the TTL job (Phase 5) expires the order.

Everything else (fulfilment, rejection, dispute, terminal immutability) is
Phase 6 and deliberately raises ``OrderTransitionError``. Every accepted
transition writes one ``order_status_history`` row with actor, time and reason
(BR-12); financial/security audit rows are written by the calling service.
"""
import os
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from core.settings_reader import get_system_setting
from orders.models import Order


class OrderTransitionError(Exception):
    """A transition this phase does not allow."""


ALLOWED_TRANSITIONS = frozenset({
    ('pending_payment', 'awaiting_seller'),
    ('pending_payment', 'cancelled'),
})

# The three status axes must stay consistent (PRD 5.2); a cancelled order may
# only carry these payment statuses.
CANCELABLE_PAYMENT_STATUSES = frozenset({'none', 'failed'})


def _seller_sla_deadline(now):
    """Deadline for the seller to accept, honouring the demo override.

    ``settings_reader`` documents ``DEMO_SELLER_SLA_MIN`` as *minutes* and the
    stored ``seller_sla_hours`` as *hours*; this helper keeps that distinction.
    """
    env_minutes = os.getenv('DEMO_SELLER_SLA_MIN')
    if env_minutes:
        try:
            return now + timedelta(minutes=int(env_minutes))
        except ValueError:
            pass
    hours = get_system_setting('seller_sla_hours', 12)
    return now + timedelta(hours=int(hours))


def _write_history(order_id, from_status, to_status, *, actor_type, actor_user_id, reason):
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO order_status_history '
            '(order_id, from_status, to_status, actor_type, actor_user_id, reason, created_at) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s)',
            [order_id, from_status, to_status, actor_type, actor_user_id, reason, timezone.now()],
        )


def transition_order(order, to_status, *, actor_type, actor_user_id=None, reason=None):
    """Move ``order`` to ``to_status`` if Phase 4 allows it.

    The row is locked with ``SELECT ... FOR UPDATE`` so two concurrent callers
    cannot both apply the transition. Returns the updated order. Raises
    ``OrderTransitionError`` when the transition is outside the Phase 4
    allowlist, the row changed underneath the caller, or a cancellation is
    missing its reason or has a payment in flight.
    """
    from_status = order.order_status
    if (from_status, to_status) not in ALLOWED_TRANSITIONS:
        raise OrderTransitionError(f'انتقال {from_status} به {to_status} مجاز نیست.')

    now = timezone.now()
    if to_status == 'cancelled':
        if not (reason or '').strip():
            raise OrderTransitionError('لغو سفارش دلیل می‌خواهد.')
        if order.payment_status not in CANCELABLE_PAYMENT_STATUSES:
            raise OrderTransitionError('سفارش با پرداخت در جریان قابل لغو نیست.')
    if to_status == 'awaiting_seller' and order.payment_status not in (
        'initiated', 'verifying', 'paid'
    ):
        raise OrderTransitionError('پرداخت هنوز تایید نشده است.')

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.order_status != from_status:
            raise OrderTransitionError('وضعیت سفارش همزمان تغییر کرده است.')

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
        elif to_status == 'cancelled':
            locked.cancel_reason = reason
            locked.cancelled_by = actor_type
            locked.cancelled_at = now
            fields += ['cancel_reason', 'cancelled_by', 'cancelled_at']
        locked.save(update_fields=fields)
        _write_history(
            locked.id, from_status, to_status,
            actor_type=actor_type, actor_user_id=actor_user_id, reason=reason,
        )
    return locked
