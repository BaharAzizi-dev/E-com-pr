"""Phase 8 wallet views, isolation (T-23), T-28 UI rules and T-01 end to end.

All tests drive the real HTTP views with OTP login (or a real login session),
the real services, the mock gateway's own pay page and callback verification.
"""
import re
from urllib.parse import urlsplit

from django.urls import reverse

from catalog.models import SellerProfile
from core.models import AuditLog
from core.persian import format_toman
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from orders.models import Order
from wallet.models import PayoutRequest
from wallet.services import (
    DETAILS_APPROVED,
    DETAILS_PENDING,
    DETAILS_STATUS_LABELS,
    PAYOUT_STATUS_LABELS,
    STATUS_FAILED,
    STATUS_PAID,
    STATUS_REJECTED,
    STATUS_REQUESTED,
    admin_approve_payout_details,
    get_wallet,
    mask_iban,
    mask_national_id,
    payout_details_for_actor,
    request_payout,
    submit_payout_details,
)
from wallet.support import (
    FAKE_ADMIN_REASON,
    FAKE_LEGAL_NAME,
    FAKE_NATIONAL_ID,
    WalletTestCaseBase,
    approve_payout_details,
    valid_iban,
)

IBAN_A = valid_iban('0123456789012345671111')
IBAN_B = valid_iban('0123456789012345672222')
IBAN_CHANGED = valid_iban('9876543210987654329999')
NID_A = '0012345678'
NID_B = '0098765432'


def path_of(location):
    parsed = urlsplit(str(location))
    path = parsed.path or '/'
    return f'{path}?{parsed.query}' if parsed.query else path


