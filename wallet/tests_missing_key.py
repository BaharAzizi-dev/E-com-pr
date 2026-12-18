"""Missing/invalid PAYOUT_ENCRYPTION_KEY behaviour (Phase 8 STEP 0b item 5).

Wallet page, admin payout queue and seed must never 500 or leak the key or
plaintext details when the key is absent/invalid; the pages show a safe
message, and startup log + Django system check make the problem visible.
"""
import os
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core.checks import run_checks
from django.core.management import call_command
from django.test import TestCase, override_settings

from core.models import AuditLog, User
from core.startup import log_payout_encryption_warning
from wallet.crypto import KEY_ENV, encryption_key_status
from wallet.services import get_wallet
from wallet.support import (
    FAKE_LEGAL_NAME,
    FAKE_NATIONAL_ID,
    WalletTestCaseBase,
    approve_payout_details,
    valid_iban,
)

INVALID_KEY = 'not-a-valid-fernet-key-SECRET-VALUE-123'


class WalletMissingKeyViewTests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        self.fund_seller()
        self.other_iban = valid_iban('0123456789012345678901')
        approve_payout_details(self.seller, self.admin, iban=self.other_iban)

    def test_key_status_never_returns_or_uses_key_value(self):
        with patch.dict(os.environ, {KEY_ENV: ''}):
            self.assertEqual(encryption_key_status(), 'missing')
        with patch.dict(os.environ, {KEY_ENV: INVALID_KEY}):
            self.assertEqual(encryption_key_status(), 'invalid')
        with patch.dict(os.environ, {KEY_ENV: Fernet.generate_key().decode()}):
            self.assertEqual(encryption_key_status(), 'ok')

    def test_seller_wallet_page_safe_when_key_missing_or_invalid(self):
        seller = self.login(self.seller)
        for value in ('', INVALID_KEY):
            with self.subTest(key=value), patch.dict(os.environ, {KEY_ENV: value}):
                response = seller.get('/sell/wallet/')
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn('PAYOUT_ENCRYPTION_KEY', html)
                self.assertIn('رمزنگاری اطلاعات پرداخت', html)
                self.assertNotIn(self.other_iban, html)
                self.assertNotIn(FAKE_NATIONAL_ID, html)
                if value:
                    self.assertNotIn(value, html)

    def test_admin_payout_queue_safe_when_key_missing_or_invalid(self):
        admin = self.login(self.admin)
        for value in ('', INVALID_KEY):
            with self.subTest(key=value), patch.dict(os.environ, {KEY_ENV: value}):
                response = admin.get('/manage/payouts/')
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn('PAYOUT_ENCRYPTION_KEY', html)
                self.assertIn('رمزنگاری اطلاعات پرداخت', html)
                self.assertNotIn(self.other_iban, html)
                self.assertNotIn(FAKE_NATIONAL_ID, html)
                if value:
                    self.assertNotIn(value, html)

    def test_submit_details_with_missing_key_is_safe_not_500(self):
        from wallet.models import PayoutRequest
        PayoutRequest.objects.all().delete()
        seller = self.login(self.seller)
        with patch.dict(os.environ, {KEY_ENV: ''}):
            response = seller.post(
                '/sell/wallet/payout-details/',
                {
                    'legal_name': FAKE_LEGAL_NAME,
                    'national_id': FAKE_NATIONAL_ID,
                    'iban': self.other_iban,
                },
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('PAYOUT_ENCRYPTION_KEY', html)
        self.assertNotIn(self.other_iban, html)
        self.assertNotIn(FAKE_NATIONAL_ID, html)

    def test_system_check_warns_without_printing_the_key(self):
        with patch.dict(os.environ, {KEY_ENV: ''}):
            warnings = [
                w for w in run_checks() if w.id == 'core.W001'
            ]
        self.assertEqual(len(warnings), 1)
        self.assertIn('PAYOUT_ENCRYPTION_KEY', warnings[0].msg)
        with patch.dict(os.environ, {KEY_ENV: INVALID_KEY}):
            warnings = [w for w in run_checks() if w.id == 'core.W001']
        self.assertEqual(len(warnings), 1)
        self.assertNotIn(INVALID_KEY, warnings[0].msg)
        good_key = Fernet.generate_key().decode()
        with patch.dict(os.environ, {KEY_ENV: good_key}):
            self.assertEqual(
                [w for w in run_checks() if w.id == 'core.W001'], []
            )

    def test_startup_warning_is_visible_and_key_free(self):
        with patch.dict(os.environ, {KEY_ENV: INVALID_KEY}), self.assertLogs(
            'core.startup', level='WARNING'
        ) as logs:
            log_payout_encryption_warning()
        joined = '\n'.join(logs.output)
        self.assertIn('PAYOUT_ENCRYPTION_KEY', joined)
        self.assertIn('invalid', joined)
        self.assertNotIn(INVALID_KEY, joined)


@override_settings(PAYMENT_MODE='mock')
class SeedMissingKeyTests(TestCase):
    def _assert_seed_safe(self, value):
        with patch.dict(os.environ, {KEY_ENV: value}):
            stdout = StringIO()
            call_command('seed_demo', stdout=stdout)
            output = stdout.getvalue()
            seller = User.objects.get(phone='09000000011')
            wallet = get_wallet(seller.id)
            self.assertGreater(wallet['available'], 500_000)
            if value:
                self.assertNotIn(value, output)
                self.assertNotIn(
                    value,
                    '\n'.join(
                        r or '' for r in AuditLog.objects.values_list('reason', flat=True)
                    ),
                )

    def test_seed_succeeds_with_missing_key_and_prints_no_key(self):
        self._assert_seed_safe('')

    def test_seed_succeeds_with_invalid_key_and_prints_no_key(self):
        self._assert_seed_safe(INVALID_KEY)
