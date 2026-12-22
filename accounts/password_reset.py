"""Admin-issued one-time password reset links (no SMS, works in every mode).

An admin issues a random token from the manage-users page. Only the SHA-256
hash of the token is stored; the raw token is shown once to the admin and is
never written to the Audit Log or application logs. The token expires after
30 minutes and is consumed on first successful password change.
"""
import hashlib
import secrets
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

RESET_TOKEN_TTL_MINUTES = 30


def _hash_token(token):
    return hashlib.sha256(str(token).encode('utf-8')).hexdigest()


def issue_reset_token(user_id, issued_by_id, *, now=None):
    """Create a single-use reset token for ``user_id`` and return the raw token."""
    now = now or timezone.now()
    expires_at = now + timedelta(minutes=RESET_TOKEN_TTL_MINUTES)
    token = secrets.token_urlsafe(32)
    with transaction.atomic(), connection.cursor() as cur:
        # Any older unused token for this user stops working immediately.
        cur.execute(
            'UPDATE password_reset_token SET consumed_at = %s '
            'WHERE user_id = %s AND consumed_at IS NULL',
            [now, user_id],
        )
        cur.execute(
            'INSERT INTO password_reset_token '
            '(user_id, token_hash, created_at, expires_at, issued_by_id) '
            'VALUES (%s, %s, %s, %s, %s)',
            [user_id, _hash_token(token), now, expires_at, issued_by_id],
        )
    return token


def find_valid_reset(token, *, now=None):
    """Return ``(id, user_id)`` for a valid unused, unexpired token, else None."""
    if not token:
        return None
    now = now or timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            'SELECT id, user_id FROM password_reset_token '
            'WHERE token_hash = %s AND consumed_at IS NULL AND expires_at > %s',
            [_hash_token(token), now],
        )
        row = cur.fetchone()
    if row is None:
        return None
    return row[0], row[1]


def consume_reset_token(token_id, user_id, *, now=None):
    """Mark the token and every other unused token for the user as consumed."""
    now = now or timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            'UPDATE password_reset_token SET consumed_at = %s '
            'WHERE user_id = %s AND consumed_at IS NULL',
            [now, user_id],
        )
        return cur.rowcount
