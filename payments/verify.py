"""Server-side payment verification (F-09, PRD 5.3.1 steps 5-8, BR-16/19, SEC-07).

The gateway sends the buyer back to ``CALLBACK_PATH`` with ``Authority`` and
``Status`` query parameters. Nothing in that query is trusted: the endpoint
looks the payment up by ``authority`` alone (SEC-07) and then asks the
adapter, server-to-server, whether the money really exists (BR-16). The
received ``Status`` is recorded for forensics and never read for control flow
(PRD 5.3.1 step 5).

Effects of ``paid`` are applied in ONE transaction: the payment row, the
order's three axes, every reservation commit, the double-entry ledger set
(F-14, PRD 5.4) and the Audit Log row (PRD 5.3.1 step 7).

Repeated callbacks are idempotent (BR-19, T-05): an already ``paid``
payment returns the stored result with no side effects and no second verify
call. An unknown or foreign authority is rejected by the caller with a
security event and no state change (PRD 5.3.3).
"""
import logging

from django.db import transaction
from django.utils import timezone

from core.alerts import notify_security_alerts
from core.audit import write_audit
from inventory.models import StockReservation
from inventory.services import commit_reservation
from ledger.services import post_payment_paid
from orders.models import Order, Payment
from orders.services import transition_order
from payments.events import write_payment_event
from payments.gateway import GatewayError, get_gateway

logger = logging.getLogger(__name__)

# SEC-07: the callback endpoint is rate-limited before any lookup — per IP so
# a forged sweep cannot run free, and per authority so one payment cannot be
# replayed into the ground.
CALLBACK_IP_LIMIT = 30
CALLBACK_AUTHORITY_LIMIT = 10
CALLBACK_WINDOW_MINUTES = 60


class UnknownAuthority(Exception):
    """No payment was issued for this authority: reject, log, change nothing."""


def _mirror_axis(order, payment_status):
    """Keep the order's payment axis in step with the payment row (PRD 5.2).

    Only a ``pending_payment`` order may move: the ``axes_consistent`` CHECK
    fixes a cancelled order's axis, and surplus/refund handling for that case
    is P1 (F-24).
    """
    if order.order_status != 'pending_payment':
        return
    if order.payment_status == payment_status:
        return
    order.payment_status = payment_status
    order.save(update_fields=['payment_status'])


def _active_reservation_ids(order):
    item_ids = list(order.items.values_list('id', flat=True))
    return list(
        StockReservation.objects.filter(
            order_item_id__in=item_ids, status='active'
        ).values_list('id', flat=True)
    )


def _commit_paid(payment, result, *, ip):
    """Apply every ``paid`` effect in ONE transaction (PRD 5.3.1 step 7).

    Called with ``payment`` already locked by the caller; the lock order is
    payment -> order -> reservations, the same order every callback follows,
    so two concurrent callbacks cannot deadlock or double-apply.
    """
    order = Order.objects.select_for_update().get(pk=payment.order_id)
    if order.order_status != 'pending_payment':
        # Step 6 requires the order to still be accepting payment. The money
        # is real but the order is gone (cancelled at its TTL): the axes CHECK
        # forbids cancelled+paid and the surplus refund is P1 (F-24), so the
        # payment is flagged ``unknown`` for the admin instead of advancing.
        payment.status = 'unknown'
        payment.failure_reason = 'order_not_accepting'
        payment.save(update_fields=['status', 'failure_reason', 'updated_at'])
        write_payment_event(
            payment.id, 'verify',
            {'status': 'unknown', 'reason': 'order_not_accepting'},
        )
        write_audit(
            None, 'payment.verify_error', target_type='payment',
            target_id=payment.id,
            reason='verified paid but order no longer accepts payment',
            ip=ip,
        )
        logger.warning(
            'verify_paid_order_not_accepting payment=%s order=%s',
            payment.id, order.order_number,
        )
        return payment

    payment.status = 'paid'
    payment.ref_id = result.ref_id
    payment.gateway_fee = result.fee
    payment.paid_at = timezone.now()
    payment.failure_reason = None
    payment.save(
        update_fields=[
            'status', 'ref_id', 'gateway_fee', 'paid_at', 'failure_reason',
            'updated_at',
        ]
    )
    write_payment_event(
        payment.id, 'verify', {'status': result.status, 'ref_id': result.ref_id}
    )
    # One transition moves all three order axes in a single UPDATE (BR-12).
    transition_order(
        order, 'awaiting_seller', actor_type='system', reason='payment_verified'
    )
    # Stock: reserved -> sold exactly once; commit_reservation is a no-op for
    # an already-committed reservation (BR-04, T-05).
    for reservation_id in _active_reservation_ids(order):
        commit_reservation(reservation_id)
    # PRD 5.3.1 step 7: the ledger entries belong to the SAME transaction as
    # the state change. ``G`` is the gateway-reported fee stored above; the
    # service re-checks A = S + C + B and refuses an unbalanced posting.
    post_payment_paid(payment=payment, order=order)
    write_audit(
        None, 'payment.paid', target_type='payment', target_id=payment.id,
        after_state={
            'order_number': order.order_number,
            'ref_id': result.ref_id,
            'amount': payment.amount,
        },
        ip=ip,
    )
    from core.notifications import notify_order

    notify_order(order, 'payment_confirmed', 'payment_confirmed')
    notify_order(order, 'new_paid_order', 'new_paid_order')
    return payment


