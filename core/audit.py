from django.db import connection
from django.utils import timezone


def write_audit(actor_user_id, action, target_type=None, target_id=None, before_state=None, after_state=None, reason=None, ip=None):
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO audit_log (actor_user_id, action, target_type, target_id, before_state, after_state, reason, ip, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',
            [actor_user_id, action, target_type, target_id, 
             __import__('json').dumps(before_state) if before_state is not None else None,
             __import__('json').dumps(after_state) if after_state is not None else None,
             reason, ip, timezone.now()]
        )
