import hashlib
from datetime import timedelta

from django.contrib.auth import get_user_model, login
from django.contrib.auth.backends import ModelBackend
from django.db import connection, transaction
from django.utils import timezone

from accounts.otp import hash_code


class PhoneBackend(ModelBackend):
    def authenticate(self, request, phone=None, code=None):
        if not phone or not code:
            return None
        phone = str(phone).strip()
        code_h = hash_code(code)
        now = timezone.now()
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute(
                    'SELECT id, attempts, expires_at, consumed_at, invalidated_at FROM otp_challenge WHERE phone = %s AND code_hash = %s ORDER BY id DESC FOR UPDATE',
                    [phone, code_h],
                )
                row = cur.fetchone()
                if not row:
                    return None
                cid, attempts, expires_at, consumed_at, invalidated_at = row
                if consumed_at or invalidated_at:
                    return None
                if expires_at < now:
                    cur.execute('UPDATE otp_challenge SET invalidated_at = %s WHERE id = %s', [now, cid])
                    return None
                if attempts >= 5:
                    cur.execute('UPDATE otp_challenge SET invalidated_at = %s WHERE id = %s', [now, cid])
                    return None
                cur.execute('UPDATE otp_challenge SET attempts = attempts + 1 WHERE id = %s', [cid])
                new_attempts = attempts + 1
                if new_attempts >= 5:
                    cur.execute('UPDATE otp_challenge SET invalidated_at = %s WHERE id = %s', [now, cid])
                    return None
        with connection.cursor() as cur:
            cur.execute(
                'SELECT id, attempts, expires_at, consumed_at, invalidated_at FROM otp_challenge WHERE phone = %s AND code_hash = %s ORDER BY id DESC',
                [phone, code_h],
            )
            row = cur.fetchone()
        if not row:
            return None
        cid, attempts, expires_at, consumed_at, invalidated_at = row
        if consumed_at or invalidated_at or expires_at < now or attempts >= 5:
            return None
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute('UPDATE otp_challenge SET consumed_at = %s WHERE id = %s AND consumed_at IS NULL', [now, cid])
                if cur.rowcount == 0:
                    return None
                cur.execute('SELECT id FROM app_user WHERE phone = %s', [phone])
                urow = cur.fetchone()
                if urow:
                    user_id = urow[0]
                else:
                    cur.execute("INSERT INTO app_user (phone, display_name, status, created_at) VALUES (%s, '', 'active', %s) RETURNING id", [phone, now])
                    user_id = cur.fetchone()[0]
                    cur.execute("INSERT INTO user_role (user_id, role, status, created_at) VALUES (%s, 'buyer', 'active', %s)", [user_id, now])
            User = get_user_model()
            try:
                user = User.objects.get(pk=user_id)
                # Don't save if no changes, just return user
                try:
                    if getattr(user, 'last_login_at') != now:
                        user.last_login_at = now
                        user.save(update_fields=['last_login_at'])
                except Exception:
                    pass
            except Exception:
                user = User(pk=user_id)
                user.save_base(raw=True) if hasattr(user, 'save_base') else None
            return user

    def get_user(self, user_id):
        User = get_user_model()
        try:
            user = User.objects.get(pk=user_id)
            return user
        except Exception:
            return None
