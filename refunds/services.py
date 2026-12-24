"""Full-refund service (F-13, PRD 5.3.5, 5.4, 7.5, BR-37/38/39).

Two rules drive this module:

* **No assumed refunds.** ``refunded`` is written only from a successful
  ``PaymentGateway.refund`` answer or a successful ``inquire_refund`` answer
  (BR-37). A ``pending`` answer leaves the order in ``refund_pending``; a
  ``failed`` answer moves it to ``refund_failed`` for the admin queue (T-16).
* **One row, one posting.** The refund key is ``order:<id>:full`` and the ledger
  transaction key is ``(refund_before_completion, refund, refund.id)``, so a
  duplicate request or a repeated confirmation creates neither a second Refund
  row nor a second ledger set (T-17).

The refund is always for the order's snapshotted ``A`` through the original
paid payment. The gateway fee is not refunded (BR-38) and no commission is
earned (BR-39). All gateway calls go through :mod:`payments.gateway` only.
"""
import logging
import os
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.alerts import notify_security_alerts
from core.audit import write_audit
from core.notifications import notify_admins
from ledger.services import post_refund_before_completion
from orders.models import Order, Payment
from payments.gateway import GatewayError, get_gateway
from refunds.models import STATUS_FAILED, STATUS_PENDING, STATUS_SUCCESS, Refund

logger = logging.getLogger(__name__)

DEFAULT_POLL_THRESHOLD_SECONDS = 60
DEFAULT_BATCH_LIMIT = 200


class RefundError(Exception):
    """A refund request that would break the PRD rules or the ledger."""


def refund_key(order_id):
    """The unique business key for the one full refund of an order (PRD 5.3.5)."""
    return f'order:{int(order_id)}:full'


def _paid_payment(order):
    payment = (
        Payment.objects.filter(order_id=order.id, status='paid')
        .order_by('-id')
        .first()
    )
    if payment is None or not payment.ref_id:
        raise RefundError('سفارش پرداخت تأییدشده با کد پیگیری ندارد.')
    return payment


def _check_refundable(order):
    """Only a cancelled/rejected order before completion may be refunded."""
    if order.order_status not in ('cancelled', 'rejected'):
        raise RefundError('فقط سفارش لغوشده یا ردشده بازپرداخت می‌شود.')
    if order.settlement_status == 'credited':
        raise RefundError('سفارش تسویه‌شده از مسیر بازپرداخت پیش از تحویل خارج است.')
    if order.payment_status not in ('paid', 'refund_pending', 'refunded', 'refund_failed'):
        raise RefundError('وضعیت پرداخت اجازهٔ بازپرداخت نمی‌دهد.')


def _get_or_create_refund(order, payment, *, reason):
    key = refund_key(order.id)
    try:
        with transaction.atomic():
            refund, created = Refund.objects.get_or_create(
                idempotency_key=key,
                defaults={
                    'order_id': order.id,
                    'payment_id': payment.id,
                    'amount': int(order.amount_a),
                    'status': STATUS_PENDING,
                    'reason': reason,
                },
            )
    except IntegrityError:
        # A concurrent request won the UNIQUE race; use its row.
        refund = Refund.objects.get(idempotency_key=key)
        created = False
    return refund, created


