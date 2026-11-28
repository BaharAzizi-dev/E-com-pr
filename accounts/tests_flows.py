import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.db import connection
from django.test import Client, TestCase
from django.utils import timezone

from accounts.otp import create_otp
from core.models import OtpChallenge, User, UserRole


def make_user(phone, status='active', roles=('buyer',)):
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO app_user(phone,display_name,status,created_at) "
            "VALUES(%s,%s,%s,%s) RETURNING id",
            [phone, phone, status, now],
        )
        uid = cur.fetchone()[0]
        for role in roles:
            cur.execute(
                "INSERT INTO user_role(user_id,role,status,created_at) "
                "VALUES(%s,%s,'active',%s) ON CONFLICT DO NOTHING",
                [uid, role, now],
            )
    return User.objects.get(id=uid)


def latest_inbox_code(phone):
    with connection.cursor() as cur:
        cur.execute(
            'SELECT code FROM demo.dev_inbox WHERE phone = %s ORDER BY id DESC LIMIT 1',
            [phone],
        )
        row = cur.fetchone()
    return row[0] if row else None


def request_otp(client, phone, ip='127.0.0.1'):
    return client.post('/accounts/otp/request/', {'phone': phone}, REMOTE_ADDR=ip)


def verify_otp(client, phone, code, ip='127.0.0.1'):
    return client.post('/accounts/otp/verify/', {'phone': phone, 'code': code}, REMOTE_ADDR=ip)


class OtpLoginFlowTests(TestCase):
    def test_end_to_end_otp_login_creates_a_buyer(self):
        phone = '09122000001'
        client = Client()
        with patch('accounts.otp.generate_code', return_value='123456'):
            response = request_otp(client, phone)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(latest_inbox_code(phone), '123456')
            response = verify_otp(client, phone, '123456')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/')
        user = User.objects.get(phone=phone)
        self.assertEqual(user.status, 'active')
        self.assertTrue(
            UserRole.objects.filter(user_id=user.id, role='buyer', status='active').exists()
        )
        self.assertEqual(str(client.session.get('_auth_user_id')), str(user.id))

    def test_session_expiry_logs_the_user_out(self):
        user = make_user('09122000002')
        client = Client()
        client.force_login(user)
        session = Session.objects.get(session_key=client.session.session_key)
        session.expire_date = timezone.now() - timedelta(seconds=1)
        session.save(update_fields=['expire_date'])

        response = client.get('/sell/status/')

        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/otp/request/', response['Location'])

    def test_logout_invalidates_the_server_session(self):
        user = make_user('09122000003')
        client = Client()
        client.force_login(user)
        session_key = client.session.session_key

        response = client.post('/accounts/logout/')

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
        self.assertEqual(client.get('/sell/status/').status_code, 302)
        with connection.cursor() as cur:
            cur.execute(
                "SELECT reason FROM audit_log WHERE action = 'logout' AND target_id = %s",
                [user.id],
            )
            self.assertIsNone(cur.fetchone()[0])

    def test_blocked_user_cannot_log_in_and_is_audited(self):
        phone = '09122000004'
        user = make_user(phone, status='blocked')
        client = Client()
        with patch('accounts.otp.generate_code', return_value='222222'):
            request_otp(client, phone)
            response = verify_otp(client, phone, '222222')

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(client.session.get('_auth_user_id'))
        with connection.cursor() as cur:
            cur.execute(
                "SELECT reason FROM audit_log WHERE action = 'blocked_user_login_attempt' AND target_id = %s",
                [user.id],
            )
            row = cur.fetchone()
        self.assertIsNotNone(row)
        self.assertTrue(row[0])


