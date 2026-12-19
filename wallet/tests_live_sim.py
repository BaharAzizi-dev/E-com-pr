"""Live-mode admin payout UI/service must not offer or accept simulated pay."""
from core.models import AuditLog
from ledger.models import LedgerTransaction
from wallet.models import PayoutRequest
from wallet.services import (
    STATUS_PAID,
    STATUS_REQUESTED,
    WalletError,
    get_wallet,
    mark_payout_paid,
    request_payout,
)
from wallet.support import WalletTestCaseBase, approve_payout_details


class LiveModeSimulatedButtonTests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        # Build the fixture through the real mock flow, then every test runs
        # with PAYMENT_MODE=live.
        with self.settings(PAYMENT_MODE='mock'):
            # Ensure the URLconf is first resolved in mock mode (URL caches are
            # not rebuilt for PAYMENT_MODE overrides; mock views re-check mode).
            self.client.get('/accounts/otp/request/')
            self.fund_seller()
            approve_payout_details(self.seller, self.admin, iban=self.iban)
            self.payout = request_payout(self.seller, amount=600_000)

    def test_live_admin_page_does_not_render_simulated_button_or_demo_reference(self):
        with self.settings(PAYMENT_MODE='live'):
            admin = self.login(self.admin)
            html = admin.get('/manage/payouts/').content.decode()
        self.assertNotIn('Mark as paid (simulated)', html)
        self.assertNotIn('(شبیه‌سازی)', html)
        self.assertNotIn('DEMO-', html)
        self.assertIn('Mark as paid', html)

    def test_live_service_rejects_empty_and_demo_reference(self):
        with self.settings(PAYMENT_MODE='live'):
            with self.assertRaises(WalletError):
                mark_payout_paid(self.admin, self.payout.id)
            with self.assertRaises(WalletError):
                mark_payout_paid(
                    self.admin, self.payout.id, bank_reference=f'DEMO-{self.payout.id}'
                )
            self.payout.refresh_from_db()
            self.assertEqual(self.payout.status, STATUS_REQUESTED)
            self.assertEqual(
                LedgerTransaction.objects.filter(event_type='payout_paid').count(), 0
            )

    def test_live_http_post_without_reference_or_with_demo_rejected(self):
        with self.settings(PAYMENT_MODE='live'):
            self._live_http_assertions()

    def test_live_mode_never_generates_or_stores_a_simulated_reference(self):
        with self.settings(PAYMENT_MODE='live'):
            admin = self.login(self.admin)
            page = admin.get('/manage/payouts/')
            self.assertEqual(page.status_code, 200)
            html = page.content.decode()
            self.assertNotIn('Mark as paid (simulated)', html)
            self.assertNotIn('DEMO-', html)

            before_audit = AuditLog.objects.count()
            for reference in (
                None,
                '',
                f'DEMO-{self.payout.id}',
                f'demo-{self.payout.id}',
            ):
                with self.subTest(reference=reference), self.assertRaises(WalletError):
                    mark_payout_paid(
                        self.admin, self.payout.id, bank_reference=reference
                    )
            self.payout.refresh_from_db()
            self.assertEqual(self.payout.status, STATUS_REQUESTED)
            self.assertIsNone(self.payout.bank_reference)
            self.assertEqual(get_wallet(self.seller.id)['payout_hold'], 600_000)
            self.assertEqual(
                LedgerTransaction.objects.filter(event_type='payout_paid').count(), 0
            )
            self.assertEqual(AuditLog.objects.count(), before_audit)

            for reference in (f'DEMO-{self.payout.id}', f'demo-{self.payout.id}'):
                with self.subTest(http_reference=reference):
                    response = admin.post(
                        f'/manage/payouts/{self.payout.id}/mark-paid/',
                        {'bank_reference': reference},
                        follow=True,
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertNotIn(reference, response.content.decode())
                    self.payout.refresh_from_db()
                    self.assertEqual(self.payout.status, STATUS_REQUESTED)
                    self.assertIsNone(self.payout.bank_reference)
                    self.assertEqual(AuditLog.objects.count(), before_audit)

    def _live_http_assertions(self):
        admin = self.login(self.admin)
        url = f'/manage/payouts/{self.payout.id}/mark-paid/'
        for data in ({}, {'bank_reference': f'DEMO-{self.payout.id}'}):
            with self.subTest(data=data):
                response = admin.post(url, data, follow=True)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertNotIn(f'DEMO-{self.payout.id}</td>', html)
                self.payout.refresh_from_db()
                self.assertEqual(self.payout.status, STATUS_REQUESTED)
        self.assertEqual(get_wallet(self.seller.id)['payout_hold'], 600_000)

        response = admin.post(url, {'bank_reference': 'BANK-REAL-0001'})
        self.assertEqual(response.status_code, 302)
        self.payout.refresh_from_db()
        self.assertEqual(self.payout.status, STATUS_PAID)
        self.assertEqual(self.payout.bank_reference, 'BANK-REAL-0001')
        self.assertEqual(
            LedgerTransaction.objects.filter(event_type='payout_paid').count(), 1
        )
        self.assertTrue(PayoutRequest.objects.filter(pk=self.payout.pk).exists())
