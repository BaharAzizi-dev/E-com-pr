import hmac
import logging

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone

from accounts.mixins import get_client_ip
from accounts.otp import _check_rate_limit, _rate_key_ip, _rate_key_phone, hash_code
from accounts.validators import validate_iranian_mobile
from core.audit import write_audit

logger = logging.getLogger(__name__)


class PhoneBackend:
    def authenticate(self, request, phone=None, code=None):
        if not phone or not code:
            return None
        try:
            phone = validate_iranian_mobile(phone)
        except Exception:  # noqa: BLE001
            return None
        ip = get_client_ip(request)

        if ip and not _check_rate_limit(_rate_key_ip(ip, 'verify'), max_hits=10, window_minutes=60):
            return None
        if not _check_rate_limit(_rate_key_phone(phone, 'verify'), max_hits=5, window_minutes=60):
            return None

        now = timezone.now()
        with transaction.atomic(), connection.cursor() as cur:
                cur.execute(
                    "SELECT id, code_hash, expires_at, attempts FROM otp_challenge "
                    "WHERE phone = %s AND consumed_at IS NULL AND invalidated_at IS NULL AND expires_at > %s "
                    "ORDER BY id DESC LIMIT 1 FOR UPDATE",
                    [phone, now],
                )
                row = cur.fetchone()
                if not row:
                    return None
                cid, stored_hash, _expires_at, attempts = row
                computed = hash_code(code, phone)
                if not hmac.compare_digest(stored_hash, computed):
                    attempts = attempts + 1
                    if attempts >= 5:
                        cur.execute(
                            'UPDATE otp_challenge SET attempts = %s, invalidated_at = %s WHERE id = %s',
                            [attempts, now, cid],
                        )
                    else:
                        cur.execute(
                            'UPDATE otp_challenge SET attempts = %s WHERE id = %s',
                            [attempts, cid],
                        )
                    if attempts >= 5:
                        try:
                            write_audit(None, 'otp_lockout', target_type='phone', reason='5 wrong OTP attempts', ip=ip, requires_reason=True)
                        except Exception as exc:  # noqa: BLE001
                            logger.error('audit_write_failed action=otp_lockout error=%s', exc)
                    return None
                cur.execute(
                    'UPDATE otp_challenge SET consumed_at = %s WHERE id = %s AND consumed_at IS NULL',
                    [now, cid],
                )
                if cur.rowcount == 0:
                    return None
                cur.execute(
                    "INSERT INTO app_user (phone, display_name, status, created_at, last_login_at) "
                    "VALUES (%s, '', 'active', %s, %s) ON CONFLICT (phone) DO NOTHING RETURNING id",
                    [phone, now, now],
                )
                row = cur.fetchone()
                if row:
                    user_id = row[0]
                    cur.execute(
                        "INSERT INTO user_role (user_id, role, status, created_at) VALUES (%s, 'buyer', 'active', %s) "
                        "ON CONFLICT (user_id, role) DO NOTHING",
                        [user_id, now],
                    )
                else:
                    cur.execute('SELECT id FROM app_user WHERE phone = %s', [phone])
                    user_id = cur.fetchone()[0]
                cur.execute('SELECT status FROM app_user WHERE id = %s', [user_id])
                status = cur.fetchone()[0]

        if status != 'active':
            try:
                write_audit(user_id, 'blocked_user_login_attempt', target_type='user', target_id=user_id, reason='user not active', ip=ip, requires_reason=True)
            except Exception as exc:  # noqa: BLE001
                logger.error('audit_write_failed action=blocked_user_login_attempt error=%s', exc)
            return None

        User = get_user_model()
        try:
            user = User.objects.get(pk=user_id)
        except Exception as exc:  # noqa: BLE001
            logger.error('user_load_failed user_id=%s error=%s', user_id, exc)
            return None
        user.last_login_at = now
        try:
            user.save(update_fields=['last_login_at'])
        except Exception as exc:  # noqa: BLE001
            logger.error('last_login_update_failed user_id=%s error=%s', user_id, exc)
        try:
            write_audit(user_id, 'login_success', target_type='user', target_id=user_id, ip=ip)
        except Exception as exc:  # noqa: BLE001
            logger.error('audit_write_failed action=login_success error=%s', exc)
        return user

    def get_user(self, user_id):
        User = get_user_model()
        try:
            user = User.objects.get(pk=user_id)
        except Exception:  # noqa: BLE001
            return None
        if not user.is_active:
            return None
        return user