class RateLimitTests(TestCase):
    def test_per_ip_limit_blocks_the_eleventh_request(self):
        client = Client()
        ip = '203.0.113.9'
        phones = [f'0912400{i:04d}' for i in range(11)]
        for phone in phones[:10]:
            self.assertEqual(request_otp(client, phone, ip=ip).status_code, 200)

        request_otp(client, phones[10], ip=ip)

        self.assertFalse(OtpChallenge.objects.filter(phone=phones[10]).exists())
        self.assertEqual(OtpChallenge.objects.filter(phone__in=phones[:10]).count(), 10)

    def test_resend_cooldown_is_enforced(self):
        phone = '09124001000'
        create_otp(phone, ip='203.0.113.10')
        with self.assertRaises(ValueError) as caught:
            create_otp(phone, ip='203.0.113.10')
        self.assertEqual(str(caught.exception), 'cooldown')


class OtpRuleTests(TestCase):
    def test_expired_otp_is_rejected(self):
        phone = '09125000001'
        client = Client()
        with patch('accounts.otp.generate_code', return_value='333333'):
            request_otp(client, phone)
            challenge = OtpChallenge.objects.filter(phone=phone).latest('id')
            challenge.expires_at = timezone.now() - timedelta(seconds=1)
            challenge.save(update_fields=['expires_at'])
            response = verify_otp(client, phone, '333333')

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(client.session.get('_auth_user_id'))

    def test_five_wrong_attempts_invalidate_the_code(self):
        phone = '09125000002'
        client = Client()
        with patch('accounts.otp.generate_code', return_value='444444'):
            request_otp(client, phone)
            for _ in range(5):
                verify_otp(client, phone, '000000')
            response = verify_otp(client, phone, '444444')

        self.assertEqual(response.status_code, 200)
        challenge = OtpChallenge.objects.filter(phone=phone).latest('id')
        self.assertIsNotNone(challenge.invalidated_at)
        self.assertEqual(challenge.attempts, 5)

    def test_registered_and_unregistered_numbers_get_the_same_response(self):
        make_user('09125000003')
        client = Client()
        known = request_otp(client, '09125000003')
        unknown = request_otp(client, '09125000004')

        self.assertEqual(known.status_code, unknown.status_code)
        # The CSRF token is per-response; everything a user can read is identical.
        def normalise(body):
            return re.sub(rb'value="[^"]+"', b'value="TOKEN"', body)

        self.assertEqual(normalise(known.content), normalise(unknown.content))


class RoleMatrixTests(TestCase):
    def setUp(self):
        self.buyer = make_user('09126000001', roles=('buyer',))
        self.seller = make_user('09126000002', roles=('buyer', 'seller'))
        self.admin = make_user('09126000003', roles=('buyer', 'admin'))

    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def test_buyer_is_404_on_seller_and_admin_pages(self):
        client = self.client_for(self.buyer)
        self.assertEqual(client.get('/sell/products/').status_code, 404)
        self.assertEqual(client.get('/manage/seller-applications/').status_code, 404)
        self.assertEqual(client.get('/manage/users/').status_code, 404)

    def test_seller_is_404_on_admin_pages(self):
        client = self.client_for(self.seller)
        self.assertEqual(client.get('/manage/seller-applications/').status_code, 404)
        self.assertEqual(client.get('/manage/categories/').status_code, 404)

    def test_admin_is_404_on_seller_pages(self):
        client = self.client_for(self.admin)
        self.assertEqual(client.get('/sell/products/').status_code, 404)
        self.assertEqual(client.get('/sell/store/').status_code, 404)

    def test_admin_can_reach_admin_pages(self):
        client = self.client_for(self.admin)
        self.assertEqual(client.get('/manage/seller-applications/').status_code, 200)
        self.assertEqual(client.get('/manage/categories/').status_code, 200)
        self.assertEqual(client.get('/manage/users/').status_code, 200)

    def test_anonymous_is_redirected_to_login(self):
        for url in ('/sell/products/', '/manage/seller-applications/', '/manage/users/'):
            response = Client().get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn('/accounts/otp/request/', response['Location'])
