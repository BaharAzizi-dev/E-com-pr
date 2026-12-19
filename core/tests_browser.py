"""Phase 10 step 2: real-browser (Playwright) checks for the demo.

These tests start Django's real live HTTP server on the test database, seed it
through ``manage.py seed_demo`` and drive the actual pages in an installed
Chrome/Edge with Playwright: OTP login through the Dev Inbox, catalog/cart/
checkout, the mock gateway's S1 and S5 scenarios, seller fulfilment, buyer
receipt, wallet/payout details and admin approval/mark-paid, reports, the
forged-callback control, phone-width responsiveness and keyboard operation.

The browser is the locally installed Google Chrome (or Microsoft Edge as a
fallback); no Playwright-downloaded browser is required. When Playwright or a
supported installed browser is unavailable the browser tests skip rather than
fake a result. Test identities/IBANs are obviously fake; no real secret,
national ID or IBAN is used or printed.
"""
import os
import re
import shutil
import unittest
from datetime import timedelta
from io import StringIO

from cryptography.fernet import Fernet
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.db import connection, transaction
from django.test import override_settings
from django.utils import timezone

from catalog.models import SellerProfile
from core.demo_reset import (
    DELETE_ORDER,
    _append_only_triggers_temporarily_disabled,
    _restore_system_settings,
)
from core.models import AuditLog, Product, User
from ledger.models import LedgerTransaction
from orders.models import Order, Payment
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

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - optional dependency path
    sync_playwright = None

ADMIN_PHONE = '09000000000'
SELLER_PHONE = '09000000011'
PENDING_SELLER_PHONE = '09000000013'
BUYER_PHONE = '09000000001'
FAKE_NATIONAL_ID = '0012345678'
FAKE_LEGAL_NAME = 'Demo Browser Seller'
FAKE_IBAN = valid_iban('0011223344556677889900')
FAKE_REASON = 'browser fixture check reason'
FAKE_DELIVERY_NOTE = 'browser fixture delivery note'


