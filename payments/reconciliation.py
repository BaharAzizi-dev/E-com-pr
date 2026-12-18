"""Payment reconciliation job (F-10, PRD 5.3.3/5.3.4, T-07/T-32, AC-05).

For payments still ``initiated``, ``verifying`` or ``unknown`` older than X
minutes, ask the gateway with ``inquire`` and apply the same paths a callback
uses:

* ``paid``      -> the full verified-``paid`` transaction (ledger included);
* ``failed``    -> ``failed``, reservation held to TTL, retry possible;
* ``abandoned`` -> ``failed`` (retry until TTL, then the expiry job releases);
* ``pending``   -> nothing changes.

The job is safe to run twice and concurrently: rows are re-locked with
``skip_locked`` and every outcome re-checks the payment status under
``SELECT ... FOR UPDATE`` through the shared verify helpers.
"""
import logging
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from core.audit import write_audit
from core.settings_reader import get_system_setting
from orders.models import Payment
from payments.events import write_payment_event
from payments.gateway import GatewayError, get_gateway
from payments.verify import _commit_paid, _mark_failed

logger = logging.getLogger(__name__)

RECONCILABLE_STATUSES = ('initiated', 'verifying', 'unknown')
# PRD: "older than X minutes"; live default 5, demo override available.
DEFAULT_RECONCILE_AFTER_MINUTES = 5
DEFAULT_UNKNOWN_ALERT_HOURS = 24


def _reconcile_after_minutes():
    return int(get_system_setting(
        'payment_reconcile_after_minutes', DEFAULT_RECONCILE_AFTER_MINUTES
    ))


def _unknown_alert_hours():
    return int(get_system_setting(
        'payment_unknown_alert_hours', DEFAULT_UNKNOWN_ALERT_HOURS
    ))


def _already_alerted(payment_id):
    with connection.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM audit_log WHERE action = 'payment.unknown_alert' "
            'AND target_id = %s LIMIT 1',
            [payment_id],
        )
        return cur.fetchone() is not None


def _alert_unknown(payment, *, now):
    """Write one admin-visible alert once a payment has stayed unknown too long."""
    if payment.status != 'unknown':
        return False
    hours = _unknown_alert_hours()
    if payment.created_at > now - timedelta(hours=hours):
        return False
    if _already_alerted(payment.id):
        return False
    write_audit(
        None,
        'payment.unknown_alert',
        target_type='payment',
        target_id=payment.id,
        reason=f'payment has remained unknown for more than {hours} hours',
    )
    return True


def _apply_inquiry(payment_id, result, *, now):
    """Apply one inquiry result in a locked transaction; return the payment."""
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment_id)
        if payment.status == 'paid':
            return payment
        payment.last_inquired_at = now
        payment.last_inquiry_result = result.status
        payment.save(update_fields=['last_inquired_at', 'last_inquiry_result', 'updated_at'])
        write_payment_event(
            payment.id, 'inquiry', {'status': result.status, 'ref_id': result.ref_id}
        )
        if result.status == 'paid':
            return _commit_paid(payment, result, ip=None)
        if result.status in ('failed', 'abandoned'):
            return _mark_failed(payment, ip=None, reason=result.status)
        return payment


