import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.sessions.models import Session
from django.db import connection
from django.test import Client, TestCase
from django.utils import timezone

from accounts.otp import create_otp
from core.models import OtpChallenge, User, UserRole

FAKE_PASSWORD = 'Fake-Strong-Pass-2026!'
ANOTHER_FAKE_PASSWORD = 'Another-Fake-Pass-2026!'


def make_user(phone, status='active', roles=('buyer',), password=None):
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
    user = User.objects.get(id=uid)
    if password is not None:
        user.set_password(password)
        user.save(update_fields=['password'])
    return user


def signup(client, phone, password=FAKE_PASSWORD, password2=None, ip='127.0.0.1'):
    return client.post(
        '/accounts/signup/',
        {'phone': phone, 'password': password, 'password2': password2 or password},
        REMOTE_ADDR=ip,
    )


def login(client, phone, password=FAKE_PASSWORD, ip='127.0.0.1'):
    return client.post(
        '/accounts/login/',
        {'phone': phone, 'password': password},
        REMOTE_ADDR=ip,
    )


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


class PasswordLoginFlowTests(TestCase):
    def test_end_to_end_signup_then_login_creates_a_buyer(self):
        phone = '09122000001'
        client = Client()
        response = signup(client, phone)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/accounts/login/')
        user = User.objects.get(phone=phone)
        self.assertEqual(user.status, 'active')
        self.assertNotEqual(user.password, FAKE_PASSWORD)
        self.assertTrue(user.password.startswith('pbkdf2_'))
        self.assertTrue(user.check_password(FAKE_PASSWORD))
        self.assertTrue(
            UserRole.objects.filter(user_id=user.id, role='buyer', status='active').exists()
        )
        # Sign-up does not sign the user in; login does.
        self.assertIsNone(client.session.get('_auth_user_id'))
        response = login(client, phone)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/')
        self.assertEqual(str(client.session.get('_auth_user_id')), str(user.id))
        with connection.cursor() as cur:
            cur.execute("SELECT row_to_json(a)::text FROM audit_log a WHERE action = 'account.signup'")
            row_text = cur.fetchone()[0]
        self.assertNotIn(FAKE_PASSWORD, row_text)

    def test_session_expiry_logs_the_user_out(self):
        user = make_user('09122000002')
        client = Client()
        client.force_login(user)
        session = Session.objects.get(session_key=client.session.session_key)
        session.expire_date = timezone.now() - timedelta(seconds=1)
        session.save(update_fields=['expire_date'])

        response = client.get('/sell/status/')

        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response['Location'])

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
        user = make_user(phone, status='blocked', password=FAKE_PASSWORD)
        client = Client()
        response = login(client, phone)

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
    def test_per_ip_limit_blocks_the_31st_login_attempt(self):
        client = Client()
        ip = '203.0.113.9'
        for i in range(30):
            response = login(client, f'0912400{i:04d}', 'Wrong-Pass-1!', ip=ip)
            self.assertEqual(response.status_code, 200)
        make_user('09124009999', password=FAKE_PASSWORD)
        blocked = login(client, '09124009999', FAKE_PASSWORD, ip=ip)
        self.assertEqual(blocked.status_code, 200)
        self.assertIsNone(client.session.get('_auth_user_id'))

    def test_per_phone_signup_limit_blocks_the_sixth_request(self):
        client = Client()
        ip = '203.0.113.10'
        for i in range(5):
            response = signup(client, '09124001000', password=f'Fake-Pass-{i}-2026!', ip=ip)
            self.assertEqual(response.status_code, 302)
        blocked = signup(client, '09124001000', password='Fake-Pass-9-2026!', ip=ip)
        self.assertEqual(blocked.status_code, 429)
        self.assertContains(blocked, 'تعداد تلاش‌ها بیش از حد مجاز است', status_code=429)

    def test_resend_cooldown_is_enforced(self):
        phone = '09124001000'
        create_otp(phone, ip='203.0.113.10')
        with self.assertRaises(ValueError) as caught:
            create_otp(phone, ip='203.0.113.10')
        self.assertEqual(str(caught.exception), 'cooldown')