def _browser_executable():
    """Return an installed Chromium-based executable path, or None."""
    candidates = []
    for env_name in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        root = os.environ.get(env_name)
        if not root:
            continue
        candidates.extend(
            [
                os.path.join(root, 'Google', 'Chrome', 'Application', 'chrome.exe'),
                os.path.join(root, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
                os.path.join(root, 'Chromium', 'Application', 'chrome.exe'),
            ]
        )
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return shutil.which('chrome') or shutil.which('msedge')


@unittest.skipUnless(
    sync_playwright is not None and _browser_executable(),
    'real-browser Playwright checks need playwright and installed Chrome/Edge',
)
@override_settings(PAYMENT_MODE='mock')
class RealBrowserDemoTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Playwright's sync API keeps an asyncio loop alive in this thread;
        # allow ordinary synchronous ORM asserts alongside it in this test
        # process only.
        cls._old_async_unsafe = os.environ.get('DJANGO_ALLOW_ASYNC_UNSAFE')
        os.environ['DJANGO_ALLOW_ASYNC_UNSAFE'] = 'true'
        cls._playwright_cm = sync_playwright()
        cls._playwright = cls._playwright_cm.__enter__()
        cls._browser = cls._playwright.chromium.launch(
            executable_path=_browser_executable(), headless=True
        )

    @classmethod
    def tearDownClass(cls):
        try:
            cls._browser.close()
        finally:
            cls._playwright_cm.__exit__(None, None, None)
            if cls._old_async_unsafe is None:
                os.environ.pop('DJANGO_ALLOW_ASYNC_UNSAFE', None)
            else:
                os.environ['DJANGO_ALLOW_ASYNC_UNSAFE'] = cls._old_async_unsafe
            super().tearDownClass()

    def setUp(self):
        self._old_key = os.environ.get(KEY_ENV)
        os.environ[KEY_ENV] = Fernet.generate_key().decode('ascii')
        call_command('seed_demo', stdout=StringIO())

    def tearDown(self):
        try:
            self._clear_domain_data()
        finally:
            if self._old_key is None:
                os.environ.pop(KEY_ENV, None)
            else:
                os.environ[KEY_ENV] = self._old_key

    def _clear_domain_data(self):
        # Unmanaged tables are ignored by Django's TransactionTestCase flush.
        # Clear only the domain rows we seeded and restore the migration's
        # default system settings; append-only triggers are disabled only in
        # this test cleanup transaction and re-enabled immediately.
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute('SET CONSTRAINTS ALL IMMEDIATE')
            with (
                _append_only_triggers_temporarily_disabled(),
                connection.cursor() as cur,
            ):
                for table in DELETE_ORDER:
                    qualified = '.'.join(f'"{part}"' for part in table.split('.'))
                    cur.execute(f'DELETE FROM {qualified}')
            _restore_system_settings()

    def _context(self, *, viewport=None):
        context = self._browser.new_context(viewport=viewport)
        context.set_default_timeout(15000)
        self.addCleanup(context.close)
        return context

    def _login(self, page, phone):
        page.goto(self.live_server_url + '/accounts/otp/request/')
        page.fill('#id_phone', phone)
        with page.expect_navigation():
            page.click('button[type=submit]')
        inbox = page.request.get(self.live_server_url + '/dev/inbox/')
        self.assertEqual(inbox.status, 200)
        match = re.search(
            rf'<tr><td>\d+</td><td>{re.escape(phone)}</td><td>(\d{{6}})</td>',
            inbox.text(),
        )
        self.assertIsNotNone(match, 'requested OTP must appear in the Dev Inbox')
        page.goto(self.live_server_url + f'/accounts/otp/verify/?phone={phone}')
        page.fill('#id_code', match.group(1))
        with page.expect_navigation():
            page.click('button[type=submit]')
        self.assertTrue(page.url.rstrip('/') == self.live_server_url.rstrip('/'))

    def _submit_and_wait(self, page, locator):
        with page.expect_navigation():
            locator.click()

    def test_prd_12_7_core_demo_flow_in_real_browser(self):
        seller_context = self._context()
        admin_context = self._context()
        buyer_context = self._context()
        seller = seller_context.new_page()
        admin = admin_context.new_page()
        buyer = buyer_context.new_page()

        # 1. OTP logins through the real pages and Dev Inbox; seller sees the
        # store/products and admin approves pending seller 0013.
        self._login(seller, SELLER_PHONE)
        self._login(admin, ADMIN_PHONE)
        self._login(buyer, BUYER_PHONE)
        seller.goto(self.live_server_url + '/sell/products/')
        self.assertIn('Glow Room', seller.content())
        pending = User.objects.get(phone=PENDING_SELLER_PHONE)
        admin.goto(self.live_server_url + '/manage/seller-applications/')
        review_form = admin.locator(
            f'form[action="/manage/seller-applications/{pending.id}/review/"]'
        )
        review_form.locator('input[name="reason"]').fill(FAKE_REASON)
        self._submit_and_wait(admin, review_form.locator('button[value="approve"]'))
        self.assertEqual(
            SellerProfile.objects.get(user_id=pending.id).review_status, 'approved'
        )

        # 2. Buyer browses, adds to cart and sees the price breakdown.
        buyer.goto(self.live_server_url + '/')
        self.assertEqual(buyer.locator('html').get_attribute('dir'), 'rtl')
        self.assertEqual(buyer.locator('html').get_attribute('lang'), 'fa')
        product = Product.objects.filter(
            is_active=True, stock_on_hand__gte=1
        ).order_by('id').first()
        self.assertIsNotNone(product)
        buyer.goto(self.live_server_url + f'/products/{product.id}/')
        self._submit_and_wait(buyer, buyer.locator('form[action="/cart/items/add/"] button[type=submit]'))
        self.assertIn('/cart/', buyer.url)
        self.assertIn(product.name, buyer.content())
        self._submit_and_wait(buyer, buyer.locator('a[href="/checkout/"]'))
        self.assertIn('/checkout/', buyer.url)
        self.assertIn(product.name, buyer.content())

        # 3. Pay S1 on the mock gateway page and land on the verified callback.
        buyer.fill('#delivery_note', FAKE_DELIVERY_NOTE)
        self._submit_and_wait(buyer, buyer.locator('#pay-btn'))
        self.assertIn('/mock-gateway/pay/', buyer.url)
        self.assertEqual(buyer.locator('input[type="password"]').count(), 0)
        self.assertNotIn('cvv', buyer.content().lower().replace('csrfmiddlewaretoken', ''))
        self._submit_and_wait(
            buyer, buyer.locator('button[name="scenario"][value="S1"]').last
        )
        self.assertIn('/payment/callback/', buyer.url)
        buyer_user = User.objects.get(phone=BUYER_PHONE)
        seller_user = User.objects.get(phone=SELLER_PHONE)
        order = Order.objects.filter(buyer_id=buyer_user.id).latest('id')
        payment = order.payments.latest('id')
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(order.order_status, 'awaiting_seller')
        wallet_after_pay = get_wallet(seller_user.id)
        self.assertEqual(wallet_after_pay['pending'], order.seller_net_s)

        # 4. Seller accepts and marks ready; buyer sees delivery info and taps
        # Received; wallet becomes available.
        seller.goto(self.live_server_url + '/sell/orders/')
        self.assertIn(order.order_number, seller.content())
        self._submit_and_wait(
            seller, seller.locator(f'form[action="/sell/orders/{order.id}/accept/"] button')
        )
        seller.goto(self.live_server_url + '/sell/orders/')
        self._submit_and_wait(
            seller, seller.locator(f'form[action="/sell/orders/{order.id}/ready/"] button')
        )
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'ready_for_handover')
        buyer.goto(self.live_server_url + f'/orders/{order.id}/')
        self.assertIn(FAKE_DELIVERY_NOTE, buyer.content())
        self._submit_and_wait(
            buyer, buyer.locator(f'form[action="/orders/{order.id}/received/"] button')
        )
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(order.settlement_status, 'credited')
        wallet_after_complete = get_wallet(seller_user.id)
        self.assertEqual(wallet_after_complete['pending'], 0)
        self.assertGreater(wallet_after_complete['available'], 0)

        # 5. Payout: seller submits fake identity/IBAN, admin approves details,
        # seller requests payout, admin marks paid (simulated), seller sees ref.
        seller.goto(self.live_server_url + '/sell/wallet/')
        seller.fill('#legal_name', FAKE_LEGAL_NAME)
        seller.fill('#national_id', FAKE_NATIONAL_ID)
        seller.fill('#iban', FAKE_IBAN)
        self._submit_and_wait(
            seller, seller.locator('form[action="/sell/wallet/payout-details/"] button')
        )
        profile = SellerProfile.objects.get(user_id=seller_user.id)
        self.assertEqual(profile.payout_details_status, DETAILS_PENDING)
        wallet_html = seller.content()
        self.assertIn(mask_iban(FAKE_IBAN), wallet_html)
        self.assertIn(mask_national_id(FAKE_NATIONAL_ID), wallet_html)
        self.assertNotIn(FAKE_IBAN, wallet_html)
        self.assertNotIn(FAKE_NATIONAL_ID, wallet_html)

        admin.goto(self.live_server_url + '/manage/payouts/')
        details_form = admin.locator(
            f'form[action="/manage/payouts/details/{seller_user.id}/approve/"]'
        )
        details_form.locator('input[name="reason"]').fill(FAKE_REASON)
        self._submit_and_wait(admin, details_form.locator('button[type=submit]'))
        self.assertEqual(
            SellerProfile.objects.get(user_id=seller_user.id).payout_details_status,
            DETAILS_APPROVED,
        )

        seller.goto(self.live_server_url + '/sell/wallet/')
        seller.fill('#amount', '600000')
        self._submit_and_wait(
            seller, seller.locator('form[action="/sell/wallet/payouts/request/"] button')
        )
        payout = PayoutRequest.objects.get(seller_id=seller_user.id)
        self.assertEqual(payout.status, STATUS_REQUESTED)
        self.assertTrue(payout.payout_ref.startswith('PO-'))
        self.assertEqual(get_wallet(seller_user.id)['payout_hold'], 600_000)

        admin.goto(self.live_server_url + '/manage/payouts/')
        paid_form = admin.locator(
            f'form[action="/manage/payouts/{payout.id}/mark-paid/"]'
        )
        self._submit_and_wait(admin, paid_form.locator('button[type=submit]'))
        payout.refresh_from_db()
        self.assertEqual(payout.status, STATUS_PAID)
        self.assertEqual(payout.bank_reference, f'DEMO-{payout.id}')
        seller.goto(self.live_server_url + '/sell/wallet/')
        final_wallet = seller.content()
        self.assertIn(payout.payout_ref, final_wallet)
        self.assertIn(f'DEMO-{payout.id}', final_wallet)
        self.assertIn(mask_iban(FAKE_IBAN), final_wallet)
        self.assertNotIn(FAKE_IBAN, final_wallet)
        self.assertNotIn(FAKE_NATIONAL_ID, final_wallet)

        # 12. Reports and Audit Log load for the admin; forged callback from
        # Demo Controls is rejected with a security event and no ledger change.
        admin.goto(self.live_server_url + '/manage/reports/')
        self.assertGreaterEqual(admin.locator('table').count(), 2)
        self.assertIn(seller_user.display_name, admin.content())
        admin.goto(self.live_server_url + '/manage/audit/')
        self.assertIn('payout.paid', admin.content())
        ledger_before = LedgerTransaction.objects.count()
        admin.goto(self.live_server_url + '/demo/controls/')
        self._submit_and_wait(
            admin,
            admin.locator('form[action="/demo/controls/forged-callback/"] button'),
        )
        self.assertTrue(AuditLog.objects.filter(action='security.forged_callback').exists())
        self.assertEqual(LedgerTransaction.objects.count(), ledger_before)

    def test_s5_lost_callback_run_jobs_now_and_s6_duplicate_callback(self):
        buyer_context = self._context()
        admin_context = self._context()
        buyer = buyer_context.new_page()
        admin = admin_context.new_page()
        self._login(buyer, BUYER_PHONE)
        self._login(admin, ADMIN_PHONE)
        buyer_user = User.objects.get(phone=BUYER_PHONE)
        products = list(
            Product.objects.filter(is_active=True, stock_on_hand__gte=1).order_by('id')[:2]
        )
        self.assertEqual(len(products), 2)

        def start_checkout(product):
            buyer.goto(self.live_server_url + f'/products/{product.id}/')
            self._submit_and_wait(
                buyer,
                buyer.locator('form[action="/cart/items/add/"] button[type=submit]'),
            )
            self._submit_and_wait(buyer, buyer.locator('a[href="/checkout/"]'))
            self._submit_and_wait(buyer, buyer.locator('#pay-btn'))
            self.assertIn('/mock-gateway/pay/', buyer.url)

        # S5: gateway marks paid but no callback reaches the shop.
        start_checkout(products[0])
        self._submit_and_wait(
            buyer, buyer.locator('button[name="scenario"][value="S5"]').last
        )
        order = Order.objects.filter(buyer_id=buyer_user.id).latest('id')
        payment = order.payments.latest('id')
        self.assertEqual(payment.status, 'initiated')
        self.assertEqual(order.order_status, 'pending_payment')
        # Simulate the 5-minute reconciliation threshold elapsing, then use
        # the real "Run jobs now" button on Demo Controls.
        Payment.objects.filter(pk=payment.id).update(
            created_at=timezone.now() - timedelta(minutes=6)
        )
        admin.goto(self.live_server_url + '/demo/controls/')
        self._submit_and_wait(
            admin,
            admin.locator('form[action="/demo/controls/run-jobs/"] button'),
        )
        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payment_paid', ref_type='order', ref_id=order.id
            ).count(),
            1,
        )

        # S6: duplicate callback is processed once and credits once.
        start_checkout(products[1])
        self._submit_and_wait(
            buyer, buyer.locator('button[name="scenario"][value="S6"]').last
        )
        self.assertIn('/payment/callback/', buyer.url)
        dup_order = Order.objects.filter(buyer_id=buyer_user.id).latest('id')
        self.assertNotEqual(dup_order.id, order.id)
        self.assertEqual(dup_order.payments.filter(status='paid').count(), 1)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payment_paid',
                ref_type='order',
                ref_id=dup_order.id,
            ).count(),
            1,
        )

    def test_phone_width_layouts_have_no_page_horizontal_overflow(self):
        viewport = {'width': 390, 'height': 844}
        buyer_context = self._context(viewport=viewport)
        seller_context = self._context(viewport=viewport)
        admin_context = self._context(viewport=viewport)
        buyer = buyer_context.new_page()
        seller = seller_context.new_page()
        admin = admin_context.new_page()
        self._login(buyer, BUYER_PHONE)
        self._login(seller, SELLER_PHONE)
        self._login(admin, ADMIN_PHONE)

        product = Product.objects.filter(
            is_active=True, stock_on_hand__gte=1
        ).order_by('id').first()
        buyer.goto(self.live_server_url + f'/products/{product.id}/')
        self._submit_and_wait(buyer, buyer.locator('form[action="/cart/items/add/"] button[type=submit]'))

        pages = [
            (buyer, '/'),
            (buyer, f'/products/{product.id}/'),
            (buyer, '/cart/'),
            (buyer, '/checkout/'),
            (buyer, '/orders/'),
            (seller, '/sell/products/'),
            (seller, '/sell/orders/'),
            (seller, '/sell/wallet/'),
            (admin, '/manage/orders/'),
            (admin, '/manage/payouts/'),
            (admin, '/manage/refunds/'),
            (admin, '/manage/reports/'),
            (admin, '/manage/audit/'),
            (admin, '/demo/controls/'),
            (admin, '/dev/inbox/'),
            (admin, '/mock-gateway/'),
        ]
        for page, path in pages:
            response = page.goto(self.live_server_url + path)
            self.assertIsNotNone(response)
            self.assertLess(response.status, 400, f'{path} returned {response.status}')
            metrics = page.evaluate(
                """() => ({
                    docScroll: document.documentElement.scrollWidth,
                    bodyScroll: document.body.scrollWidth,
                    inner: window.innerWidth,
                    dir: getComputedStyle(document.documentElement).direction,
                    viewport: document.querySelector('meta[name="viewport"]')?.content || ''
                })"""
            )
            self.assertEqual(metrics['dir'], 'rtl', path)
            self.assertIn('width=device-width', metrics['viewport'], path)
            self.assertLessEqual(
                metrics['docScroll'],
                metrics['inner'] + 1,
                f'horizontal overflow on {path}: {metrics}',
            )
            self.assertLessEqual(
                metrics['bodyScroll'],
                metrics['inner'] + 1,
                f'body horizontal overflow on {path}: {metrics}',
            )

    def test_keyboard_only_login_and_focus_visibility(self):
        context = self._context(viewport={'width': 1280, 'height': 800})
        page = context.new_page()
        page.goto(self.live_server_url + '/accounts/otp/request/')

        # The first Tab reaches the skip link; Enter moves focus to <main>.
        page.keyboard.press('Tab')
        self.assertEqual(
            page.evaluate("() => document.activeElement.className"), 'skip-link'
        )
        page.keyboard.press('Enter')
        self.assertEqual(
            page.evaluate("() => document.activeElement.id"), 'main-content'
        )

        # Reach the phone input using only Tab, type and submit with Enter.
        for _ in range(40):
            if page.evaluate("() => document.activeElement.id") == 'id_phone':
                break
            page.keyboard.press('Tab')
        self.assertEqual(page.evaluate("() => document.activeElement.id"), 'id_phone')
        outline = page.evaluate(
            "() => getComputedStyle(document.activeElement).outlineStyle"
        )
        self.assertNotEqual(outline, 'none')
        page.keyboard.type(BUYER_PHONE)
        with page.expect_navigation():
            page.keyboard.press('Enter')

        inbox = page.request.get(self.live_server_url + '/dev/inbox/')
        match = re.search(
            rf'<tr><td>\d+</td><td>{re.escape(BUYER_PHONE)}</td><td>(\d{{6}})</td>',
            inbox.text(),
        )
        self.assertIsNotNone(match)
        page.goto(self.live_server_url + f'/accounts/otp/verify/?phone={BUYER_PHONE}')
        for _ in range(20):
            if page.evaluate("() => document.activeElement.id") == 'id_code':
                break
            page.keyboard.press('Tab')
        self.assertEqual(page.evaluate("() => document.activeElement.id"), 'id_code')
        page.keyboard.type(match.group(1))
        with page.expect_navigation():
            page.keyboard.press('Enter')
        self.assertTrue(page.url.rstrip('/') == self.live_server_url.rstrip('/'))

        # Every interactive control on the main demo pages has an accessible
        # name, no positive tabindex, and controls receive visible focus.
        pages = [
            (page, '/'),
            (page, '/cart/'),
            (page, '/orders/'),
        ]
        seller_context = self._context(viewport={'width': 1280, 'height': 800})
        seller = seller_context.new_page()
        admin_context = self._context(viewport={'width': 1280, 'height': 800})
        admin = admin_context.new_page()
        self._login(seller, SELLER_PHONE)
        self._login(admin, ADMIN_PHONE)
        pages.extend(
            [
                (seller, '/sell/orders/'),
                (seller, '/sell/wallet/'),
                (admin, '/manage/payouts/'),
                (admin, '/manage/reports/'),
                (admin, '/manage/audit/'),
                (admin, '/demo/controls/'),
            ]
        )
        for page_obj, path in pages:
            page_obj.goto(self.live_server_url + path)
            problems = page_obj.evaluate(
                """() => {
                    const bad = [];
                    const controls = document.querySelectorAll(
                        'a[href], button, input:not([type=hidden]), select, textarea'
                    );
                    for (const el of controls) {
                        const name = (
                            el.getAttribute('aria-label') ||
                            el.getAttribute('title') ||
                            (el.labels && el.labels.length ? el.labels[0].innerText : '') ||
                            el.innerText ||
                            el.value ||
                            ''
                        ).trim();
                        if (!name) bad.push('unnamed:' + el.outerHTML.slice(0, 120));
                        const tabindex = el.getAttribute('tabindex');
                        if (tabindex !== null && parseInt(tabindex, 10) > 0) {
                            bad.push('positive-tabindex:' + el.outerHTML.slice(0, 120));
                        }
                        if (el.disabled) bad.push('disabled:' + el.outerHTML.slice(0, 120));
                    }
                    return bad;
                }"""
            )
            self.assertEqual(problems, [], f'accessibility problems on {path}')
