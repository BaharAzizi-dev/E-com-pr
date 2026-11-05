import json
import logging

from django.db import connection
from django.utils import timezone

logger = logging.getLogger(__name__)

_REASON_REQUIRED_KEYWORDS = (
    'payout', 'refund', 'cancel', 'settings', 'admin', 'role_change',
    'seller_approval', 'financial',
)


def _reason_required(action):
    a = (action or '').lower()
    return any(k in a for k in _REASON_REQUIRED_KEYWORDS)


def write_audit(actor_user_id, action, target_type=None, target_id=None, before_state=None, after_state=None, reason=None, ip=None):
    if _reason_required(action) and not reason:
        raise ValueError('reason is required for this action')
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO audit_log (actor_user_id, action, target_type, target_id, before_state, after_state, reason, ip, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',
            [actor_user_id, action, target_type, target_id,
             json.dumps(before_state) if before_state is not None else None,
             json.dumps(after_state) if after_state is not None else None,
             reason, ip, timezone.now()],
        )
