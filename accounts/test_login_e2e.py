import re

from django.conf import settings
from django.contrib.sessions.models import Session
from django.test import Client, TestCase

from core.models import User, UserRole


class LoginEndToEndTests(TestCase):
    def test_full_login_via_dev_inbox_then_logout(self):
        phone = '09123000001'
        client = Client()

        # 1. Request an OTP for a valid Iranian mobile number.
        response = client.post('/accounts/otp/request/', {'phone': phone})
        self.assertEqual(response.status_code, 200)

        # 2. Read the code from the Dev Inbox view, as a person would.
        response = client.get('/dev/inbox/')
        self.assertEqual(response.status_code, 200)
        match = re.search(
            rf'<td>{re.escape(phone)}</td><td>(\d{{6}})</td>',
            response.content.decode(),
        )
        self.assertIsNotNone(match, 'OTP row was not shown in the Dev Inbox')
        code = match.group(1)
        self.assertRegex(code, r'^\d{6}$')

        # 3. Verify the code through the real verify view.
        response = client.post('/accounts/otp/verify/', {'phone': phone, 'code': code})

        # 4. Success is a 302 to "/" and sets a session cookie.
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/')
        self.assertIn(settings.SESSION_COOKIE_NAME, response.cookies)
        session_key = response.cookies[settings.SESSION_COOKIE_NAME].value
        self.assertTrue(session_key)

        # 5. The logged-in session works on a page that requires login.
        user = User.objects.get(phone=phone)
        self.assertTrue(
            UserRole.objects.filter(user_id=user.id, role='buyer', status='active').exists()
        )
        self.assertEqual(str(client.session['_auth_user_id']), str(user.id))
        self.assertEqual(client.get('/sell/status/').status_code, 200)

        # 6. Logout is POST-only; afterwards the same session no longer works.
        response = client.post('/accounts/logout/')
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
        response = client.get('/sell/status/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/otp/request/', response['Location'])
