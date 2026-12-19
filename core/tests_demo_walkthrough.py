"""Phase 9 step 8: automated PRD 12.7 demo walk-through.

Runs the main demo script end to end against the real seeded database, real
HTTP views/services and the mock gateway's own pay page: OTP login through the
Dev Inbox -> approve pending seller -> cart/checkout -> S1 payment -> seller
fulfilment -> buyer receipt -> wallet/reports -> payout details + approval +
payout request + mark paid -> forged callback -> Audit Log -> one-click reset.
The only test-supplied values are obviously fake identity/IBAN strings; no
money row, ledger entry, wallet balance or audit event is hand-written.
"""
import os
import re
from io import StringIO
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from cart.services import cart_summary
from catalog.models import Category, SellerProfile
from core.models import AuditLog, Product, User
from core.persian import format_toman
from core.settings_reader import get_demo_setting, get_system_setting
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from orders.models import Order
from payments.tests_callback import NO_CARD_MARKERS
from wallet.crypto import KEY_ENV
from wallet.models import PayoutRequest
from wallet.services import (
    DETAILS_APPROVED,
    DETAILS_PENDING,
    STATUS_PAID,
    STATUS_REQUESTED,
    get_wallet,
    mask_iban,
    mask_national_id,
)
from wallet.support import valid_iban

ADMIN_PHONE = '09000000000'
SELLER_PHONE = '09000000011'
PENDING_SELLER_PHONE = '09000000013'
BUYER_PHONE = '09000000001'
FAKE_NATIONAL_ID = '0012345678'
FAKE_LEGAL_NAME = 'فروشنده نمایشی آزمون'
FAKE_REASON = 'بررسی مدارک نمایشی توسط مدیر'


def path_of(location):
    parsed = urlsplit(str(location))
    path = parsed.path or '/'
    return f'{path}?{parsed.query}' if parsed.query else path


