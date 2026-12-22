"""Phone + password authentication backend (OD-01 reversal, 2026-12-22).

Passwords are stored only as salted hashes produced by Django's password
hashers (``set_password``/``check_password``).  No password value is ever
logged, written to the Audit Log or returned in an error message.
"""
import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.db import connection
from django.utils import timezone

from accounts.mixins import get_client_ip
from accounts.otp import _rate_key_ip, _rate_key_phone
from accounts.validators import validate_iranian_mobile
from core.audit import write_audit
from core.ratelimit import rate_limit_count, rate_limit_hit, rate_limit_peek

logger = logging.getLogger(__name__)

# One-time dummy hash so an unknown phone still costs a hash comparison.
_DUMMY_HASH = make_password('dummy-password-not-used-anywhere')

# Failure lockout: 5 wrong passwords per phone in a 15 minute window.
LOCKOUT_MAX_HITS = 5
LOCKOUT_WINDOW_MINUTES = 15
# Per-phone and per-IP attempt caps reuse the shared windowed counter.
PHONE_ATTEMPT_MAX_HITS = 10
PHONE_ATTEMPT_WINDOW_MINUTES = 15
IP_ATTEMPT_MAX_HITS = 30
IP_ATTEMPT_WINDOW_MINUTES = 60


def _fail_key(phone):
    return f'loginfail:phone:{phone}'


class PhoneBackend:
    """Authenticate a phone number against the stored password hash."""

    def authenticate(self, request, phone=None, password=None, **kwargs):
        if not phone or not password:
            return None
        try:
            phone = validate_iranian_mobile(phone)
        except Exception:  # noqa: BLE001
            return None
        ip = get_client_ip(request)

        if ip and not rate_limit_hit(
            _rate_key_ip(ip, 'login'),
            max_hits=IP_ATTEMPT_MAX_HITS,
            window_minutes=IP_ATTEMPT_WINDOW_MINUTES,
        ):
            return None
        if not rate_limit_hit(
            _rate_key_phone(phone, 'login'),
            max_hits=PHONE_ATTEMPT_MAX_HITS,
            window_minutes=PHONE_ATTEMPT_WINDOW_MINUTES,
        ):
            return None
        if not rate_limit_peek(
            _fail_key(phone), LOCKOUT_MAX_HITS, LOCKOUT_WINDOW_MINUTES
        ):
            return None

        stored_hash = None
        user_id = None
        status = None
        with connection.cursor() as cur:
            cur.execute(
                'SELECT id, password, status FROM app_user WHERE phone = %s',
                [phone],
            )
            row = cur.fetchone()
        if row is not None:
            user_id, stored_hash, status = row

        password_ok = False
        if stored_hash:
            try:
                password_ok = check_password(password, stored_hash)
            except Exception:  # noqa: BLE001
                password_ok = False
        else:
            # Burn a comparable amount of work for unknown phones / no password
            # so response timing does not reveal whether the phone exists.
            check_password(password, _DUMMY_HASH)

        if user_id is None or not password_ok:
            rate_limit_hit(
                _fail_key(phone), LOCKOUT_MAX_HITS, LOCKOUT_WINDOW_MINUTES
            )
            locked_hits = rate_limit_count(_fail_key(phone), LOCKOUT_WINDOW_MINUTES)
            if locked_hits == LOCKOUT_MAX_HITS:
                try:
                    write_audit(
                        None,
                        'login_lockout',
                        target_type='phone',
                        reason=f'{LOCKOUT_MAX_HITS} wrong password attempts',
                        ip=ip,
                        requires_reason=True,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.error('audit_write_failed action=login_lockout error=%s', exc)
            return None

        if status != 'active':
            try:
                write_audit(
                    user_id,
                    'blocked_user_login_attempt',
                    target_type='user',
                    target_id=user_id,
                    reason='user not active',
                    ip=ip,
                    requires_reason=True,
                )
            except Exception as exc:  # noqa: BLE001
                logger.error('audit_write_failed action=blocked_user_login_attempt error=%s', exc)
            return None

        User = get_user_model()
        try:
            user = User.objects.get(pk=user_id)
        except Exception as exc:  # noqa: BLE001
            logger.error('user_load_failed user_id=%s error=%s', user_id, exc)
            return None
        now = timezone.now()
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