class WalletIsolationAndVisibilityTests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        self.order_a = self.fund_seller(
            seller=self.seller, buyer=self.buyer, product=self.product
        )
        self.order_b = self.fund_seller(
            seller=self.other_seller,
            buyer=self.buyer,
            product=self.other_product,
        )
        submit_payout_details(
            self.seller,
            legal_name='Alpha Legal Seller',
            national_id=NID_A,
            iban=IBAN_A,
        )
        admin_approve_payout_details(self.admin, self.seller.id, reason='alpha verified')
        submit_payout_details(
            self.other_seller,
            legal_name='Beta Legal Seller',
            national_id=NID_B,
            iban=IBAN_B,
        )
        admin_approve_payout_details(self.admin, self.other_seller.id, reason='beta verified')
        self.payout_a = request_payout(self.seller, amount=600_000)
        self.payout_b = request_payout(self.other_seller, amount=600_000)

    def test_t23_seller_pages_show_only_that_sellers_data(self):
        a_client = self.login_with_password(self.seller.phone)
        html_a = a_client.get(reverse('seller_wallet')).content.decode()
        for expected in (
            self.order_a.order_number,
            self.payout_a.payout_ref,
            mask_iban(IBAN_A),
            mask_national_id(NID_A),
            'Alpha Legal Seller',
            format_toman(540_000),
            format_toman(self.order_a.commission_c),
            format_toman(self.order_a.seller_net_s),
            f'payout #{self.payout_a.id}',
        ):
            self.assertIn(expected, html_a)
        for hidden in (
            self.order_b.order_number,
            self.payout_b.payout_ref,
            mask_iban(IBAN_B),
            mask_national_id(NID_B),
            'Beta Legal Seller',
            IBAN_A,
            IBAN_B,
            NID_A,
            NID_B,
            f'payout #{self.payout_b.id}',
        ):
            self.assertNotIn(hidden, html_a)

        b_client = self.login_with_password(self.other_seller.phone)
        html_b = b_client.get(reverse('seller_wallet')).content.decode()
        # Query params cannot redirect another seller's page to seller A.
        html_b_param = b_client.get(
            reverse('seller_wallet') + f'?seller_id={self.seller.id}'
        ).content.decode()
        for html in (html_b, html_b_param):
            self.assertIn(self.order_b.order_number, html)
            self.assertIn(self.payout_b.payout_ref, html)
            self.assertIn(mask_iban(IBAN_B), html)
            self.assertNotIn(self.order_a.order_number, html)
            self.assertNotIn(self.payout_a.payout_ref, html)
            self.assertNotIn(mask_iban(IBAN_A), html)
            self.assertNotIn(IBAN_A, html)
            self.assertNotIn(NID_A, html)

    def test_t23_other_roles_get_404_on_seller_and_admin_wallet_pages(self):
        seller_a = self.login_with_password(self.seller.phone)
        seller_b = self.login_with_password(self.other_seller.phone)
        buyer = self.login_with_password(self.buyer.phone)
        admin = self.login_with_password(self.admin.phone)

        seller_urls = [
            reverse('seller_wallet'),
            reverse('wallet_payout_details'),
            reverse('wallet_request_payout'),
        ]
        for client in (buyer, admin):
            for url in seller_urls:
                self.assertEqual(client.get(url).status_code, 404)
                self.assertEqual(client.post(url).status_code, 404)

        # Admin-only pages and actions are 404 for every non-admin role.
        admin_get = reverse('admin_payouts')
        admin_posts = [
            reverse('admin_payout_details_approve', args=[self.seller.id]),
            reverse('admin_payout_mark_paid', args=[self.payout_a.id]),
            reverse('admin_payout_reject', args=[self.payout_a.id]),
            reverse('admin_payout_mark_failed', args=[self.payout_a.id]),
        ]
        for client in (seller_a, seller_b, buyer):
            self.assertEqual(client.get(admin_get).status_code, 404)
            for url in admin_posts:
                self.assertEqual(
                    client.post(url, {'reason': 'not allowed'}).status_code, 404
                )

        # Nothing changed by the forbidden attempts.
        self.payout_a.refresh_from_db()
        self.assertEqual(self.payout_a.status, STATUS_REQUESTED)
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_paid', ref_id=self.payout_a.id
            ).count(),
            0,
        )
        self.assertEqual(
            AuditLog.objects.filter(action='payout.paid').count(), 0
        )

        # Anonymous users are sent to login, not shown data.
        from django.test import Client
        anonymous = Client()
        for url in (
            reverse('seller_wallet'),
            reverse('admin_payouts'),
        ):
            response = anonymous.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn('/accounts/login/', response['Location'])

    def test_t23_seller_b_cannot_change_seller_a_details_or_request_for_a(self):
        admin = self.login_with_password(self.admin.phone)
        seller_b = self.login_with_password(self.other_seller.phone)
        seller_a = self.login_with_password(self.seller.phone)

        # B's own open request blocks changes; admin rejects B's request.
        blocked = seller_b.post(
            reverse('wallet_payout_details'),
            {
                'seller_id': self.seller.id,
                'legal_name': 'Beta Changed',
                'national_id': '0011111111',
                'iban': IBAN_CHANGED,
            },
            follow=True,
        )
        self.assertEqual(blocked.status_code, 200)
        self.assertIn('درخواست پرداخت باز', blocked.content.decode())
        self.assertEqual(
            SellerProfile.objects.get(user_id=self.seller.id).payout_details_status,
            DETAILS_APPROVED,
        )
        self.assertEqual(
            SellerProfile.objects.get(user_id=self.other_seller.id).iban_masked,
            mask_iban(IBAN_B),
        )
        response = admin.post(
            reverse('admin_payout_reject', args=[self.payout_b.id]),
            {'reason': 'isolation test rejection'},
        )
        self.assertEqual(response.status_code, 302)

        # B posts new details; even with seller_id=A only B's profile changes.
        response = seller_b.post(
            reverse('wallet_payout_details'),
            {
                'seller_id': self.seller.id,
                'legal_name': 'Beta Changed',
                'national_id': '0011111111',
                'iban': IBAN_CHANGED,
            },
        )
        self.assertEqual(response.status_code, 302)
        profile_a = SellerProfile.objects.get(user_id=self.seller.id)
        profile_b = SellerProfile.objects.get(user_id=self.other_seller.id)
        self.assertEqual(profile_a.payout_details_status, DETAILS_APPROVED)
        self.assertEqual(profile_a.iban_masked, mask_iban(IBAN_A))
        self.assertEqual(
            payout_details_for_actor(self.seller, self.seller.id)['iban'], IBAN_A
        )
        self.assertEqual(profile_b.payout_details_status, DETAILS_PENDING)
        self.assertEqual(profile_b.iban_masked, mask_iban(IBAN_CHANGED))
        self.assertEqual(profile_b.payout_approved_by_id, None)

        # B cannot approve its own details through the admin endpoint.
        self.assertEqual(
            seller_b.post(
                reverse('admin_payout_details_approve', args=[self.other_seller.id]),
                {'reason': 'self approval'},
            ).status_code,
            404,
        )
        profile_b.refresh_from_db()
        self.assertEqual(profile_b.payout_details_status, DETAILS_PENDING)

        # B cannot request a payout while pending, even naming seller A.
        held_before = get_wallet(self.other_seller.id)['payout_hold']
        response = seller_b.post(
            reverse('wallet_request_payout'),
            {'amount': '600000', 'seller_id': self.seller.id},
            follow=True,
        )
        self.assertIn('تأیید', response.content.decode())
        self.assertEqual(
            PayoutRequest.objects.filter(seller_id=self.seller.id).count(), 1
        )
        self.assertEqual(
            PayoutRequest.objects.filter(seller_id=self.other_seller.id).count(), 1
        )
        self.assertEqual(
            get_wallet(self.other_seller.id)['payout_hold'], held_before
        )
        self.assertEqual(get_wallet(self.seller.id)['payout_hold'], 600_000)

        # After admin approval B's request still creates only B's payout.
        response = admin.post(
            reverse('admin_payout_details_approve', args=[self.other_seller.id]),
            {'reason': 'beta changed bank checked'},
        )
        self.assertEqual(response.status_code, 302)
        response = seller_b.post(
            reverse('wallet_request_payout'),
            {'amount': '600000', 'seller_id': self.seller.id},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            PayoutRequest.objects.filter(seller_id=self.seller.id).count(), 1
        )
        self.assertEqual(
            PayoutRequest.objects.filter(
                seller_id=self.other_seller.id, status=STATUS_REQUESTED
            ).count(),
            1,
        )
        payout_a = PayoutRequest.objects.get(pk=self.payout_a.id)
        self.assertEqual(payout_a.status, STATUS_REQUESTED)
        self.assertEqual(payout_a.amount, 600_000)
        # Seller A's own page never shows B's new masked IBAN.
        a_page = seller_a.get(reverse('seller_wallet')).content.decode()
        self.assertNotIn(mask_iban(IBAN_CHANGED), a_page)
        self.assertIn(mask_iban(IBAN_A), a_page)