class PasswordRuleTests(TestCase):
    def test_five_wrong_passwords_lock_the_phone_even_for_the_correct_one(self):
        phone = '09125000002'
        make_user(phone, password=FAKE_PASSWORD)
        client = Client()
        for _ in range(5):
            response = login(client, phone, 'Wrong-Pass-2026!')
            self.assertEqual(response.status_code, 200)
        response = login(client, phone, FAKE_PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(client.session.get('_auth_user_id'))
        with connection.cursor() as cur:
            cur.execute("SELECT reason FROM audit_log WHERE action = 'login_lockout' ORDER BY id DESC LIMIT 1")
            row = cur.fetchone()
        self.assertIsNotNone(row)
        self.assertTrue(row[0])

    def test_four_wrong_passwords_do_not_lock_out_the_correct_one(self):
        phone = '09125000011'
        make_user(phone, password=FAKE_PASSWORD)
        client = Client()
        for _ in range(4):
            login(client, phone, 'Wrong-Pass-2026!')
        response = login(client, phone, FAKE_PASSWORD)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/')

    def test_registered_and_unregistered_numbers_get_the_same_login_response(self):
        make_user('09125000003', password=FAKE_PASSWORD)
        client = Client()
        wrong = login(client, '09125000003', 'Wrong-Pass-2026!')
        unknown = login(client, '09125000004', 'Wrong-Pass-2026!')

        self.assertEqual(wrong.status_code, unknown.status_code)
        self.assertContains(wrong, 'شماره موبایل یا رمز عبور نادرست است.')
        self.assertContains(unknown, 'شماره موبایل یا رمز عبور نادرست است.')

        def normalise(body):
            return re.sub(rb'value="[^"]+"', b'value="TOKEN"', body)

        self.assertEqual(normalise(wrong.content), normalise(unknown.content))

    def test_phone_length_non_iranian_and_empty_show_persian_errors_next_to_field(self):
        client = Client()
        empty = signup(client, '')
        self.assertEqual(empty.status_code, 200)
        self.assertContains(empty, 'شماره موبایل را وارد کنید.')
        short = login(client, '0912345', FAKE_PASSWORD)
        self.assertContains(short, 'شماره موبایل باید ۱۱ رقم باشد')
        foreign = login(client, '12345678901', FAKE_PASSWORD)
        self.assertContains(foreign, 'فقط شماره موبایل ایرانی پذیرفته می‌شود')
        self.assertFalse(User.objects.filter(phone='0912345').exists())

    def test_persian_and_latin_digits_are_both_accepted(self):
        client = Client()
        response = signup(client, '۰۹۱۲۳۴۵۶۷۸۹')
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(phone='09123456789').exists())
        response = login(client, '۰۹۱۲۳۴۵۶۷۸۹')
        self.assertEqual(response.status_code, 302)

    def test_password_validator_errors_are_persian_and_next_to_password_field(self):
        client = Client()
        short = signup(client, '09125000021', password='Ab1!')
        self.assertContains(short, 'رمز عبور باید حداقل ۸ نویسه باشد.')
        common = signup(client, '09125000022', password='password')
        self.assertContains(common, 'این رمز عبور بسیار رایج است')
        numeric = signup(client, '09125000023', password='12345678901')
        self.assertContains(numeric, 'رمز عبور نباید فقط از عدد تشکیل شود.')
        same = signup(client, '09125000024', password='09125000024')
        self.assertContains(same, 'رمز عبور نباید با شماره موبایل یکسان باشد.')
        mismatch = signup(
            client, '09125000025', password=FAKE_PASSWORD,
            password2=ANOTHER_FAKE_PASSWORD,
        )
        self.assertContains(mismatch, 'تکرار رمز عبور با رمز عبور مطابقت ندارد.')
        self.assertEqual(User.objects.filter(phone__startswith='0912500002').count(), 0)

    def test_duplicate_signup_is_least_revealing_and_never_overwrites(self):
        phone = '09125000031'
        first_client = Client()
        first = signup(first_client, phone, password=FAKE_PASSWORD)
        user = User.objects.get(phone=phone)
        original_hash = user.password
        second = signup(Client(), phone, password=ANOTHER_FAKE_PASSWORD)
        self.assertEqual(first.status_code, second.status_code)
        self.assertEqual(first['Location'], second['Location'])
        self.assertEqual(first['Location'], '/accounts/login/')
        user.refresh_from_db()
        self.assertEqual(user.password, original_hash)
        self.assertTrue(user.check_password(FAKE_PASSWORD))
        self.assertFalse(user.check_password(ANOTHER_FAKE_PASSWORD))
        self.assertEqual(User.objects.filter(phone=phone).count(), 1)
        # The generic message on the login page is identical for the first
        # (new) and the repeated (already registered) signup.
        seen_new = Client().post(
            '/accounts/signup/',
            {
                'phone': '09125000032',
                'password': FAKE_PASSWORD,
                'password2': FAKE_PASSWORD,
            },
            REMOTE_ADDR='127.0.0.1',
            follow=True,
        )
        seen_again = Client().post(
            '/accounts/signup/',
            {
                'phone': '09125000032',
                'password': ANOTHER_FAKE_PASSWORD,
                'password2': ANOTHER_FAKE_PASSWORD,
            },
            REMOTE_ADDR='127.0.0.1',
            follow=True,
        )
        self.assertEqual(seen_new.status_code, 200)
        self.assertEqual(seen_again.status_code, 200)
        msg = 'اگر این شماره قبلاً ثبت نشده باشد'
        self.assertContains(seen_new, msg)
        self.assertContains(seen_again, msg)
        self.assertContains(seen_new, 'ورود')


