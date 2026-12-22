"""Request rate limiting shared by OTP and the payment callback (SEC-02, SEC-07).

The schema's ``otp_rate_counter`` table is the project's only counter and its
``counter_key`` is free-form text, so any component can key its own bucket
(e.g. ``callback:ip:127.0.0.1``) without a new table or migration. The logic
used to live inside ``accounts.otp``; it moved here unchanged when the payment
callback needed the same windowed counter (Phase 4 step 6).
"""
from datetime import timedelta

from django.db import connection
from django.utils import timezone


def rate_limit_hit(key, max_hits, window_minutes=60):
    """Count one attempt in this window; False once ``max_hits`` is exceeded.

    The window is aligned to ``window_minutes`` on the clock, so every caller
    counts against the same bucket. An empty key (there is no IP to count)
    allows the request rather than collapsing all unknown callers into one
    global bucket.
    """
    if not key:
        return True
    now = timezone.now()
    window_start = now.replace(second=0, microsecond=0) - timedelta(
        minutes=now.minute % window_minutes
    )
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO otp_rate_counter (counter_key, window_start, hits) VALUES (%s, %s, 1) '
            'ON CONFLICT (counter_key, window_start) DO UPDATE SET hits = otp_rate_counter.hits + 1 RETURNING hits',
            [key, window_start],
        )
        hits = cur.fetchone()[0]
    return hits <= max_hits


def rate_limit_count(key, window_minutes=60):
    """Return the number of hits recorded for ``key`` in this window."""
    if not key:
        return 0
    now = timezone.now()
    window_start = now.replace(second=0, microsecond=0) - timedelta(
        minutes=now.minute % window_minutes
    )
    with connection.cursor() as cur:
        cur.execute(
            'SELECT hits FROM otp_rate_counter WHERE counter_key = %s AND window_start = %s',
            [key, window_start],
        )
        row = cur.fetchone()
    return row[0] if row else 0


def rate_limit_peek(key, max_hits, window_minutes=60):
    """Return True while fewer than ``max_hits`` hits are recorded.

    Used for lockout checks that must not consume an attempt on success.
    """
    return rate_limit_count(key, window_minutes) < max_hits