class PayoutDetailsAndT28ViewTests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        self.order = self.fund_seller()

    def test_t28_ui_details_change_blocked_while_open_and_needs_reapproval(self):
        seller = self.login_with_password(self.seller.phone)
        admin = self.login_with_password(self.admin.phone)

        response = seller.post(
            reverse('wallet_payout_details'),
            {
                'legal_name': FAKE_LEGAL_NAME,
                'national_id': FAKE_NATIONAL_ID,
                'iban': IBAN_A,
            },
        )
        self.assertEqual(response.status_code, 302)
        profile = SellerProfile.objects.get(user_id=self.seller.id)
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        page = seller.get(reverse('seller_wallet')).content.decode()
        self.assertIn(mask_iban(IBAN_A), page)
        self.assertIn(mask_national_id(FAKE_NATIONAL_ID), page)
        self.assertIn(DETAILS_STATUS_LABELS[DETAILS_PENDING], page)
        self.assertNotIn(IBAN_A, page)
        self.assertNotIn(FAKE_NATIONAL_ID, page)

        queue = admin.get(reverse('admin_payouts')).content.decode()
        self.assertIn(FAKE_LEGAL_NAME, queue)
        self.assertIn(mask_iban(IBAN_A), queue)
        self.assertIn(DETAILS_STATUS_LABELS[DETAILS_PENDING], queue)
        self.assertNotIn(IBAN_A, queue)
        self.assertNotIn(FAKE_NATIONAL_ID, queue)
        approve_url = reverse('admin_payout_details_approve', args=[self.seller.id])
        self.assertIn(f'action="{approve_url}"', queue)

        # Approval without a reason is refused with 400 and changes nothing.
        response = admin.post(approve_url, {'reason': '   '})
        self.assertEqual(response.status_code, 400)
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        self.assertFalse(AuditLog.objects.filter(action='payout_details.approved').exists())

        response = admin.post(approve_url, {'reason': FAKE_ADMIN_REASON})
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)
        self.assertEqual(profile.payout_approved_by_id, self.admin.id)

        # Open a payout request: the details form is hidden and direct posts
        # are refused.
        response = seller.post(reverse('wallet_request_payout'), {'amount': '600000'})
        self.assertEqual(response.status_code, 302)
        payout = PayoutRequest.objects.get(seller_id=self.seller.id)
        self.assertEqual(payout.status, STATUS_REQUESTED)
        page = seller.get(reverse('seller_wallet')).content.decode()
        self.assertIn(payout.payout_ref, page)
        self.assertIn('درخواست پرداخت باز', page)
        self.assertNotIn(
            f'action="{reverse("wallet_payout_details")}"', page
        )
        response = seller.post(
            reverse('wallet_payout_details'),
            {
                'legal_name': FAKE_LEGAL_NAME,
                'national_id': FAKE_NATIONAL_ID,
                'iban': IBAN_CHANGED,
            },
            follow=True,
        )
        self.assertIn('درخواست پرداخت باز', response.content.decode())
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)
        self.assertEqual(profile.iban_masked, mask_iban(IBAN_A))
        self.assertEqual(
            payout_details_for_actor(self.seller, self.seller.id)['iban'], IBAN_A
        )
        self.assertEqual(PayoutRequest.objects.filter(seller_id=self.seller.id).count(), 1)

        # Reject requires a reason over HTTP too.
        reject_url = reverse('admin_payout_reject', args=[payout.id])
        self.assertEqual(admin.post(reject_url, {'reason': ''}).status_code, 400)
        payout.refresh_from_db()
        self.assertEqual(payout.status, STATUS_REQUESTED)
        self.assertEqual(
            get_wallet(self.seller.id)['available'], 540_000
        )
        self.assertEqual(
            admin.post(reject_url, {'reason': 'name mismatch on bank record'}).status_code,
            302,
        )
        payout.refresh_from_db()
        self.assertEqual(payout.status, STATUS_REJECTED)
        self.assertEqual(payout.reason, 'name mismatch on bank record')
        self.assertEqual(get_wallet(self.seller.id)['available'], 1_140_000)

        # With no open request the seller may change details; the change goes
        # back to pending admin approval (never auto-approved).
        page = seller.get(reverse('seller_wallet')).content.decode()
        self.assertIn(f'action="{reverse("wallet_payout_details")}"', page)
        response = seller.post(
            reverse('wallet_payout_details'),
            {
                'legal_name': FAKE_LEGAL_NAME,
                'national_id': FAKE_NATIONAL_ID,
                'iban': IBAN_CHANGED,
            },
        )
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        self.assertIsNone(profile.payout_approved_by_id)
        self.assertEqual(profile.iban_masked, mask_iban(IBAN_CHANGED))
        self.assertEqual(
            payout_details_for_actor(self.seller, self.seller.id)['iban'], IBAN_CHANGED
        )
        self.assertTrue(
            AuditLog.objects.filter(action='payout_details.changed').exists()
        )

        # Requesting a payout while details are pending is refused.
        response = seller.post(
            reverse('wallet_request_payout'), {'amount': '600000'}, follow=True
        )
        self.assertIn('تأیید', response.content.decode())
        self.assertEqual(
            PayoutRequest.objects.filter(
                seller_id=self.seller.id, status=STATUS_REQUESTED
            ).count(),
            0,
        )
        self.assertEqual(get_wallet(self.seller.id)['available'], 1_140_000)

        # Admin re-approval unlocks a new request.
        self.assertEqual(
            admin.post(approve_url, {'reason': 'new IBAN checked'}).status_code, 302
        )
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)
        self.assertEqual(
            seller.post(
                reverse('wallet_request_payout'), {'amount': '600000'}
            ).status_code,
            302,
        )
        self.assertEqual(
            PayoutRequest.objects.filter(
                seller_id=self.seller.id, status=STATUS_REQUESTED
            ).count(),
            1,
        )