@override_settings(PAYMENT_MODE='mock')
class Prd127DemoWalkthroughTests(TestCase):
    def setUp(self):
        self._old_key = os.environ.get(KEY_ENV)
        os.environ[KEY_ENV] = Fernet.generate_key().decode('ascii')
        call_command('seed_demo', stdout=StringIO())

    def tearDown(self):
        if self._old_key is None:
            os.environ.pop(KEY_ENV, None)
        else:
            os.environ[KEY_ENV] = self._old_key

    def login_via_dev_inbox(self, phone):
        client = Client()
        response = client.post(
            '/accounts/otp/request/', {'phone': phone}, REMOTE_ADDR='127.0.0.1'
        )
        self.assertEqual(response.status_code, 200)
        inbox = client.get('/dev/inbox/')
        self.assertEqual(inbox.status_code, 200)
        match = re.search(
            rf'<tr><td>\d+</td><td>{re.escape(phone)}</td><td>(\d{{6}})</td>',
            inbox.content.decode(),
        )
        self.assertIsNotNone(match, 'requested OTP must appear in Dev Inbox')
        code = match.group(1)
        verify = client.post(
            '/accounts/otp/verify/',
            {'phone': phone, 'code': code},
            REMOTE_ADDR='127.0.0.1',
        )
        self.assertEqual(verify.status_code, 302)
        return client

    def test_prd_12_7_full_demo_walkthrough_real_services_and_reset(self):
        admin = self.login_via_dev_inbox(ADMIN_PHONE)
        seller = self.login_via_dev_inbox(SELLER_PHONE)
        buyer = self.login_via_dev_inbox(BUYER_PHONE)
        seller_user = User.objects.get(phone=SELLER_PHONE)
        buyer_user = User.objects.get(phone=BUYER_PHONE)
        seed_wallet = get_wallet(seller_user.id)
        self.assertGreater(seed_wallet['available'], 500_000)

        # 1. Seller sees store/products; admin approves pending seller 0013.
        products_page = seller.get('/sell/products/')
        self.assertEqual(products_page.status_code, 200)
        self.assertIn('Glow Room', products_page.content.decode())
        self.assertIn('کرم مرطوب‌کننده گلاب', products_page.content.decode())
        pending = User.objects.get(phone=PENDING_SELLER_PHONE)
        approve = admin.post(
            reverse('admin_seller_application_review', args=[pending.id]),
            {'action': 'approve', 'reason': FAKE_REASON},
        )
        self.assertEqual(approve.status_code, 302)
        profile = SellerProfile.objects.get(user_id=pending.id)
        self.assertEqual(profile.review_status, 'approved')

        # 2. Buyer browses, adds to cart, sees the price breakdown.
        home = buyer.get('/')
        self.assertEqual(home.status_code, 200)
        self.assertIn('کرم مرطوب‌کننده گلاب', home.content.decode())
        product = Product.objects.get(name='کرم مرطوب‌کننده گلاب')
        add = buyer.post(
            reverse('cart_add'), {'product_id': product.id, 'qty': '1'}
        )
        self.assertEqual(add.status_code, 302)
        cart_page = buyer.get(reverse('cart_detail'))
        self.assertEqual(cart_page.status_code, 200)
        self.assertIn(product.name, cart_page.content.decode())

        checkout_page = buyer.get(reverse('checkout'))
        self.assertEqual(checkout_page.status_code, 200)
        checkout_html = checkout_page.content.decode()
        self.assertIn(product.name, checkout_html)
        self.assertIn(format_toman(product.price), checkout_html)
        match = re.search(
            r'name="idempotency_key" value="([^"]+)"', checkout_html
        )
        self.assertIsNotNone(match)
        summary = cart_summary(buyer_user.id)
        start = buyer.post(
            reverse('checkout_start'),
            {
                'idempotency_key': match.group(1),
                'displayed_subtotal': str(summary['subtotal_p']),
                'displayed_amount': str(summary['amount_a']),
                'delivery_note': 'نشانی تحویل آزمایشی خوابگاه',
            },
        )
        self.assertEqual(start.status_code, 302)
        order = Order.objects.filter(buyer_id=buyer_user.id).latest('id')
        payment = order.payments.latest('id')

        # 3. Pay S1 on the mock gateway page (no card fields) and verify.
        pay_path = path_of(start['Location'])
        self.assertEqual(
            pay_path,
            reverse('mock_gateway_pay', kwargs={'authority': payment.authority}),
        )
        pay_page = buyer.get(pay_path)
        self.assertEqual(pay_page.status_code, 200)
        pay_html = pay_page.content.decode()
        scanned = re.sub(
            r'<input[^>]*name="csrfmiddlewaretoken"[^>]*>', '', pay_html
        ).lower()
        for marker in NO_CARD_MARKERS:
            self.assertNotIn(marker, scanned)
        self.assertNotIn('شماره کارت', pay_html)
        paid = buyer.post(pay_path, {'scenario': 'S1'})
        self.assertEqual(paid.status_code, 302)
        callback = buyer.get(path_of(paid['Location']))
        self.assertEqual(callback.status_code, 200)
        self.assertContains(callback, 'پرداخت با موفقیت انجام شد.')

        order.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        wallet_after_pay = get_wallet(seller_user.id)
        self.assertEqual(wallet_after_pay['pending'], order.seller_net_s)
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(seller_user.id))
        dashboard = admin.get('/manage/reports/')
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn('داشبورد مالی', dashboard.content.decode())

        # 4. Seller accepts, marks ready; buyer sees delivery instructions and
        # taps Received; wallet becomes available and dashboard shows fees.
        seller_orders = seller.get('/sell/orders/')
        self.assertEqual(seller_orders.status_code, 200)
        self.assertIn(order.order_number, seller_orders.content.decode())
        for action in ('accept', 'ready'):
            response = seller.post(
                reverse('seller_order_action', args=[order.id, action])
            )
            self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'ready_for_handover')

        detail = buyer.get(f'/orders/{order.id}/')
        self.assertEqual(detail.status_code, 200)
        self.assertIn(
            'تحویل در ورودی خوابگاه نمایشی ۱.', detail.content.decode()
        )
        received = buyer.post(f'/orders/{order.id}/received/')
        self.assertEqual(received.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(order.settlement_status, 'credited')

        wallet_after_complete = get_wallet(seller_user.id)
        self.assertEqual(wallet_after_complete['pending'], 0)
        self.assertEqual(
            wallet_after_complete['available'],
            seed_wallet['available'] + order.seller_net_s,
        )
        self.assertTrue(wallet_matches_ledger(seller_user.id))
        dashboard_after = admin.get('/manage/reports/')
        self.assertEqual(dashboard_after.status_code, 200)
        dashboard_html = dashboard_after.content.decode()
        for label in ('داشبورد مالی', 'درآمد خالص', seller_user.display_name):
            self.assertIn(label, dashboard_html)

        # 5. Payout: attempt before details is refused; submit fake identity
        # and IBAN; admin approves masked details; seller requests; admin
        # marks paid (simulated); seller sees the reference.
        early = seller.post(reverse('wallet_request_payout'), {'amount': '600000'})
        self.assertEqual(early.status_code, 302)
        self.assertFalse(PayoutRequest.objects.filter(seller_id=seller_user.id).exists())

        fake_iban = valid_iban('0011223344556677889900')
        submit = seller.post(
            reverse('wallet_payout_details'),
            {
                'legal_name': FAKE_LEGAL_NAME,
                'national_id': FAKE_NATIONAL_ID,
                'iban': fake_iban,
            },
        )
        self.assertEqual(submit.status_code, 302)
        profile = SellerProfile.objects.get(user_id=seller_user.id)
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        self.assertEqual(profile.iban_masked, mask_iban(fake_iban))
        wallet_html = seller.get(reverse('seller_wallet')).content.decode()
        self.assertIn(mask_iban(fake_iban), wallet_html)
        self.assertIn(mask_national_id(FAKE_NATIONAL_ID), wallet_html)
        self.assertNotIn(fake_iban, wallet_html)
        self.assertNotIn(FAKE_NATIONAL_ID, wallet_html)

        admin_queue = admin.get(reverse('admin_payouts'))
        self.assertEqual(admin_queue.status_code, 200)
        queue_html = admin_queue.content.decode()
        self.assertIn(mask_iban(fake_iban), queue_html)
        self.assertNotIn(fake_iban, queue_html)
        self.assertNotIn(FAKE_NATIONAL_ID, queue_html)
        approve_details = admin.post(
            reverse('admin_payout_details_approve', args=[seller_user.id]),
            {'reason': FAKE_REASON},
        )
        self.assertEqual(approve_details.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, DETAILS_APPROVED)

        payout_request = seller.post(
            reverse('wallet_request_payout'), {'amount': '600000'}
        )
        self.assertEqual(payout_request.status_code, 302)
        payout = PayoutRequest.objects.get(seller_id=seller_user.id)
        self.assertEqual(payout.status, STATUS_REQUESTED)
        self.assertTrue(payout.payout_ref.startswith('PO-'))
        wallet_hold = get_wallet(seller_user.id)
        self.assertEqual(wallet_hold['payout_hold'], 600_000)
        self.assertEqual(
            wallet_hold['available'],
            seed_wallet['available'] + order.seller_net_s - 600_000,
        )
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(seller_user.id))

        queue_html = admin.get(reverse('admin_payouts')).content.decode()
        for expected in (
            seller_user.display_name,
            payout.payout_ref,
            format_toman(600_000),
            'Mark as paid (simulated)',
        ):
            self.assertIn(expected, queue_html)
        mark_paid = admin.post(
            reverse('admin_payout_mark_paid', args=[payout.id]), {}
        )
        self.assertEqual(mark_paid.status_code, 302)
        payout.refresh_from_db()
        self.assertEqual(payout.status, STATUS_PAID)
        self.assertEqual(payout.bank_reference, f'DEMO-{payout.id}')

        final_wallet = seller.get(reverse('seller_wallet')).content.decode()
        for expected in (
            order.order_number,
            format_toman(order.seller_net_s),
            payout.payout_ref,
            f'DEMO-{payout.id}',
            mask_iban(fake_iban),
        ):
            self.assertIn(expected, final_wallet)
        self.assertNotIn(fake_iban, final_wallet)
        self.assertNotIn(FAKE_NATIONAL_ID, final_wallet)
        wallet_after_payout = get_wallet(seller_user.id)
        self.assertEqual(wallet_after_payout['payout_hold'], 0)
        self.assertEqual(wallet_after_payout['lifetime_paid_out'], 600_000)
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(seller_user.id))

        # 8. Forged callback from Demo Controls: rejected, security event,
        # no money movement.
        from ledger.models import LedgerTransaction

        ledger_tx_before = LedgerTransaction.objects.count()
        forged = admin.post(reverse('demo_forged_callback'), follow=True)
        self.assertEqual(forged.status_code, 200)
        self.assertTrue(
            AuditLog.objects.filter(action='security.forged_callback').exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(action='demo.forged_callback').exists()
        )
        self.assertEqual(LedgerTransaction.objects.count(), ledger_tx_before)

        # 12. Reports and Audit Log are readable by the admin.
        audit_page = admin.get('/manage/audit/')
        self.assertEqual(audit_page.status_code, 200)
        self.assertIn('payout.paid', audit_page.content.decode())
        for action in (
            'payment.paid',
            'payout_details.submitted',
            'payout_details.approved',
            'payout.requested',
            'payout.paid',
        ):
            self.assertTrue(AuditLog.objects.filter(action=action).exists(), action)
        from ledger.models import LedgerTransaction

        self.assertTrue(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_type='order', ref_id=order.id
            ).exists()
        )

        # Reset demo data returns exactly the fresh seed state and keeps the
        # recreated admin logged in on the recreated account.
        self.assertGreater(Order.objects.count(), 1)
        self.assertEqual(PayoutRequest.objects.count(), 1)
        reset = admin.post(
            reverse('demo_reset'),
            {'confirmation': 'RESET-DEMO', 'reason': 'پایان آزمون مسیر نمایش'},
            follow=True,
        )
        self.assertEqual(reset.status_code, 200)
        self.assertContains(reset, 'داده‌های نمایشی بازنشانی')
        self.assertEqual(User.objects.count(), 8)
        self.assertEqual(Category.objects.count(), 4)
        self.assertEqual(Product.objects.count(), 8)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(PayoutRequest.objects.count(), 0)
        pending_profile = SellerProfile.objects.get(
            user__phone=PENDING_SELLER_PHONE
        )
        self.assertEqual(pending_profile.review_status, 'pending_review')
        self.assertTrue(Product.objects.filter(stock_on_hand=1, is_active=True).exists())
        self.assertTrue(Product.objects.filter(stock_on_hand=0, is_active=True).exists())
        self.assertTrue(Product.objects.filter(is_active=False).exists())
        reset_seller = User.objects.get(phone=SELLER_PHONE)
        reset_wallet = get_wallet(reset_seller.id)
        self.assertGreater(reset_wallet['available'], 500_000)
        self.assertEqual(reset_wallet['pending'], 0)
        self.assertEqual(reset_wallet['payout_hold'], 0)
        self.assertEqual(get_system_setting('commission_bps'), 500)
        self.assertEqual(get_demo_setting('default_scenario'), 'S1')
        self.assertEqual(get_demo_setting('mock_refund_mode'), 'success')
        reset_audit = AuditLog.objects.get(action='demo.reset')
        self.assertEqual(reset_audit.reason, 'پایان آزمون مسیر نمایش')
        self.assertEqual(
            reset_audit.actor_user_id, User.objects.get(phone=ADMIN_PHONE).id
        )
        self.assertGreater(reset_audit.before_state['counts']['shop_order'], 1)
        self.assertEqual(reset_audit.after_state['counts']['app_user'], 8)
        self.assertEqual(reset_audit.after_state['counts']['product'], 8)
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(
            all(wallet_matches_ledger(user.id) for user in User.objects.all())
        )
        self.assertEqual(admin.get(reverse('demo_controls')).status_code, 200)
