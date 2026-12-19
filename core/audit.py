import json
import logging

from django.db import connection
from django.utils import timezone

logger = logging.getLogger(__name__)


def write_audit(
    actor_user_id,
    action,
    target_type=None,
    target_id=None,
    before_state=None,
    after_state=None,
    reason=None,
    ip=None,
    *,
    requires_reason=False,
):
    """Append one audit row.

    ``requires_reason`` is an explicit contract, not a keyword guess: callers
    performing an admin or financial action must pass ``requires_reason=True``
    and a non-blank ``reason``. This keeps a typo or an unusual action name from
    silently skipping the requirement.
    """
    if requires_reason and not (reason or '').strip():
        raise ValueError('reason is required for this action')
    with connection.cursor() as cur:
        if actor_user_id is not None:
            # A session can outlive a one-click demo reset (or race another
            # admin's reset): the actor row may already be gone. The event must
            # still be recorded, with a NULL actor like reset's own audit row,
            # never a 500 from the FK when a role-mismatch row is written.
            cur.execute('SELECT 1 FROM app_user WHERE id = %s', [actor_user_id])
            if cur.fetchone() is None:
                actor_user_id = None
        cur.execute(
            'INSERT INTO audit_log (actor_user_id, action, target_type, target_id, before_state, after_state, reason, ip, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',
            [actor_user_id, action, target_type, target_id,
             json.dumps(before_state) if before_state is not None else None,
             json.dumps(after_state) if after_state is not None else None,
             reason, ip, timezone.now()],
        )