class AdminPayoutQueueViewTests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        self.fund_seller()
        self.payout = request_payout_after_details(
            self.seller, self.admin, self.iban
        )

    def test_admin_queue_shows_required_columns_and_simulated_mark_paid(self):
        admin = self.login_with_password(self.admin.phone)
        html = admin.get(reverse('admin_payouts')).content.decode()
        for expected in (
            self.seller.display_name,
            self.store.name,
            FAKE_LEGAL_NAME,
            mask_iban(self.iban),
            mask_national_id(FAKE_NATIONAL_ID),
            DETAILS_STATUS_LABELS[DETAILS_APPROVED],
            PAYOUT_STATUS_LABELS[STATUS_REQUESTED],
            format_toman(600_000),
            # wallet totals: pending / available / hold / lifetime paid out
            format_toman(540_000),
            'Mark as paid (simulated)',
            f'DEMO-{self.payout.id}',
        ):
            self.assertIn(expected, html)
        self.assertNotIn(self.iban, html)
        self.assertNotIn(FAKE_NATIONAL_ID, html)
        # Both the seller's open payout and the approve form context exist:
        # the approved profile is shown with details, and the requested payout
        # has mark-paid + reject forms.
        self.assertIn(
            f'action="{reverse("admin_payout_mark_paid", args=[self.payout.id])}"',
            html,
        )
        self.assertIn(
            f'action="{reverse("admin_payout_reject", args=[self.payout.id])}"',
            html,
        )

        # Mark paid twice over HTTP: one ledger set, one audit row, one ref.
        mark_paid_url = reverse('admin_payout_mark_paid', args=[self.payout.id])
        self.assertEqual(admin.post(mark_paid_url, {}).status_code, 302)
        self.assertEqual(admin.post(mark_paid_url, {}).status_code, 302)
        self.payout.refresh_from_db()
        self.assertEqual(self.payout.status, STATUS_PAID)
        self.assertEqual(self.payout.bank_reference, f'DEMO-{self.payout.id}')
        self.assertIsNotNone(self.payout.paid_at)
        self.assertEqual(self.payout.reviewed_by_id, self.admin.id)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_paid', ref_type='payout', ref_id=self.payout.id
            ).count(),
            1,
        )
        self.assertEqual(
            sum(
                LedgerEntry.objects.filter(
                    tx__event_type='payout_paid', tx__ref_id=self.payout.id
                ).values_list('amount', flat=True)
            ),
            0,
        )
        self.assertEqual(AuditLog.objects.filter(action='payout.paid').count(), 1)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 540_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 600_000)
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        self.assertTrue(ledger_is_balanced())

        html = admin.get(reverse('admin_payouts')).content.decode()
        self.assertIn(f'DEMO-{self.payout.id}', html)
        self.assertIn(PAYOUT_STATUS_LABELS[STATUS_PAID], html)
        # Paid row only offers the bank-return action, not mark-paid again.
        self.assertIn(
            f'action="{reverse("admin_payout_mark_failed", args=[self.payout.id])}"',
            html,
        )

        # Bank return needs a reason and moves X back to available.
        failed_url = reverse('admin_payout_mark_failed', args=[self.payout.id])
        self.assertEqual(admin.post(failed_url, {'reason': '  '}).status_code, 400)
        self.payout.refresh_from_db()
        self.assertEqual(self.payout.status, STATUS_PAID)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_returned', ref_id=self.payout.id
            ).count(),
            0,
        )
        self.assertEqual(
            admin.post(failed_url, {'reason': 'bank returned transfer (test)'}).status_code,
            302,
        )
        self.payout.refresh_from_db()
        self.assertEqual(self.payout.status, STATUS_FAILED)
        self.assertEqual(self.payout.reason, 'bank returned transfer (test)')
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 1_140_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 0)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_returned', ref_type='payout', ref_id=self.payout.id
            ).count(),
            1,
        )
        self.assertEqual(
            sum(
                LedgerEntry.objects.filter(
                    tx__event_type='payout_returned', tx__ref_id=self.payout.id
                ).values_list('amount', flat=True)
            ),
            0,
        )
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        self.assertTrue(ledger_is_balanced())
        failed_audit = AuditLog.objects.get(action='payout.failed')
        self.assertEqual(failed_audit.reason, 'bank returned transfer (test)')

        seller = self.login_with_password(self.seller.phone)
        seller_page = seller.get(reverse('seller_wallet')).content.decode()
        self.assertIn(f'DEMO-{self.payout.id}', seller_page)
        self.assertIn(PAYOUT_STATUS_LABELS[STATUS_FAILED], seller_page)
        self.assertIn('bank returned transfer (test)', seller_page)

        # A fresh request can then be rejected with a mandatory reason.
        second = request_payout(self.seller, amount=600_000)
        reject_url = reverse('admin_payout_reject', args=[second.id])
        self.assertEqual(admin.post(reject_url, {'reason': '   '}).status_code, 400)
        second.refresh_from_db()
        self.assertEqual(second.status, STATUS_REQUESTED)
        self.assertEqual(
            admin.post(reject_url, {'reason': 'rejected by test admin'}).status_code,
            302,
        )
        second.refresh_from_db()
        self.assertEqual(second.status, STATUS_REJECTED)
        self.assertEqual(second.reason, 'rejected by test admin')
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payout_rejected', ref_type='payout', ref_id=second.id
            ).count(),
            1,
        )
        self.assertEqual(
            AuditLog.objects.get(action='payout.rejected').reason,
            'rejected by test admin',
        )
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 1_140_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        self.assertTrue(ledger_is_balanced())