def _mark_order_pending(order_id):
    """Move a still-``paid`` order axis to ``refund_pending`` (PRD 5.2)."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.payment_status == 'paid':
            order.payment_status = 'refund_pending'
            order.save(update_fields=['payment_status'])
        return order


def _apply_result(refund_id, result, *, actor_user_id=None):
    """Route one adapter answer to confirmation, failure, or leave pending."""
    if result.status == STATUS_SUCCESS:
        if not result.refund_ref:
            # Never invent a provider reference, and never set `refunded`.
            return fail_refund(
                refund_id, reason='missing_refund_ref', actor_user_id=actor_user_id
            )
        return confirm_refund(
            refund_id, result.refund_ref, actor_user_id=actor_user_id
        )
    if result.status == STATUS_FAILED:
        return fail_refund(
            refund_id, reason='gateway_refund_failed', actor_user_id=actor_user_id
        )
    return Refund.objects.get(pk=refund_id)


def request_refund(order, *, reason, gateway=None, actor_user_id=None):
    """Ask the adapter for the one full refund of ``order``; never assume success.

    A second call for the same order returns the existing row (T-17) and asks
    the gateway again only when that row is still pending — the mock and a real
    adapter both make a repeated refund idempotent, and the inquiry path in
    :func:`poll_refunds` finishes a delayed answer.
    """
    _check_refundable(order)
    payment = _paid_payment(order)
    reason = (reason or '').strip() or 'order_cancelled'

    refund, created = _get_or_create_refund(order, payment, reason=reason)
    if created:
        _mark_order_pending(order.id)
        write_audit(
            actor_user_id,
            'refund.requested',
            target_type='refund',
            target_id=refund.id,
            after_state={
                'order_id': order.id,
                'payment_id': payment.id,
                'amount': int(order.amount_a),
                'reason': reason,
            },
            reason=reason,
        )
        notify_security_alerts()
        from core.notifications import notify_order

        notify_order(
            order, 'refund_pending', 'refund_pending',
            link=f'/orders/{order.id}/',
        )

    if refund.status == STATUS_SUCCESS:
        return refund

    gateway = gateway or get_gateway()
    try:
        result = gateway.refund(
            ref_id=payment.ref_id, amount=int(order.amount_a), reason=reason
        )
    except GatewayError as exc:
        logger.warning(
            'refund_gateway_error order=%s refund=%s error=%s', order.id, refund.id, exc
        )
        return fail_refund(
            refund.id, reason='gateway_error', actor_user_id=actor_user_id
        )
    return _apply_result(refund.id, result, actor_user_id=actor_user_id)


def confirm_refund(refund_id, provider_ref, *, actor_user_id=None):
    """Record a gateway-confirmed refund and its ledger set in one transaction.

    The caller must pass the ``provider_ref`` the gateway returned. A repeated
    confirmation finds the row already ``success`` and changes nothing, so the
    ledger set is written once (BR-37, T-17).
    """
    provider_ref = (provider_ref or '').strip()
    if not provider_ref:
        raise RefundError('تأیید بازپرداخت بدون کد مرجع درگاه ممکن نیست.')

    with transaction.atomic():
        refund = Refund.objects.select_for_update().get(pk=refund_id)
        if refund.status == STATUS_SUCCESS:
            return refund
        order = Order.objects.select_for_update().get(pk=refund.order_id)
        if order.settlement_status == 'credited':
            raise RefundError('سفارش تسویه‌شده از مسیر بازپرداخت پیش از تحویل خارج است.')

        refund.status = STATUS_SUCCESS
        refund.provider_ref = provider_ref
        refund.save(update_fields=['status', 'provider_ref', 'updated_at'])
        order.payment_status = 'refunded'
        order.save(update_fields=['payment_status'])
        post_refund_before_completion(refund=refund, order=order)
        write_audit(
            actor_user_id,
            'refund.confirmed',
            target_type='refund',
            target_id=refund.id,
            after_state={
                'order_id': order.id,
                'amount': int(refund.amount),
                'provider_ref': provider_ref,
            },
            reason=refund.reason,
        )
        from core.notifications import notify_order

        notify_order(
            order, 'refund_completed', f'refund:{refund.id}:completed',
            link=f'/orders/{order.id}/',
        )
    logger.warning(
        'refund_confirmed refund=%s order=%s amount=%s', refund.id, refund.order_id, refund.amount
    )
    return refund


def fail_refund(refund_id, *, reason, actor_user_id=None):
    """Move a pending refund to ``refund_failed`` for the admin queue (T-16).

    A confirmed refund is never downgraded: if the row is already ``success``
    this is a no-op.
    """
    with transaction.atomic():
        refund = Refund.objects.select_for_update().get(pk=refund_id)
        if refund.status == STATUS_SUCCESS:
            return refund
        order = Order.objects.select_for_update().get(pk=refund.order_id)
        refund.status = STATUS_FAILED
        refund.save(update_fields=['status', 'updated_at'])
        order.payment_status = 'refund_failed'
        order.save(update_fields=['payment_status'])
        write_audit(
            actor_user_id,
            'refund.failed',
            target_type='refund',
            target_id=refund.id,
            after_state={
                'order_id': order.id,
                'amount': int(refund.amount),
                'reason': reason,
            },
            reason=reason,
        )
        from core.notifications import notify_order

        notify_order(
            order, 'refund_failed', f'refund:{refund.id}:failed',
            link=f'/orders/{order.id}/',
        )
        notify_admins(
            'admin_refund_failed',
            f'refund:{refund.id}:failed',
            ref_type='refund', ref_id=refund.id,
        )
    logger.warning('refund_failed refund=%s order=%s reason=%s', refund.id, refund.order_id, reason)
    return refund


def process_refund_pending_orders(*, limit=DEFAULT_BATCH_LIMIT):
    """Start a refund for every order stuck at ``refund_pending`` (T-14, step 4).

    Phase 6 leaves a rejected/SLA-cancelled paid order at ``refund_pending``.
    This picks those up through the same service the web views use. Orders that
    already have a Refund row are skipped here; the polling half owns them, so
    no second row and no repeated refund call is made.
    """
    started = []
    order_ids = list(
        Order.objects.filter(payment_status='refund_pending', refunds__isnull=True)
        .order_by('id')
        .values_list('id', flat=True)[:limit]
    )
    for order_id in order_ids:
        order = Order.objects.filter(pk=order_id).first()
        if order is None or order.payment_status != 'refund_pending':
            continue
        try:
            refund = request_refund(
                order, reason=order.cancel_reason or 'order_cancelled'
            )
        except RefundError as exc:
            logger.warning('refund_start_skipped order=%s error=%s', order_id, exc)
            continue
        started.append(refund.id)
    return started


def _poll_one(refund_id, *, gateway):
    """Finish one due pending refund, holding its row so two pollers cannot."""
    with transaction.atomic():
        refund = (
            Refund.objects.select_for_update(skip_locked=True)
            .filter(pk=refund_id)
            .first()
        )
        if refund is None or refund.status != STATUS_PENDING:
            return None
        payment = Payment.objects.get(pk=refund.payment_id)
        result = gateway.inquire_refund(ref_id=payment.ref_id)
        if result.status == 'not_found':
            # The row was created but the gateway never saw the request (for
            # example a crash). Submit once, still through the same service.
            result = gateway.refund(
                ref_id=payment.ref_id, amount=int(refund.amount), reason=refund.reason
            )
        _apply_result(refund.id, result)
        refund.refresh_from_db()
        return refund.id if refund.status != STATUS_PENDING else None


def poll_refunds(*, now=None, threshold_seconds=None, limit=DEFAULT_BATCH_LIMIT):
    """Start missing refunds and finish due pending ones (PRD 5.3.4, T-35).

    Safe to run twice and concurrently: Phase 6 orders are claimed once by the
    Refund UNIQUE key, and each pending refund is row-locked with
    ``skip_locked`` and re-checked under the lock, so only one run confirms it
    and posts the ledger set.
    """
    started = process_refund_pending_orders(limit=limit)

    now = now or timezone.now()
    if threshold_seconds is None:
        try:
            threshold_seconds = int(
                os.getenv('REFUND_POLL_THRESHOLD_SECONDS', DEFAULT_POLL_THRESHOLD_SECONDS)
            )
        except ValueError:
            threshold_seconds = DEFAULT_POLL_THRESHOLD_SECONDS
    cutoff = now - timedelta(seconds=threshold_seconds)

    gateway = get_gateway()
    finished = []
    refund_ids = list(
        Refund.objects.filter(status=STATUS_PENDING, created_at__lte=cutoff)
        .order_by('id')
        .values_list('id', flat=True)[:limit]
    )
    for refund_id in refund_ids:
        try:
            changed = _poll_one(refund_id, gateway=gateway)
        except GatewayError as exc:
            logger.warning('refund_poll_gateway_error refund=%s error=%s', refund_id, exc)
            continue
        if changed:
            finished.append(changed)
    logger.warning(
        'refund_poll_run started=%s finished=%s', len(started), len(finished)
    )
    return {'started': started, 'finished': finished}
