from django.conf import settings
from django.contrib.sessions.models import Session
from django.test import Client, TestCase

from core.models import User, UserRole

FAKE_PASSWORD = 'Login-E2E-Fake-2026!'


class LoginEndToEndTests(TestCase):
    def test_full_signup_login_then_logout(self):
        phone = '09123000001'
        client = Client()

        # 1. Sign up with phone + self-created password.
        response = client.post(
            '/accounts/signup/',
            {'phone': phone, 'password': FAKE_PASSWORD, 'password2': FAKE_PASSWORD},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/accounts/login/')

        # 2. Log in through the real login view.
        response = client.post(
            '/accounts/login/', {'phone': phone, 'password': FAKE_PASSWORD}
        )

        # 3. Success is a 302 to "/" and sets a session cookie.
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/')
        self.assertIn(settings.SESSION_COOKIE_NAME, response.cookies)
        session_key = response.cookies[settings.SESSION_COOKIE_NAME].value
        self.assertTrue(session_key)

        # 4. The logged-in session works on a page that requires login.
        user = User.objects.get(phone=phone)
        self.assertTrue(
            UserRole.objects.filter(user_id=user.id, role='buyer', status='active').exists()
        )
        self.assertEqual(str(client.session['_auth_user_id']), str(user.id))
        self.assertEqual(client.get('/sell/status/').status_code, 200)

        # 5. Logout is POST-only; afterwards the same session no longer works.
        response = client.post('/accounts/logout/')
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
        response = client.get('/sell/status/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response['Location'])