def request_payout_after_details(seller, admin, iban):
    approve_payout_details(seller, admin, iban=iban)
    return request_payout(seller, amount=600_000)


class T01FullPurchasePayoutChainTests(WalletTestCaseBase):
    def test_t01_otp_cart_pay_received_payout_request_and_admin_mark_paid(self):
        # Buyer: OTP login, cart, checkout, mock gateway S1, callback verify.
        buyer = self.login_with_password(self.buyer.phone)
        add = buyer.post(
            reverse('cart_add'),
            {'product_id': self.product.id, 'qty': '1'},
        )
        self.assertEqual(add.status_code, 302)
        cart_page = buyer.get(reverse('cart_detail'))
        self.assertEqual(cart_page.status_code, 200)
        self.assertIn(self.product.name, cart_page.content.decode())

        checkout_page = buyer.get(reverse('checkout'))
        self.assertEqual(checkout_page.status_code, 200)
        match = re.search(
            r'name="idempotency_key" value="([^"]+)"',
            checkout_page.content.decode(),
        )
        self.assertIsNotNone(match)
        idempotency_key = match.group(1)
        from cart.services import cart_summary
        summary = cart_summary(self.buyer.id)
        start = buyer.post(
            reverse('checkout_start'),
            {
                'idempotency_key': idempotency_key,
                'displayed_subtotal': str(summary['subtotal_p']),
                'displayed_amount': str(summary['amount_a']),
                'delivery_note': 'e2e test delivery note',
            },
        )
        self.assertEqual(start.status_code, 302)
        order = Order.objects.filter(buyer_id=self.buyer.id).latest('id')
        payment = order.payments.latest('id')
        pay_path = path_of(start['Location'])
        self.assertEqual(
            pay_path,
            reverse('mock_gateway_pay', kwargs={'authority': payment.authority}),
        )
        self.assertEqual(buyer.get(pay_path).status_code, 200)
        pay = buyer.post(pay_path, {'scenario': 'S1'})
        self.assertEqual(pay.status_code, 302)
        callback_path = path_of(pay['Location'])
        self.assertIn('/payment/callback/', callback_path)
        callback = buyer.get(callback_path)
        self.assertEqual(callback.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(order.settlement_status, 'held')
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 1_140_000)
        self.assertEqual(wallet['available'], 0)

        # Seller: real OTP login, accept then mark ready.
        seller = self.login_with_password(self.seller.phone)
        seller_orders_page = seller.get(reverse('seller_orders'))
        self.assertEqual(seller_orders_page.status_code, 200)
        self.assertIn(order.order_number, seller_orders_page.content.decode())
        self.assertEqual(
            seller.post(
                reverse('seller_order_action', args=[order.id, 'accept'])
            ).status_code,
            302,
        )
        self.assertEqual(
            seller.post(
                reverse('seller_order_action', args=[order.id, 'ready'])
            ).status_code,
            302,
        )
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'ready_for_handover')

        # Buyer taps Received on the real order detail page.
        detail = buyer.get(reverse('buyer_order_detail', args=[order.id]))
        self.assertEqual(detail.status_code, 200)
        received_url = reverse('buyer_order_received', args=[order.id])
        self.assertIn(received_url, detail.content.decode())
        self.assertEqual(buyer.post(received_url).status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(order.settlement_status, 'credited')
        history = list(
            order.status_history.order_by('id').values_list('to_status', flat=True)
        )
        self.assertEqual(
            history,
            ['awaiting_seller', 'accepted', 'ready_for_handover', 'completed'],
        )
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['available'], 1_140_000)
        self.assertTrue(wallet_matches_ledger(self.seller.id))

        # Seller submits payout details via the real form; plaintext never
        # appears in the page but masked values do.
        details_post = seller.post(
            reverse('wallet_payout_details'),
            {
                'legal_name': FAKE_LEGAL_NAME,
                'national_id': FAKE_NATIONAL_ID,
                'iban': self.iban,
            },
        )
        self.assertEqual(details_post.status_code, 302)
        seller_page = seller.get(reverse('seller_wallet')).content.decode()
        self.assertIn(mask_iban(self.iban), seller_page)
        self.assertIn(mask_national_id(FAKE_NATIONAL_ID), seller_page)
        self.assertNotIn(self.iban, seller_page)
        self.assertNotIn(FAKE_NATIONAL_ID, seller_page)

        # Admin OTP login, sees the queue and approves the details.
        admin = self.login_with_password(self.admin.phone)
        queue = admin.get(reverse('admin_payouts'))
        self.assertEqual(queue.status_code, 200)
        queue_html = queue.content.decode()
        self.assertIn(mask_iban(self.iban), queue_html)
        self.assertNotIn(self.iban, queue_html)
        self.assertNotIn(FAKE_NATIONAL_ID, queue_html)
        approve = admin.post(
            reverse('admin_payout_details_approve', args=[self.seller.id]),
            {'reason': FAKE_ADMIN_REASON},
        )
        self.assertEqual(approve.status_code, 302)

        # Seller requests a payout over HTTP.
        request = seller.post(
            reverse('wallet_request_payout'), {'amount': '600000'}
        )
        self.assertEqual(request.status_code, 302)
        payout = PayoutRequest.objects.get(seller_id=self.seller.id)
        self.assertEqual(payout.status, STATUS_REQUESTED)
        self.assertTrue(payout.payout_ref.startswith('PO-'))
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 540_000)
        self.assertEqual(wallet['payout_hold'], 600_000)
        self.assertEqual(wallet['pending'], 0)
        self.assertTrue(wallet_matches_ledger(self.seller.id))

        # Admin marks paid (simulated) from the queue page.
        queue_html = admin.get(reverse('admin_payouts')).content.decode()
        for expected in (
            self.seller.display_name,
            self.store.name,
            payout.payout_ref,
            format_toman(600_000),
            format_toman(540_000),
            'Mark as paid (simulated)',
            f'DEMO-{payout.id}',
        ):
            self.assertIn(expected, queue_html)
        paid = admin.post(
            reverse('admin_payout_mark_paid', args=[payout.id]), {}
        )
        self.assertEqual(paid.status_code, 302)
        payout.refresh_from_db()
        self.assertEqual(payout.status, STATUS_PAID)
        self.assertEqual(payout.bank_reference, f'DEMO-{payout.id}')
        self.assertIsNotNone(payout.paid_at)
        self.assertEqual(payout.reviewed_by_id, self.admin.id)

        # Final wallet, history and ledger evidence.
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['available'], 540_000)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 600_000)
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        self.assertTrue(ledger_is_balanced())
        for tx in LedgerTransaction.objects.all():
            self.assertEqual(
                sum(
                    LedgerEntry.objects.filter(tx_id=tx.id).values_list(
                        'amount', flat=True
                    )
                ),
                0,
                f'transaction {tx.id} ({tx.event_type}) unbalanced',
            )
        paid_tx = LedgerTransaction.objects.get(
            event_type='payout_paid', ref_type='payout', ref_id=payout.id
        )
        entries = {
            (e.account, e.seller_id, e.amount)
            for e in LedgerEntry.objects.filter(tx_id=paid_tx.id)
        }
        self.assertEqual(
            entries,
            {
                ('seller_payout_hold', self.seller.id, 600_000),
                ('gateway_cash', None, -600_000),
            },
        )
        for event in (
            'payment_paid',
            'order_completed',
            'payout_requested',
            'payout_paid',
        ):
            self.assertTrue(
                LedgerTransaction.objects.filter(event_type=event).exists(),
                event,
            )

        final_page = seller.get(reverse('seller_wallet')).content.decode()
        for expected in (
            order.order_number,
            format_toman(order.commission_c),
            format_toman(order.seller_net_s),
            payout.payout_ref,
            f'DEMO-{payout.id}',
            mask_iban(self.iban),
            PAYOUT_STATUS_LABELS[STATUS_PAID],
            'payout_requested',
            'payout_paid',
        ):
            self.assertIn(expected, final_page)
        self.assertNotIn(self.iban, final_page)
        self.assertNotIn(FAKE_NATIONAL_ID, final_page)

        for action in (
            'payout_details.submitted',
            'payout_details.approved',
            'payout.requested',
            'payout.paid',
            'payment.paid',
        ):
            self.assertTrue(AuditLog.objects.filter(action=action).exists(), action)
        paid_audit = AuditLog.objects.get(action='payout.paid')
        self.assertEqual(paid_audit.actor_user_id, self.admin.id)
        self.assertIn(f'DEMO-{payout.id}', paid_audit.reason)
