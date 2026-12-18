"""Deterministic SEC-11 security alerts (design values, NOT PRD facts).

Thresholds and windows below are project design choices for the smallest
useful alerting feature required by SEC-11. They are deliberately named
constants and documented as design values; the PRD sets no numeric threshold.
Each alert is written once per fixed time window as an ``audit_log`` row with
action ``security.alert.<kind>`` and a small JSON state containing only a
deduplication key and counts (never personal data).
"""
import logging
from datetime import timedelta

from django.db import connection
from django.utils import timezone

from core.audit import write_audit

logger = logging.getLogger(__name__)

# --- Design values (not PRD facts) -------------------------------------------------
PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD = 3  # alert when count > 3 in window, per seller
PAYOUT_DETAILS_CHANGE_WINDOW_HOURS = 24
FAILED_PAYMENT_ALERT_THRESHOLD = 3  # alert when count > 3 in window, per buyer
FAILED_PAYMENT_WINDOW_HOURS = 24
REFUND_ALERT_THRESHOLD = 5  # alert when count > 5 in window, platform-wide
REFUND_WINDOW_HOURS = 24

ACTION_PAYOUT_DETAILS_CHANGES = 'security.alert.payout_details_changes'
ACTION_FAILED_PAYMENTS = 'security.alert.failed_payments'
ACTION_REFUNDS = 'security.alert.refunds'
ALERT_ACTIONS = (
    ACTION_PAYOUT_DETAILS_CHANGES,
    ACTION_FAILED_PAYMENTS,
    ACTION_REFUNDS,
)


def _window_bucket(now, hours):
    """Stable bucket id for the fixed window ending/containing ``now``."""
    seconds = max(int(hours * 3600), 1)
    return int(now.timestamp()) // seconds


def _alert_exists(action, alert_key):
    with connection.cursor() as cur:
        cur.execute(
            'SELECT 1 FROM audit_log WHERE action = %s '
            "AND after_state->>'alert_key' = %s LIMIT 1",
            [action, alert_key],
        )
        return cur.fetchone() is not None


def _raise_alert(action, *, alert_key, target_type, target_id, count, threshold,
                 window_hours, reason):
    if _alert_exists(action, alert_key):
        return None
    write_audit(
        None,
        action,
        target_type=target_type,
        target_id=target_id,
        after_state={
            'alert_key': alert_key,
            'count': int(count),
            'threshold': int(threshold),
            'window_hours': int(window_hours),
        },
        reason=reason,
    )
    return {
        'action': action,
        'alert_key': alert_key,
        'target_type': target_type,
        'target_id': target_id,
        'count': int(count),
        'threshold': int(threshold),
        'window_hours': int(window_hours),
    }


def evaluate_security_alerts(*, now=None):
    """Evaluate the three SEC-11 rules and return alerts written this call."""
    now = now or timezone.now()
    written = []

    # 1. Payout-details changes over threshold in the window, per seller.
    cutoff = now - timedelta(hours=PAYOUT_DETAILS_CHANGE_WINDOW_HOURS)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT actor_user_id, COUNT(*) FROM audit_log "
            "WHERE action = 'payout_details.changed' "
            'AND created_at >= %s AND actor_user_id IS NOT NULL '
            'GROUP BY actor_user_id HAVING COUNT(*) > %s',
            [cutoff, PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD],
        )
        rows = cur.fetchall()
    for seller_id, count in rows:
        bucket = _window_bucket(now, PAYOUT_DETAILS_CHANGE_WINDOW_HOURS)
        alert = _raise_alert(
            ACTION_PAYOUT_DETAILS_CHANGES,
            alert_key=f'payout_details_changes:{seller_id}:{bucket}',
            target_type='seller',
            target_id=seller_id,
            count=count,
            threshold=PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD,
            window_hours=PAYOUT_DETAILS_CHANGE_WINDOW_HOURS,
            reason=(
                'payout details changed more than '
                f'{PAYOUT_DETAILS_CHANGE_ALERT_THRESHOLD} times in '
                f'{PAYOUT_DETAILS_CHANGE_WINDOW_HOURS} hours'
            ),
        )
        if alert:
            written.append(alert)

    # 2. Buyer repeated failed payments over threshold in the window.
    cutoff = now - timedelta(hours=FAILED_PAYMENT_WINDOW_HOURS)
    with connection.cursor() as cur:
        cur.execute(
            'SELECT o.buyer_id, COUNT(*) FROM payment p '
            'JOIN shop_order o ON o.id = p.order_id '
            "WHERE p.status = 'failed' AND p.created_at >= %s "
            'GROUP BY o.buyer_id HAVING COUNT(*) > %s',
            [cutoff, FAILED_PAYMENT_ALERT_THRESHOLD],
        )
        rows = cur.fetchall()
    for buyer_id, count in rows:
        bucket = _window_bucket(now, FAILED_PAYMENT_WINDOW_HOURS)
        alert = _raise_alert(
            ACTION_FAILED_PAYMENTS,
            alert_key=f'failed_payments:{buyer_id}:{bucket}',
            target_type='buyer',
            target_id=buyer_id,
            count=count,
            threshold=FAILED_PAYMENT_ALERT_THRESHOLD,
            window_hours=FAILED_PAYMENT_WINDOW_HOURS,
            reason=(
                'buyer had more than '
                f'{FAILED_PAYMENT_ALERT_THRESHOLD} failed payments in '
                f'{FAILED_PAYMENT_WINDOW_HOURS} hours'
            ),
        )
        if alert:
            written.append(alert)

    # 3. Refunds over threshold in the window, platform-wide.
    cutoff = now - timedelta(hours=REFUND_WINDOW_HOURS)
    with connection.cursor() as cur:
        cur.execute(
            'SELECT COUNT(*) FROM refund WHERE created_at >= %s',
            [cutoff],
        )
        count = cur.fetchone()[0]
    if count > REFUND_ALERT_THRESHOLD:
        bucket = _window_bucket(now, REFUND_WINDOW_HOURS)
        alert = _raise_alert(
            ACTION_REFUNDS,
            alert_key=f'refunds:platform:{bucket}',
            target_type='platform',
            target_id=None,
            count=count,
            threshold=REFUND_ALERT_THRESHOLD,
            window_hours=REFUND_WINDOW_HOURS,
            reason=(
                'more than '
                f'{REFUND_ALERT_THRESHOLD} refunds were requested in '
                f'{REFUND_WINDOW_HOURS} hours'
            ),
        )
        if alert:
            written.append(alert)

    return written


def notify_security_alerts():
    """Best-effort alert evaluation after an alertable event.

    Alerting must never turn a business action into a failure. Failures are
    logged without personal data and swallowed.
    """
    try:
        return evaluate_security_alerts()
    except Exception:
        logger.exception('security alert evaluation failed')
        return []


def list_security_alerts(limit=50):
    """Return recent ``security.alert.*`` Audit Log rows for the admin dashboard."""
    with connection.cursor() as cur:
        cur.execute(
            "SELECT id, action, target_type, target_id, after_state, reason, created_at "
            'FROM audit_log WHERE action LIKE %s ORDER BY created_at DESC, id DESC '
            'LIMIT %s',
            ['security.alert.%', int(limit)],
        )
        return [
            {
                'id': row[0],
                'action': row[1],
                'target_type': row[2],
                'target_id': row[3],
                'after_state': row[4],
                'reason': row[5],
                'created_at': row[6],
            }
            for row in cur.fetchall()
        ]
