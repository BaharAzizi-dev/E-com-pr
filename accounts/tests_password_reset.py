"""Forgot-password flow: admin-issued one-time reset link (no SMS)."""
import hashlib
import re

from django.db import connection
from django.test import Client, override_settings
from django.utils import timezone

from accounts.password_reset import RESET_TOKEN_TTL_MINUTES
from accounts.tests_flows import (
    ANOTHER_FAKE_PASSWORD,
    FAKE_PASSWORD,
    login,
    make_user,
)
from core.models import AuditLog
from wallet.support import WalletTestCaseBase


@override_settings(PAYMENT_MODE='mock')
class AdminIssuedPasswordResetTests(WalletTestCaseBase):
    def _extract_reset_path(self, response):
        match = re.search(r'id="password-reset-link" href="([^"]+)"', response.content.decode())
        self.assertIsNotNone(match, 'reset link not rendered')
        base = 'http://testserver'
        url = match.group(1)
        self.assertTrue(url.startswith(base), url)
        return url[len(base):]

    def _issue(self, admin_client, user, reason='fake reset reason'):
        return admin_client.post(
            f'/manage/users/{user.id}/password-reset/', {'reason': reason}
        )

    def test_admin_issues_one_time_hashed_link_and_audit_has_no_token(self):
        admin = Client()
        admin.force_login(self.admin)
        response = self._issue(admin, self.buyer)
        self.assertEqual(response.status_code, 200)
        path = self._extract_reset_path(response)
        self.assertTrue(path.startswith('/accounts/password/reset/'))
        token = path.rstrip('/').rsplit('/', 1)[-1]
        self.assertGreaterEqual(len(token), 20)

        with connection.cursor() as cur:
            cur.execute('SELECT token_hash, consumed_at, expires_at FROM password_reset_token')
            rows = cur.fetchall()
        self.assertEqual(len(rows), 1)
        token_hash, consumed_at, expires_at = rows[0]
        self.assertIsNone(consumed_at)
        self.assertEqual(token_hash, hashlib.sha256(token.encode()).hexdigest())
        self.assertNotEqual(token_hash, token)
        self.assertGreater(expires_at, timezone.now())

        audit = AuditLog.objects.get(action='password_reset.issued')
        self.assertEqual(audit.actor_user_id, self.admin.id)
        self.assertEqual(audit.target_id, self.buyer.id)
        self.assertEqual(audit.reason, 'fake reset reason')
        with connection.cursor() as cur:
            cur.execute(
                'SELECT row_to_json(a)::text FROM audit_log a WHERE a.id = %s',
                [audit.id],
            )
            row_text = cur.fetchone()[0]
        self.assertNotIn(token, row_text)

    def test_user_sets_new_password_once_and_all_sessions_are_revoked(self):
        user = make_user('09128000001', password=FAKE_PASSWORD)
        old_client = Client()
        self.assertEqual(login(old_client, '09128000001', FAKE_PASSWORD).status_code, 302)
        self.assertEqual(old_client.get('/cart/').status_code, 200)

        admin = Client()
        admin.force_login(self.admin)
        path = self._extract_reset_path(self._issue(admin, user))

        page = Client().get(path)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'تعیین رمز عبور جدید')

        weak = Client().post(
            path,
            {'new_password': '12345678', 'new_password2': '12345678'},
        )
        self.assertContains(weak, 'رمز عبور نباید فقط از عدد تشکیل شود.')

        mismatch = Client().post(
            path,
            {
                'new_password': ANOTHER_FAKE_PASSWORD,
                'new_password2': 'Different-Fake-Pass-2026!',
            },
        )
        self.assertContains(mismatch, 'تکرار رمز عبور با رمز عبور مطابقت ندارد.')

        done = Client().post(
            path,
            {
                'new_password': ANOTHER_FAKE_PASSWORD,
                'new_password2': ANOTHER_FAKE_PASSWORD,
            },
        )
        self.assertEqual(done.status_code, 302)
        self.assertEqual(done['Location'], '/accounts/login/')
        user.refresh_from_db()
        self.assertTrue(user.check_password(ANOTHER_FAKE_PASSWORD))
        self.assertFalse(user.check_password(FAKE_PASSWORD))
        # Every existing session of that user is gone.
        self.assertEqual(old_client.get('/cart/').status_code, 302)
        # The old password no longer logs in; the new one does.
        self.assertEqual(login(Client(), '09128000001', FAKE_PASSWORD).status_code, 200)
        self.assertEqual(
            login(Client(), '09128000001', ANOTHER_FAKE_PASSWORD).status_code, 302
        )

        # The link is single-use.
        reused = Client().post(
            path,
            {
                'new_password': FAKE_PASSWORD,
                'new_password2': FAKE_PASSWORD,
            },
        )
        self.assertContains(reused, 'لینک بازیابی نامعتبر یا منقضی شده است.')
        user.refresh_from_db()
        self.assertTrue(user.check_password(ANOTHER_FAKE_PASSWORD))

        audit = AuditLog.objects.get(action='password_reset.completed')
        self.assertEqual(audit.target_id, user.id)
        with connection.cursor() as cur:
            cur.execute(
                'SELECT row_to_json(a)::text FROM audit_log a WHERE a.id = %s',
                [audit.id],
            )
            row_text = cur.fetchone()[0]
        self.assertNotIn(FAKE_PASSWORD, row_text)
        self.assertNotIn(ANOTHER_FAKE_PASSWORD, row_text)
        self.assertNotIn(user.password, row_text)

    def test_expired_or_unknown_token_is_rejected(self):
        admin = Client()
        admin.force_login(self.admin)
        path = self._extract_reset_path(self._issue(admin, self.buyer))
        with connection.cursor() as cur:
            cur.execute(
                'UPDATE password_reset_token SET expires_at = %s',
                [timezone.now() - timezone.timedelta(seconds=1)],
            )
        response = Client().get(path)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'لینک بازیابی نامعتبر یا منقضی شده است.')
        unknown = Client().get('/accounts/password/reset/not-a-real-token/')
        self.assertContains(unknown, 'لینک بازیابی نامعتبر یا منقضی شده است.')
        self.assertEqual(RESET_TOKEN_TTL_MINUTES, 30)

    def test_new_issue_invalidates_previous_unused_link(self):
        admin = Client()
        admin.force_login(self.admin)
        first = self._extract_reset_path(self._issue(admin, self.buyer))
        second = self._extract_reset_path(self._issue(admin, self.buyer))
        self.assertNotEqual(first, second)
        self.assertContains(
            Client().get(first), 'لینک بازیابی نامعتبر یا منقضی شده است.'
        )
        self.assertContains(Client().get(second), 'تعیین رمز عبور جدید')

    def test_only_admin_can_issue_and_reason_is_required(self):
        url = f'/manage/users/{self.buyer.id}/password-reset/'
        for actor in (self.buyer, self.seller):
            client = Client()
            client.force_login(actor)
            before = AuditLog.objects.filter(action='password_reset.issued').count()
            response = client.post(url, {'reason': 'fake attempt'})
            self.assertEqual(response.status_code, 404)
            self.assertEqual(
                AuditLog.objects.filter(action='password_reset.issued').count(), before
            )
        anon = Client().post(url, {'reason': 'fake attempt'})
        self.assertEqual(anon.status_code, 302)
        self.assertIn('/accounts/login/', anon['Location'])

        admin = Client()
        admin.force_login(self.admin)
        missing = admin.post(url, {'reason': '   '})
        self.assertEqual(missing.status_code, 302)
        self.assertEqual(missing['Location'], '/manage/users/')
        with connection.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM password_reset_token')
            self.assertEqual(cur.fetchone()[0], 0)
        self.assertFalse(AuditLog.objects.filter(action='password_reset.issued').exists())

    def test_reset_works_in_live_mode_without_sms(self):
        user = make_user('09128000002', password=FAKE_PASSWORD)
        admin = Client()
        admin.force_login(self.admin)
        with self.settings(PAYMENT_MODE='live'):
            response = self._issue(admin, user)
            self.assertEqual(response.status_code, 200)
            path = self._extract_reset_path(response)
            done = Client().post(
                path,
                {
                    'new_password': ANOTHER_FAKE_PASSWORD,
                    'new_password2': ANOTHER_FAKE_PASSWORD,
                },
            )
            self.assertEqual(done.status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.check_password(ANOTHER_FAKE_PASSWORD))

    def test_changing_password_invalidates_outstanding_reset_link(self):
        user = make_user('09128000003', password=FAKE_PASSWORD)
        admin = Client()
        admin.force_login(self.admin)
        path = self._extract_reset_path(self._issue(admin, user))
        user_client = Client()
        user_client.force_login(user)
        changed = user_client.post(
            '/accounts/password/change/',
            {
                'current_password': FAKE_PASSWORD,
                'new_password': ANOTHER_FAKE_PASSWORD,
                'new_password2': ANOTHER_FAKE_PASSWORD,
            },
        )
        self.assertEqual(changed.status_code, 302)
        self.assertContains(
            Client().get(path), 'لینک بازیابی نامعتبر یا منقضی شده است.'
        )
