"""PaymentEvent rows (PRD 12.7): ``request`` / ``callback`` / ``verify`` / ...

Every payment session, gateway callback and verification attempt appends one
row here so the money trail can be reconstructed without reading logs. The
``summary`` column is jsonb and must never carry card data, PINs or secrets
(BR-23) — only identifiers, statuses and the caller's IP.
"""
import json

from django.db import connection
from django.utils import timezone


def write_payment_event(payment_id, event_type, summary=None):
    """Append one payment event for ``payment_id`` (raw SQL: no model needed)."""
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO payment_event (payment_id, event_type, summary, created_at) '
            'VALUES (%s, %s, %s, %s)',
            [payment_id, event_type, json.dumps(summary or {}), timezone.now()],
        )