class ChangePasswordTests(TestCase):
    def test_change_password_validates_and_revokes_other_sessions_and_audits(self):
        phone = '09126000010'
        user = make_user(phone, password=FAKE_PASSWORD)
        current = Client()
        current.force_login(user)
        other = Client()
        other.force_login(user)
        self.assertEqual(other.get('/cart/').status_code, 200)

        wrong_current = current.post('/accounts/password/change/', {
            'current_password': 'Wrong-Pass-2026!',
            'new_password': ANOTHER_FAKE_PASSWORD,
            'new_password2': ANOTHER_FAKE_PASSWORD,
        })
        self.assertContains(wrong_current, 'رمز عبور فعلی نادرست است.')

        weak = current.post('/accounts/password/change/', {
            'current_password': FAKE_PASSWORD,
            'new_password': '12345678',
            'new_password2': '12345678',
        })
        self.assertContains(weak, 'رمز عبور نباید فقط از عدد تشکیل شود.')

        mismatch = current.post('/accounts/password/change/', {
            'current_password': FAKE_PASSWORD,
            'new_password': ANOTHER_FAKE_PASSWORD,
            'new_password2': 'Different-Fake-Pass-2026!',
        })
        self.assertContains(mismatch, 'تکرار رمز عبور با رمز عبور مطابقت ندارد.')

        changed = current.post('/accounts/password/change/', {
            'current_password': FAKE_PASSWORD,
            'new_password': ANOTHER_FAKE_PASSWORD,
            'new_password2': ANOTHER_FAKE_PASSWORD,
        })
        self.assertEqual(changed.status_code, 302)
        self.assertEqual(changed['Location'], '/account/')
        # Current session survives; the other session is revoked.
        self.assertEqual(current.get('/account/').status_code, 200)
        self.assertEqual(other.get('/cart/').status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.check_password(ANOTHER_FAKE_PASSWORD))
        self.assertFalse(user.check_password(FAKE_PASSWORD))
        # Old password no longer logs in; new password does.
        fresh = Client()
        self.assertEqual(login(fresh, phone, FAKE_PASSWORD).status_code, 200)
        self.assertIsNone(fresh.session.get('_auth_user_id'))
        self.assertEqual(login(fresh, phone, ANOTHER_FAKE_PASSWORD).status_code, 302)
        with connection.cursor() as cur:
            cur.execute(
                "SELECT row_to_json(a)::text FROM audit_log a "
                "WHERE action = 'password_changed' AND target_id = %s ORDER BY id DESC LIMIT 1",
                [user.id],
            )
            row = cur.fetchone()
        self.assertIsNotNone(row)
        row_text = row[0]
        self.assertNotIn(FAKE_PASSWORD, row_text)
        self.assertNotIn(ANOTHER_FAKE_PASSWORD, row_text)
        self.assertNotIn(user.password, row_text)

    def test_change_password_requires_login(self):
        response = Client().get('/accounts/password/change/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response['Location'])


class OptionalPhoneVerificationTests(TestCase):
    def test_request_form_shows_persian_phone_errors_next_to_the_field(self):
        phone = '09127000010'
        user = make_user(phone, password=FAKE_PASSWORD)
        client = Client()
        client.force_login(user)

        empty = request_otp(client, '')
        self.assertContains(empty, 'شماره موبایل را وارد کنید.')
        self.assertContains(empty, 'id="id_phone"')
        self.assertContains(empty, 'role="alert"')

        short = request_otp(client, '0912345')
        self.assertContains(short, 'شماره موبایل باید ۱۱ رقم باشد')

        foreign = request_otp(client, '12345678901')
        self.assertContains(foreign, 'فقط شماره موبایل ایرانی پذیرفته می‌شود')

        someone_else = request_otp(client, '09127000011')
        self.assertContains(
            someone_else, 'فقط شماره موبایل حساب خودتان را می‌توانید تأیید کنید.'
        )
        self.assertEqual(OtpChallenge.objects.filter(phone='0912345').count(), 0)
        self.assertFalse(OtpChallenge.objects.filter(phone='12345678901').exists())

    def test_request_form_accepts_persian_digits_for_own_phone(self):
        phone = '09127000012'
        user = make_user(phone, password=FAKE_PASSWORD)
        client = Client()
        client.force_login(user)
        persian = '۰۹۱۲۷۰۰۰۰۱۲'
        with patch('accounts.otp.generate_code', return_value='123456'):
            response = request_otp(client, persian)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'کد تأیید برای شمارهٔ شما ساخته شد')
        self.assertEqual(latest_inbox_code(phone), '123456')

    def test_otp_verifies_phone_for_signed_in_user_without_logging_anyone_in(self):
        phone = '09127000001'
        user = make_user(phone, password=FAKE_PASSWORD)
        client = Client()
        client.force_login(user)
        with patch('accounts.otp.generate_code', return_value='123456'):
            response = request_otp(client, phone)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(latest_inbox_code(phone), '123456')
            response = verify_otp(client, phone, '123456')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/account/')
        self.assertEqual(str(client.session.get('_auth_user_id')), str(user.id))
        anonymous = Client()
        with patch('accounts.otp.generate_code', return_value='222222'):
            request_otp(anonymous, '09127000002')
            blocked = verify_otp(anonymous, '09127000002', '222222')
        self.assertEqual(blocked.status_code, 302)
        self.assertIn('/accounts/login/', blocked['Location'])
        self.assertFalse(User.objects.filter(phone='09127000002').exists())

    def test_five_wrong_otp_attempts_invalidate_the_code(self):
        phone = '09127000003'
        user = make_user(phone, password=FAKE_PASSWORD)
        client = Client()
        client.force_login(user)
        with patch('accounts.otp.generate_code', return_value='444444'):
            request_otp(client, phone)
            for _ in range(5):
                verify_otp(client, phone, '000000')
            response = verify_otp(client, phone, '444444')
        self.assertEqual(response.status_code, 200)
        challenge = OtpChallenge.objects.filter(phone=phone).latest('id')
        self.assertIsNotNone(challenge.invalidated_at)
        self.assertEqual(challenge.attempts, 5)

    def test_expired_otp_is_rejected(self):
        phone = '09127000004'
        user = make_user(phone, password=FAKE_PASSWORD)
        client = Client()
        client.force_login(user)
        with patch('accounts.otp.generate_code', return_value='333333'):
            request_otp(client, phone)
            challenge = OtpChallenge.objects.filter(phone=phone).latest('id')
            challenge.expires_at = timezone.now() - timedelta(seconds=1)
            challenge.save(update_fields=['expires_at'])
            response = verify_otp(client, phone, '333333')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('/account/', response.get('Location', ''))

    def test_optional_phone_verification_is_404_outside_mock_mode(self):
        phone = '09127000005'
        user = make_user(phone, password=FAKE_PASSWORD)
        client = Client()
        client.force_login(user)
        with patch('accounts.views._is_mock_mode', return_value=False):
            self.assertEqual(client.get('/accounts/otp/request/').status_code, 404)
            self.assertEqual(client.get('/accounts/otp/verify/').status_code, 404)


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
            self.assertIn('/accounts/login/', response['Location'])
