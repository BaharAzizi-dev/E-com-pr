"""One small in-app notification service and safe reminder/SLA jobs.

Event hooks elsewhere call :func:`notify` only; payment, ledger, refund, wallet,
reservation, order-state and authentication behaviour stays unchanged. Every
created row carries a non-null ``event_key`` and PostgreSQL's
``UNIQUE(user_id, event_key)`` plus ``ON CONFLICT DO NOTHING`` makes repeated
callbacks/jobs idempotent. Legacy inserts (wallet payout-details approval) have
a NULL event_key and keep working.
"""
import logging
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from core.notification_messages import DEFAULT_LINKS, message_for

logger = logging.getLogger(__name__)

PAYMENT_REMINDER_WINDOW = timedelta(minutes=10)
DEFAULT_BATCH_LIMIT = 200


def notify(
    user_id,
    notification_type,
    event_key,
    *,
    ref_type=None,
    ref_id=None,
    link='',
):
    """Create one notification once per ``(user_id, event_key)``.

    Never raises into the caller's money/order transaction: a failure is
    isolated in a nested savepoint and logged. Returns True when a row was
    inserted, False when it was a duplicate or could not be written.
    """
    if not user_id or not event_key:
        return False
    message = message_for(notification_type)
    resolved_link = link or DEFAULT_LINKS.get(notification_type, '')
    now = timezone.now()
    try:
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                'INSERT INTO notification '
                '(user_id, type, ref_type, ref_id, is_read, created_at, '
                'event_key, message, link) '
                'VALUES (%s, %s, %s, %s, false, %s, %s, %s, %s) '
                'ON CONFLICT (user_id, event_key) DO NOTHING',
                [
                    int(user_id),
                    notification_type,
                    ref_type,
                    ref_id,
                    now,
                    str(event_key),
                    message,
                    resolved_link,
                ],
            )
            return cur.rowcount == 1
    except Exception:
        logger.warning(
            'notification_insert_failed user=%s type=%s',
            user_id,
            notification_type,
            exc_info=True,
        )
        return False


def active_admin_ids():
    """Active admin user ids (active admin role + active account), oldest first."""
    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT u.id FROM app_user u "
                "JOIN user_role r ON r.user_id = u.id "
                "WHERE r.role = 'admin' AND r.status = 'active' "
                "AND u.status = 'active' ORDER BY u.id"
            )
            return [row[0] for row in cur.fetchall()]
    except Exception:
        logger.warning('active_admin_ids_failed', exc_info=True)
        return []


def notify_admins(
    notification_type,
    event_key,
    *,
    ref_type=None,
    ref_id=None,
    link='',
):
    """Notify every active admin once per event; never raises to callers."""
    sent = 0
    for admin_id in active_admin_ids():
        if notify(
            admin_id,
            notification_type,
            f'admin:{event_key}',
            ref_type=ref_type,
            ref_id=ref_id,
            link=link,
        ):
            sent += 1
    return sent


def notify_order(order, notification_type, event_type, *, link=None):
    """Notify a buyer/seller about an order using a stable idempotency key."""
    user_id = order.buyer_id
    target_link = link or f'/orders/{order.id}/'
    if notification_type in (
        'new_paid_order', 'sla_warning', 'seller_order_completed'
    ):
        user_id = order.seller_id
        if link is None:
            target_link = '/sell/orders/' if notification_type != 'seller_order_completed' else '/sell/wallet/'
    return notify(
        user_id,
        notification_type,
        f'order:{order.id}:{event_type}',
        ref_type='order',
        ref_id=order.id,
        link=target_link,
    )


def notify_order_reminders(*, now=None, limit=DEFAULT_BATCH_LIMIT):
    """Send pending-payment reminders and 75% seller-SLA warnings once.

    Called from the single scheduler's existing seller-SLA job (no second
    scheduler process). Returns ``{'payment_reminders': n, 'sla_warnings': m}``.
    """
    from orders.models import Order

    now = now or timezone.now()
    payment_reminders = 0
    cutoff = now + PAYMENT_REMINDER_WINDOW
    pending_ids = list(
        Order.objects.filter(
            order_status='pending_payment',
            expires_at__gt=now,
            expires_at__lte=cutoff,
        )
        .order_by('id')
        .values_list('id', flat=True)[:limit]
    )
    for order in Order.objects.filter(id__in=pending_ids):
        if notify_order(order, 'payment_reminder', 'payment_reminder'):
            payment_reminders += 1

    sla_warnings = 0
    candidates = (
        Order.objects.filter(
            order_status='awaiting_seller',
            sla_deadline_at__gt=now,
            sla_deadline_at__isnull=False,
        )
        .order_by('id')[:limit]
    )
    for order in candidates:
        start = order.paid_at or order.created_at
        if start is None or order.sla_deadline_at is None:
            continue
        total = (order.sla_deadline_at - start).total_seconds()
        if total <= 0:
            continue
        elapsed = (now - start).total_seconds()
        if elapsed < total * 0.75:
            continue
        if notify_order(order, 'sla_warning', 'sla_warning'):
            sla_warnings += 1
    return {
        'payment_reminders': payment_reminders,
        'sla_warnings': sla_warnings,
    }
