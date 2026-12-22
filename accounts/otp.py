import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from accounts.validators import validate_iranian_mobile
from core.audit import write_audit
from core.ratelimit import rate_limit_hit

logger = logging.getLogger(__name__)


def _mask_phone(phone):
    phone = str(phone)
    if len(phone) <= 4:
        return '***'
    return '***' + phone[-4:]


def hash_code(code, phone=None):
    key = settings.SECRET_KEY
    if phone is not None:
        key = key + str(phone)
    return hmac.new(key.encode('utf-8'), str(code).encode('utf-8'), hashlib.sha256).hexdigest()


def generate_code():
    return f'{secrets.randbelow(1000000):06d}'


def _write_dev_inbox(phone, code, now):
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO demo.dev_inbox (phone, code, created_at) VALUES (%s, %s, %s)',
            [phone, code, now],
        )


def _rate_key_phone(phone, action):
    return f'{action}:phone:{phone}'


def _rate_key_ip(ip, action):
    if not ip:
        return None
    return f'{action}:ip:{ip}'


def _check_rate_limit(key, max_hits, window_minutes=60):
    # The counter itself lives in core.ratelimit so the payment callback
    # (SEC-07) shares one implementation (Phase 4 step 6).
    return rate_limit_hit(key, max_hits, window_minutes)


def create_otp(phone, ip=None):
    phone = validate_iranian_mobile(phone)
    now = timezone.now()

    if not _check_rate_limit(_rate_key_phone(phone, 'req'), max_hits=5, window_minutes=60):
        raise ValueError('rate_limited')
    if ip and not _check_rate_limit(_rate_key_ip(ip, 'req'), max_hits=10, window_minutes=60):
        raise ValueError('rate_limited')

    with connection.cursor() as cur:
        cur.execute(
            'SELECT created_at FROM otp_challenge WHERE phone = %s ORDER BY id DESC LIMIT 1',
            [phone],
        )
        row = cur.fetchone()
    if row and (now - row[0]).total_seconds() < 60:
        raise ValueError('cooldown')

    code = generate_code()
    code_h = hash_code(code, phone)
    expires_at = now + timedelta(minutes=2)

    with transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                'UPDATE otp_challenge SET invalidated_at = %s WHERE phone = %s AND consumed_at IS NULL AND invalidated_at IS NULL',
                [now, phone],
            )
            cur.execute(
                'INSERT INTO otp_challenge (phone, code_hash, created_at, expires_at, attempts, ip) VALUES (%s, %s, %s, %s, 0, %s)',
                [phone, code_h, now, expires_at, ip],
            )

    if getattr(settings, 'PAYMENT_MODE', 'mock') == 'mock':
        try:
            _write_dev_inbox(phone, code, now)
        except Exception as exc:  # noqa: BLE001
            # Never log the raw exception here: a PostgreSQL error can include
            # the failing row (phone + OTP code) in its DETAIL text.
            logger.error(
                'dev_inbox_write_failed phone=%s error_type=%s',
                _mask_phone(phone),
                type(exc).__name__,
            )

    return code


def verify_otp_code(phone, code, ip=None):
    """Consume a valid OTP for ``phone``. Returns True/False.

    This is used only by the optional mock-mode "verify your phone" step for
    an already signed-in account. It never creates a user or logs anyone in.
    """
    from accounts.validators import normalize_phone

    try:
        phone = normalize_phone(phone)
    except Exception:  # noqa: BLE001
        return False
    if not code:
        return False
    if ip and not _check_rate_limit(_rate_key_ip(ip, 'verify'), max_hits=10, window_minutes=60):
        return False
    if not _check_rate_limit(_rate_key_phone(phone, 'verify'), max_hits=5, window_minutes=60):
        return False
    now = timezone.now()
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            'SELECT id, code_hash, attempts FROM otp_challenge '
            'WHERE phone = %s AND consumed_at IS NULL AND invalidated_at IS NULL AND expires_at > %s '
            'ORDER BY id DESC LIMIT 1 FOR UPDATE',
            [phone, now],
        )
        row = cur.fetchone()
        if not row:
            return False
        cid, stored_hash, attempts = row
        computed = hash_code(code, phone)
        if not hmac.compare_digest(stored_hash, computed):
            attempts = attempts + 1
            if attempts >= 5:
                cur.execute(
                    'UPDATE otp_challenge SET attempts = %s, invalidated_at = %s WHERE id = %s',
                    [attempts, now, cid],
                )
                try:
                    write_audit(
                        None,
                        'otp_lockout',
                        target_type='phone',
                        reason='5 wrong OTP attempts',
                        ip=ip,
                        requires_reason=True,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.error('audit_write_failed action=otp_lockout error=%s', exc)
            else:
                cur.execute(
                    'UPDATE otp_challenge SET attempts = %s WHERE id = %s',
                    [attempts, cid],
                )
            return False
        cur.execute(
            'UPDATE otp_challenge SET consumed_at = %s WHERE id = %s AND consumed_at IS NULL',
            [now, cid],
        )
        if cur.rowcount == 0:
            return False
    return True
