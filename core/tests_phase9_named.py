"""Phase 9 step 8: named T-23 role/ownership isolation for Phase 9 surfaces.

Seller A must not read or mutate Seller B's orders, wallet/report data or
profile through IDs in URLs, query strings, headers or POST bodies; every
Phase 9 admin page/action (reports, audit, orders/payment retry, payouts,
Demo Controls/reset) is 404 to buyers/sellers and non-mutating without CSRF.
"""
from django.test import Client, override_settings
from django.urls import reverse

from catalog.models import SellerProfile
from core.models import AuditLog
from core.persian import format_toman
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from orders.models import Order
from wallet.services import get_wallet
from wallet.support import WalletTestCaseBase, create_paid_order, make_user, new_phone


@override_settings(PAYMENT_MODE='mock')
class T23Phase9NamedTests(WalletTestCaseBase):
    def test_t23_phase9_reports_admin_tools_and_cross_seller_ids_are_isolated(self):
        order_a = self.fund_seller()
        other_buyer = make_user(new_phone('0935'), roles=('buyer',))
        order_b = create_paid_order(other_buyer, self.other_product)

        admin = self.login(self.admin)
        seller_a = self.login(self.seller)
        buyer = self.login(self.buyer)
        anonymous = Client()

        # Admin Phase 9 pages open for an admin, 404 for buyer/seller, and
        # require login for anonymous visitors (except Demo Controls which is
        # deliberately indistinguishable from a missing page).
        admin_pages = (
            '/manage/reports/',
            '/manage/audit/',
            '/manage/orders/',
            '/manage/payouts/',
        )
        for url in admin_pages:
            self.assertEqual(admin.get(url).status_code, 200, url)
        for client in (buyer, seller_a):
            for url in admin_pages:
                self.assertEqual(client.get(url).status_code, 404, url)
        for url in admin_pages + ('/demo/controls/',):
            response = anonymous.get(url)
            if url == '/demo/controls/':
                self.assertEqual(response.status_code, 404)
            else:
                self.assertEqual(response.status_code, 302)
                self.assertIn('/accounts/otp/request/', response['Location'])
        self.assertEqual(seller_a.get('/demo/controls/').status_code, 404)
        self.assertEqual(buyer.get('/demo/controls/').status_code, 404)

        # Wrong-role POSTs on admin actions change nothing.
        payment_b = order_b.payments.latest('id')
        before_profile = SellerProfile.objects.get(
            user_id=self.other_seller.id
        ).payout_details_status
        targets = (
            (reverse('admin_payout_details_approve', args=[self.other_seller.id]),
             {'reason': 'unauthorized'}),
            (reverse('admin_payment_reconcile', args=[payment_b.id]), {}),
            (reverse('admin_order_cancel', args=[order_b.id]),
             {'reason': 'unauthorized'}),
            (reverse('demo_set_scenario'), {'scenario': 'S10'}),
            (reverse('demo_set_refund_mode'), {'mode': 'fail'}),
            (reverse('demo_forged_callback'), {}),
            (reverse('demo_reset'),
             {'confirmation': 'RESET-DEMO', 'reason': 'unauthorized'}),
        )
        from core.settings_reader import get_demo_setting

        before_scenario = get_demo_setting('default_scenario')
        before_refund_mode = get_demo_setting('mock_refund_mode')
        for client in (buyer, seller_a):
            for url, data in targets:
                self.assertEqual(client.post(url, data).status_code, 404)
        order_b.refresh_from_db()
        payment_b.refresh_from_db()
        self.assertEqual(order_b.order_status, 'awaiting_seller')
        self.assertEqual(order_b.payment_status, 'paid')
        self.assertEqual(payment_b.status, 'paid')
        self.assertEqual(
            SellerProfile.objects.get(
                user_id=self.other_seller.id
            ).payout_details_status,
            before_profile,
        )
        self.assertEqual(get_demo_setting('default_scenario'), before_scenario)
        self.assertEqual(get_demo_setting('mock_refund_mode'), before_refund_mode)

        # Seller A using Seller B's order IDs on every seller/buyer mutation
        # gets 404 and never changes B's order.
        for action in ('accept', 'ready', 'reject', 'cancel'):
            response = seller_a.post(
                reverse('seller_order_action', args=[order_b.id, action]),
                {'reason': 'cross-seller attempt'},
            )
            self.assertEqual(response.status_code, 404, action)
        self.assertEqual(
            seller_a.get(f'/orders/{order_b.id}/').status_code, 404
        )
        self.assertEqual(
            seller_a.post(
                f'/orders/{order_b.id}/cancel/', {'reason': 'cross attempt'}
            ).status_code,
            404,
        )
        self.assertEqual(
            seller_a.post(f'/orders/{order_b.id}/received/').status_code, 404
        )
        order_b.refresh_from_db()
        self.assertEqual(order_b.order_status, 'awaiting_seller')
        self.assertEqual(order_b.payment_status, 'paid')

        # Seller A's own report/wallet/orders pages ignore seller_id in query,
        # header or POST body and never leak Seller B's order/buyer/store.
        tamper = (
            f'?seller_id={self.other_seller.id}'
            '&buyer_id=' + str(other_buyer.id) + '&store_id=' + str(self.other_store.id)
        )
        for action in ('/sell/wallet/', '/sell/orders/'):
            response = seller_a.get(
                action + tamper,
                HTTP_X_SELLER_ID=str(self.other_seller.id),
                HTTP_X_BUYER_ID=str(other_buyer.id),
            )
            self.assertEqual(response.status_code, 200)
            body = response.content.decode()
            self.assertIn(order_a.order_number, body, action)
            self.assertNotIn(order_b.order_number, body, action)
            self.assertNotIn(other_buyer.display_name, body, action)
            self.assertNotIn(other_buyer.phone, body, action)
            self.assertNotIn(self.other_store.name, body, action)
            self.assertNotIn(self.other_seller.display_name, body, action)
        wallet_a_page = seller_a.get('/sell/wallet/' + tamper).content.decode()
        wallet_a = get_wallet(self.seller.id)
        self.assertGreater(wallet_a['available'], 0)
        self.assertIn(format_toman(wallet_a['available']), wallet_a_page)
        self.assertNotIn(order_b.order_number, wallet_a_page)
        self.assertNotIn(other_buyer.phone, wallet_a_page)

        # Unknown IDs on admin actions are plain 404 even for a real admin;
        # missing CSRF is 403 and writes/changes nothing.
        self.assertEqual(
            admin.post('/manage/payments/999999/reconcile/', {}).status_code, 404
        )
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        before_orders = Order.objects.count()
        for url, data in (
            (reverse('admin_payment_reconcile', args=[payment_b.id]), {}),
            (reverse('admin_order_cancel', args=[order_b.id]), {'reason': 'x'}),
            (reverse('admin_payout_details_approve', args=[self.other_seller.id]),
             {'reason': 'x'}),
            (reverse('demo_set_scenario'), {'scenario': 'S2'}),
            (reverse('demo_reset'),
             {'confirmation': 'RESET-DEMO', 'reason': 'x'}),
        ):
            self.assertEqual(csrf.post(url, data).status_code, 403, url)
        order_b.refresh_from_db()
        self.assertEqual(order_b.order_status, 'awaiting_seller')
        self.assertEqual(Order.objects.count(), before_orders)
        self.assertEqual(get_demo_setting('default_scenario'), before_scenario)
        self.assertFalse(AuditLog.objects.filter(action='demo.reset').exists())
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        self.assertTrue(wallet_matches_ledger(self.other_seller.id))
