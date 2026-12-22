import re

from django.conf import settings
from django.db import connection
from django.test import Client, TestCase
from django.utils import timezone

from core.models import User

FAKE_PASSWORD = 'Auth-Fake-Pass-2026!'


def make_user(phone, password=FAKE_PASSWORD):
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO app_user(phone,display_name,status,created_at) "
            "VALUES(%s,%s,'active',%s) RETURNING id",
            [phone, phone, now],
        )
        uid = cur.fetchone()[0]
    user = User.objects.get(id=uid)
    user.set_password(password)
    user.save(update_fields=['password'])
    return user


class OTPTests(TestCase):
    def test_iranian_mobile_validation(self):
        from django.core.exceptions import ValidationError

        from accounts.validators import validate_iranian_mobile
        self.assertEqual(validate_iranian_mobile('09123456789'), '09123456789')
        with self.assertRaises(ValidationError):
            validate_iranian_mobile('123456')

    def test_identical_responses_for_registered_and_unregistered(self):
        make_user('09123456789')
        resp1 = self.client.post(
            '/accounts/login/',
            {'phone': '09123456789', 'password': 'Wrong-Fake-Pass-1!'},
        )
        resp2 = self.client.post(
            '/accounts/login/',
            {'phone': '09999999999', 'password': 'Wrong-Fake-Pass-1!'},
        )
        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(resp2.status_code, 200)
        self.assertContains(resp1, 'شماره موبایل یا رمز عبور نادرست است.')
        self.assertContains(resp2, 'شماره موبایل یا رمز عبور نادرست است.')

        def normalise(body):
            return re.sub(rb'value="[^"]+"', b'value="TOKEN"', body)

        self.assertEqual(normalise(resp1.content), normalise(resp2.content))

    def test_otp_rules_wrong_attempts_invalidate(self):
        # Replaced OTP-login lockout with the phone+password lockout equivalent.
        phone = '09111111111'
        make_user(phone)
        client = Client()
        for _ in range(5):
            client.post(
                '/accounts/login/',
                {'phone': phone, 'password': 'Wrong-Fake-Pass-1!'},
            )
        resp = client.post(
            '/accounts/login/', {'phone': phone, 'password': FAKE_PASSWORD}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(client.session.get('_auth_user_id'))
        with connection.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'login_lockout'")
            self.assertGreaterEqual(cur.fetchone()[0], 1)

    def test_dev_inbox_only_in_mock(self):
        resp = self.client.get('/dev/inbox/')
        self.assertEqual(resp.status_code, 200)
        old = settings.PAYMENT_MODE
        try:
            settings.PAYMENT_MODE = 'live'
            resp = self.client.get('/dev/inbox/')
            self.assertEqual(resp.status_code, 404)
        finally:
            settings.PAYMENT_MODE = old