def _mark_failed(payment, *, ip, reason='not_paid'):
    """PRD 5.3.3: declined / user-cancelled -> ``failed``, retry until TTL.

    The reservation stays active — only the TTL job releases it (Phase 5).
    """
    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        if locked.status == 'paid':
            return locked  # a concurrent callback already won; no side effects
        locked.status = 'failed'
        locked.failure_reason = reason
        locked.save(update_fields=['status', 'failure_reason', 'updated_at'])
        write_payment_event(locked.id, 'verify', {'status': 'not_paid'})
        order = Order.objects.select_for_update().get(pk=locked.order_id)
        _mirror_axis(order, 'failed')
    notify_security_alerts()
    return locked


def _mark_unknown(payment, *, reason, ip, alert):
    """PRD 5.3.3: verify errors/timeouts -> ``unknown``, buyer sees only
    "payment under review" — never a success or a failure the server does
    not know. ``alert`` writes the admin-visible Audit Log row (the adapter
    reports an amount mismatch as a plain ``error``, PRD 12.2 has no finer
    status, so it lands here too).
    """
    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        if locked.status == 'paid':
            return locked
        locked.status = 'unknown'
        locked.failure_reason = reason
        locked.save(update_fields=['status', 'failure_reason', 'updated_at'])
        write_payment_event(
            locked.id, 'verify', {'status': 'unknown', 'reason': reason}
        )
        order = Order.objects.select_for_update().get(pk=locked.order_id)
        _mirror_axis(order, 'unknown')
        if alert:
            write_audit(
                None, 'payment.verify_error', target_type='payment',
                target_id=locked.id, reason=reason, ip=ip,
            )
    logger.warning('payment_verify_unknown payment=%s reason=%s', locked.id, reason)
    return locked


def handle_callback(*, authority, ip=None, status_param=None):
    """Process one gateway callback; return the payment for the result page.

    Raises :class:`UnknownAuthority` when no payment carries this authority —
    the caller writes the security event and changes nothing (PRD 5.3.3
    "Unknown authority ... Reject, security log, no state change").

    ``status_param`` is the raw ``Status`` query value: recorded in the event
    row for forensics, never read to decide anything (SEC-07).
    """
    authority = str(authority or '').strip()
    if not authority:
        raise UnknownAuthority()
    found = Payment.objects.filter(authority=authority).first()
    if found is None:
        raise UnknownAuthority()

    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=found.pk)
        write_payment_event(payment.id, 'callback', {
            'status_param': status_param, 'ip': ip,
        })
        if payment.status == 'paid':
            # BR-19 / T-05: repeated callback -> stored result, no side
            # effects and no second verify call.
            return payment
        payment.status = 'verifying'
        payment.save(update_fields=['status', 'updated_at'])
        order = Order.objects.select_for_update().get(pk=payment.order_id)
        _mirror_axis(order, 'verifying')

    # The verify call is deliberately outside any transaction: a network call
    # cannot be rolled back, and a crash here leaves ``verifying`` for the
    # reconciliation job to repeat safely (PRD 5.3.3, 5.3.1 step 7 note).
    try:
        gateway = get_gateway()
        result = gateway.verify(
            authority=payment.authority, expected_amount=payment.amount
        )
    except GatewayError as exc:
        logger.warning(
            'payment_verify_unreachable payment=%s error=%s', payment.id, exc
        )
        return _mark_unknown(
            payment, reason='gateway_error', ip=ip, alert=False
        )

    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        if locked.status == 'paid':
            return locked  # lost the race to a concurrent callback
        if result.status in ('paid', 'already_verified'):
            return _commit_paid(locked, result, ip=ip)
        if result.status == 'not_paid':
            return _mark_failed(locked, ip=ip)
        return _mark_unknown(locked, reason='verify_error', ip=ip, alert=True)
