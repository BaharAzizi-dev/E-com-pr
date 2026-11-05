import hashlib
import random
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from core.settings_reader import get_system_setting


def hash_code(code):
    return hashlib.sha256(str(code).encode('utf-8')).hexdigest()


def generate_code():
    return f'{random.randint(0, 999999):06d}'


def _rate_key_phone(phone):
    return f'phone:{phone}'


def _rate_key_ip(ip):
    if not ip:
        return None
    return f'ip:{ip}'


def _check_rate_limit(key, max_hits=5, window_minutes=60):
    if not key:
        return True
    now = timezone.now()
    window_start = now.replace(second=0, microsecond=0) - timedelta(minutes=now.minute % window_minutes)
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO otp_rate_counter (counter_key, window_start, hits) VALUES (%s, %s, 1) '
            'ON CONFLICT (counter_key, window_start) DO UPDATE SET hits = otp_rate_counter.hits + 1 RETURNING hits',
            [key, window_start],
        )
        hits = cur.fetchone()[0]
    return hits <= max_hits


def create_otp(phone, ip=None):
    from accounts.validators import validate_iranian_mobile
    phone = validate_iranian_mobile(phone)
    if not _check_rate_limit(_rate_key_phone(phone), max_hits=5, window_minutes=60):
        raise ValueError('rate_limited')
    if ip and not _check_rate_limit(_rate_key_ip(ip), max_hits=10, window_minutes=60):
        raise ValueError('rate_limited')
    code = generate_code()
    code_h = hash_code(code)
    now = timezone.now()
    expires_at = now + timedelta(minutes=2)
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                'INSERT INTO otp_challenge (phone, code_hash, created_at, expires_at, attempts, ip) VALUES (%s, %s, %s, %s, 0, %s)',
                [phone, code_h, now, expires_at, ip],
            )
    # Write to dev inbox in mock mode only
    if getattr(settings, 'PAYMENT_MODE', 'mock') == 'mock':
        try:
            with connection.cursor() as cur:
                cur.execute('INSERT INTO demo.dev_inbox (phone, code, created_at) VALUES (%s, %s, %s)', [phone, code, now])
        except Exception:
            pass
    return code