def reconcile_payment(payment_id, *, now=None, actor_user_id=None, ip=None):
    """Re-check one selected payment with the gateway (US-A03 admin retry).

    This never sets a status from the admin's request. It asks the real
    adapter with ``inquire`` and applies the gateway's answer through the same
    locked helpers as the reconciliation job. The before/after statuses are
    recorded in the Audit Log. A payment that is not reconcilable (for example
    already ``paid``) is returned unchanged with no gateway call.
    """
    now = now or timezone.now()
    payment = Payment.objects.filter(pk=payment_id).first()
    if payment is None:
        return None
    if payment.status not in RECONCILABLE_STATUSES:
        return payment
    with transaction.atomic():
        locked = (
            Payment.objects.select_for_update()
            .filter(pk=payment_id, status__in=RECONCILABLE_STATUSES)
            .first()
        )
        if locked is None:
            return Payment.objects.get(pk=payment_id)
        authority = locked.authority
        before_status = locked.status

    try:
        result = get_gateway().inquire(authority=authority)
    except GatewayError as exc:
        logger.warning(
            'payment_reconcile_unreachable payment=%s error=%s', payment_id, exc
        )
        with transaction.atomic():
            locked = Payment.objects.select_for_update().get(pk=payment_id)
            after_status = locked.status
            if after_status in RECONCILABLE_STATUSES:
                locked.last_inquired_at = now
                locked.last_inquiry_result = 'error'
                locked.save(update_fields=[
                    'last_inquired_at', 'last_inquiry_result', 'updated_at'
                ])
                write_payment_event(
                    payment_id, 'inquiry', {'status': 'error'}
                )
        write_audit(
            actor_user_id,
            'payment.reconciled',
            target_type='payment',
            target_id=payment_id,
            before_state={'status': before_status},
            after_state={'status': after_status, 'result': 'error'},
            reason='admin requested payment reconciliation; gateway unreachable',
            ip=ip,
        )
        return Payment.objects.get(pk=payment_id)

    after = _apply_inquiry(payment_id, result, now=now)
    write_audit(
        actor_user_id,
        'payment.reconciled',
        target_type='payment',
        target_id=payment_id,
        before_state={'status': before_status},
        after_state={
            'status': after.status,
            'result': result.status,
            'ref_id': result.ref_id,
        },
        reason='admin requested payment reconciliation',
        ip=ip,
    )
    return after


def reconcile_payments(*, now=None, older_than_minutes=None, limit=200):
    """Run one reconciliation pass; return the ids whose state changed.

    ``older_than_minutes`` and the limit exist for tests and operators; the
    scheduled job calls this with the live/demo defaults.
    """
    now = now or timezone.now()
    if older_than_minutes is None:
        older_than_minutes = _reconcile_after_minutes()
    cutoff = now - timedelta(minutes=older_than_minutes)

    candidate_ids = list(
        Payment.objects.filter(
            status__in=RECONCILABLE_STATUSES,
            created_at__lte=cutoff,
        )
        .order_by('created_at', 'id')
        .values_list('id', flat=True)[:limit]
    )
    if not candidate_ids:
        return []

    gateway = get_gateway()
    changed = []
    for payment_id in candidate_ids:
        # Claim the row briefly so two scheduler processes do not pick the same
        # payment; the gateway call itself stays outside any transaction.
        with transaction.atomic():
            payment = (
                Payment.objects.select_for_update(skip_locked=True)
                .filter(pk=payment_id, status__in=RECONCILABLE_STATUSES)
                .first()
            )
            if payment is None:
                continue
            authority = payment.authority
            before_status = payment.status

        try:
            result = gateway.inquire(authority=authority)
        except GatewayError as exc:
            logger.warning(
                'payment_reconcile_unreachable payment=%s error=%s', payment_id, exc
            )
            with transaction.atomic():
                payment = Payment.objects.select_for_update().get(pk=payment_id)
                if payment.status == 'paid':
                    continue
                payment.last_inquired_at = now
                payment.last_inquiry_result = 'error'
                payment.save(update_fields=[
                    'last_inquired_at', 'last_inquiry_result', 'updated_at'
                ])
                write_payment_event(
                    payment.id, 'inquiry', {'status': 'error'}
                )
            continue

        after = _apply_inquiry(payment_id, result, now=now)
        if after.status != before_status or result.status in ('paid', 'failed', 'abandoned'):
            changed.append(payment_id)
        if _alert_unknown(after, now=now):
            logger.warning('payment_unknown_alert payment=%s', payment_id)
    return changed
