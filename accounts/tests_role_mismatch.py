"""AC-01: authenticated role mismatch is audited as a security event."""
from django.db import connection
from django.test import Client

from core.models import AuditLog
from wallet.support import (
    WalletTestCaseBase,
)


class RoleMismatchSecurityEventTests(WalletTestCaseBase):
    def _mismatch_response(self, user, url):
        client = self.login(user)
        before = AuditLog.objects.filter(action='security.role_mismatch').count()
        response = client.get(url)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            AuditLog.objects.filter(action='security.role_mismatch').count(),
            before + 1,
        )
        row = AuditLog.objects.filter(action='security.role_mismatch').latest('id')
        self.assertEqual(row.actor_user_id, user.id)
        # No personal data (phone, display name, legal name, IBAN, national ID)
        # is copied into the security event row.
        with connection.cursor() as cur:
            cur.execute(
                'SELECT row_to_json(a)::text FROM audit_log a WHERE a.id = %s',
                [row.id],
            )
            row_text = cur.fetchone()[0]
        for secret in (user.phone, user.display_name, 'PERSONAL-DISPLAY-NAME'):
            if secret:
                self.assertNotIn(secret, row_text)
        self.assertNotIn(self.iban, row_text)
        self.assertNotIn('iran', row_text.lower())
        return response

    def test_buyer_on_seller_page_writes_security_event(self):
        self._mismatch_response(self.buyer, '/sell/wallet/')

    def test_seller_on_admin_page_writes_security_event(self):
        self._mismatch_response(self.seller, '/manage/payouts/')

    def test_admin_on_seller_page_writes_security_event(self):
        self._mismatch_response(self.admin, '/sell/wallet/')

    def test_multiple_wrong_role_attempts_each_write_a_row(self):
        client = self.login(self.buyer)
        for _ in range(3):
            self.assertEqual(client.get('/sell/wallet/').status_code, 404)
        self.assertEqual(
            AuditLog.objects.filter(
                action='security.role_mismatch', actor_user_id=self.buyer.id
            ).count(),
            3,
        )

    def test_anonymous_is_redirected_without_security_event(self):
        anonymous = Client()
        before = AuditLog.objects.filter(action='security.role_mismatch').count()
        response = anonymous.get('/sell/wallet/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/otp/request/', response['Location'])
        self.assertEqual(
            AuditLog.objects.filter(action='security.role_mismatch').count(),
            before,
        )
