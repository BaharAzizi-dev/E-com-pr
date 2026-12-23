"""Fulfilment jobs: seller SLA and auto-complete (F-11, PRD 5.3.4, T-14/T-27).

Both jobs go through :func:`orders.services.transition_order`, so a run that
overlaps another run (or a seller's action) cannot apply the same transition
twice: the order row is locked and the current status is re-checked. A job
returns only the ids it actually changed.
"""
import logging

from django.db import transaction
from django.utils import timezone

from orders.models import Order
from orders.services import OrderTransitionError, transition_order

logger = logging.getLogger(__name__)

DEFAULT_BATCH_LIMIT = 200


def _run_due(queryset, *, to_status, reason, actor_type='system', limit):
    changed = []
    for order_id in list(
        queryset.order_by('id').values_list('id', flat=True)[:limit]
    ):
        with transaction.atomic():
            order = (
                Order.objects.select_for_update(skip_locked=True)
                .filter(pk=order_id)
                .first()
            )
            if order is None:
                continue
            try:
                transition_order(
                    order, to_status,
                    actor_type=actor_type, reason=reason,
                )
            except OrderTransitionError as exc:
                logger.warning(
                    'fulfilment_job_skipped order=%s to=%s reason=%s error=%s',
                    order_id, to_status, reason, exc,
                )
                continue
        changed.append(order_id)
        logger.warning(
            'fulfilment_job_applied order=%s to=%s reason=%s',
            order_id, to_status, reason,
        )
    return changed


def enforce_seller_sla(*, now=None, limit=DEFAULT_BATCH_LIMIT):
    """Cancel overdue ``awaiting_seller`` orders exactly once (T-14).

    A paid order is moved to ``cancelled`` with ``payment_status=refund_pending``
    and its stock returned; the refund money itself is Phase 7 and is not
    faked here.
    """
    now = now or timezone.now()
    from core.notifications import notify_order_reminders

    try:
        notify_order_reminders(now=now)
    except Exception:
        logger.warning('order_reminders_failed', exc_info=True)
    queryset = Order.objects.filter(
        order_status='awaiting_seller', sla_deadline_at__lte=now,
    )
    return _run_due(
        queryset, to_status='cancelled', reason='sla_expired', limit=limit,
    )


def auto_complete_orders(*, now=None, limit=DEFAULT_BATCH_LIMIT):
    """Complete overdue ``ready_for_handover`` orders exactly once (T-27)."""
    now = now or timezone.now()
    queryset = Order.objects.filter(
        order_status='ready_for_handover', auto_complete_at__lte=now,
    )
    return _run_due(
        queryset, to_status='completed', reason='auto_complete', limit=limit,
    )
