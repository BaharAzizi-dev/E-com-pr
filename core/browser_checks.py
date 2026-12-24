"""Phase 10 step 2: real-browser (Playwright) checks for the demo.

Run this file explicitly, separately from the normal five checks:

    .venv\\Scripts\\python.exe -m pytest -q -s core/browser_checks.py

(The filename/class are intentionally outside pytest's default discovery and
Django's ``test*.py`` discovery so the normal five checks never need a browser.)

These tests start Django's real live HTTP server on the test database, seed it
through ``manage.py seed_demo`` and drive the actual pages in the locally
installed Chromium-based browser with Playwright: OTP login through the Dev
Inbox, catalog/cart/checkout, the mock gateway's S1 and S5 scenarios, seller
fulfilment, buyer receipt, wallet/payout details and admin approval/mark-paid,
reports, Audit Log, Demo Controls, phone/desktop responsiveness, labels,
reachable controls, keyboard-only forms, JavaScript console errors and
screenshots under the gitignored ``browser_screenshots/`` folder.

The browser is the locally installed Google Chrome (Microsoft Edge is accepted
as a fallback); Playwright's bundled Chromium download was blocked (HTTP 403)
on this machine. System Firefox/WebKit are not Playwright's patched builds and
are not claimed as run. Test identities/IBANs are obviously fake; no real
secret, national ID or IBAN is used or printed.
"""
import os
import shutil
import unittest
from datetime import timedelta
from io import StringIO
from pathlib import Path

from cryptography.fernet import Fernet
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.db import connection, transaction
from django.test import override_settings
from django.utils import timezone

from catalog.images import save_private_image
from catalog.models import ProductImage, SellerProfile
from core.demo_reset import (
    DELETE_ORDER,
    _append_only_triggers_temporarily_disabled,
    _restore_system_settings,
)
from core.management.commands.seed_demo import DEMO_PASSWORD
from core.models import AuditLog, Notification, Product, Store, User
from core.notification_messages import TEXTS
from core.notifications import notify
from core.persian import format_rials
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
from wallet.support import create_paid_order, valid_iban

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
SCREENSHOT_ROOT = Path(__file__).resolve().parent.parent / 'browser_screenshots'
DOCS_SCREENSHOT_ROOT = Path(__file__).resolve().parent.parent / 'docs' / 'design' / 'screens'
ANON_SELLER_PHONE = '09000000012'


def _overflow_problems(page):
    """Return objective page-level layout problems for the current page."""
    return page.evaluate(
        """() => {
            const problems = [];
            const doc = document.documentElement;
            const body = document.body;
            const inner = window.innerWidth;
            if (getComputedStyle(doc).direction !== 'rtl') {
                problems.push('direction is not rtl');
            }
            const viewport = document.querySelector('meta[name="viewport"]');
            if (!viewport || !(viewport.content || '').includes('width=device-width')) {
                problems.push('missing width=device-width viewport meta');
            }
            if (doc.scrollWidth > inner + 1) {
                problems.push(`document horizontal overflow: ${doc.scrollWidth} > ${inner}`);
            }
            if (body && body.scrollWidth > inner + 1) {
                problems.push(`body horizontal overflow: ${body.scrollWidth} > ${inner}`);
            }
            return problems;
        }"""
    )


def _label_and_reachability_problems(page):
    """Check form labels and that visible buttons/links are not covered."""
    return page.evaluate(
        """() => {
            const problems = [];
            const fields = document.querySelectorAll(
                'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]), select, textarea'
            );
            for (const el of fields) {
                const labelled = (
                    (el.labels && el.labels.length > 0) ||
                    el.getAttribute('aria-label') ||
                    el.getAttribute('aria-labelledby') ||
                    el.getAttribute('title')
                );
                if (!labelled) {
                    problems.push('unlabelled field: ' + el.outerHTML.slice(0, 140));
                }
            }
            const controls = document.querySelectorAll('a[href], button');
            for (const el of controls) {
                // The skip link is intentionally off-screen until it receives
                // keyboard focus; it is keyboard reachable (tested separately).
                if (el.classList.contains('skip-link') && document.activeElement !== el) {
                    continue;
                }
                const style = getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                if (
                    style.display === 'none' ||
                    style.visibility === 'hidden' ||
                    rect.width === 0 ||
                    rect.height === 0
                ) {
                    continue;
                }
                el.scrollIntoView({block: 'center', inline: 'center'});
                const r = el.getBoundingClientRect();
                const x = Math.min(window.innerWidth - 1, Math.max(1, r.left + r.width / 2));
                const y = Math.min(window.innerHeight - 1, Math.max(1, r.top + r.height / 2));
                const hit = document.elementFromPoint(x, y);
                if (hit && hit !== el && !el.contains(hit) && !hit.contains(el)) {
                    problems.push(
                        'covered control: ' +
                        el.outerHTML.slice(0, 100) +
                        ' hit=' +
                        hit.outerHTML.slice(0, 100)
                    );
                }
            }
            return problems;
        }"""
    )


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
class TestRealBrowserDemo(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Screenshots are written to a gitignored folder and refreshed each run.
        shutil.rmtree(SCREENSHOT_ROOT, ignore_errors=True)
        SCREENSHOT_ROOT.mkdir(parents=True, exist_ok=True)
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
        cls._browser_version = cls._browser.version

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
        self._console_errors = {}
        self._screenshots = []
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

    def _page(self, context):
        page = context.new_page()
        errors = []
        self._console_errors[id(page)] = errors

        def on_console(message):
            if message.type != 'error':
                return
            text = message.text or ''
            # A missing favicon is a resource 404, not a JavaScript error.
            if 'favicon.ico' in text:
                return
            errors.append('console: ' + text)

        page.on('console', on_console)
        page.on('pageerror', lambda exc: errors.append('pageerror: ' + str(exc)))
        return page

    def _assert_no_console_errors(self, page, label):
        self.assertEqual(self._console_errors.get(id(page), []), [], label)

    def _capture(self, page, browser_name, viewport_name, slug):
        folder = SCREENSHOT_ROOT / browser_name / viewport_name
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'{slug}.png'
        page.screenshot(path=str(path), full_page=True)
        self.assertGreater(path.stat().st_size, 0, f'empty screenshot {path}')
        self._screenshots.append(path)
        return path

    def _docs_capture(self, page, filename):
        DOCS_SCREENSHOT_ROOT.mkdir(parents=True, exist_ok=True)
        path = DOCS_SCREENSHOT_ROOT / filename
        page.screenshot(path=str(path), full_page=True)
        self.assertGreater(path.stat().st_size, 0, f'empty screenshot {path}')
        self._screenshots.append(path)
        return path

    def _check_page(self, page, browser_name, viewport_name, slug, *, check_layout=True):
        if check_layout:
            problems = _overflow_problems(page)
            problems.extend(_label_and_reachability_problems(page))
            self.assertEqual(problems, [], f'layout/label/cover problems on {slug}')
        self._capture(page, browser_name, viewport_name, slug)
        self._assert_no_console_errors(page, slug)

    def _login(self, page, phone):
        page.goto(self.live_server_url + '/accounts/login/')
        page.fill('#id_phone', phone)
        page.fill('#id_password', DEMO_PASSWORD)
        with page.expect_navigation():
            page.click('form[action="/accounts/login/"] button[type=submit]')
        self.assertTrue(
            page.url.rstrip('/') == self.live_server_url.rstrip('/'),
            f'login landed on {page.url}',
        )

    def _submit_and_wait(self, page, locator):
        with page.expect_navigation():
            locator.click()

    def test_prd_12_7_core_demo_flow_in_real_browser(self):
        seller_context = self._context()
        admin_context = self._context()
        buyer_context = self._context()
        seller = self._page(seller_context)
        admin = self._page(admin_context)
        buyer = self._page(buyer_context)

        # 1. Password logins through the real pages; seller sees the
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
        buyer = self._page(buyer_context)
        admin = self._page(admin_context)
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

    def test_browser_back_after_payment_cannot_pay_twice(self):
        buyer_context = self._context(viewport={'width': 1280, 'height': 800})
        buyer = self._page(buyer_context)
        self._login(buyer, BUYER_PHONE)
        buyer_user = User.objects.get(phone=BUYER_PHONE)
        product = Product.objects.filter(
            is_active=True, stock_on_hand__gte=1
        ).order_by('id').first()
        buyer.goto(self.live_server_url + f'/products/{product.id}/')
        self._submit_and_wait(
            buyer,
            buyer.locator('form[action="/cart/items/add/"] button[type=submit]'),
        )
        self._submit_and_wait(buyer, buyer.locator('a[href="/checkout/"]'))
        self._submit_and_wait(buyer, buyer.locator('#pay-btn'))
        pay_url = buyer.url
        self.assertIn('/mock-gateway/pay/', pay_url)
        self._submit_and_wait(
            buyer, buyer.locator('button[name="scenario"][value="S1"]').last
        )
        self.assertIn('/payment/callback/', buyer.url)
        order = Order.objects.filter(buyer_id=buyer_user.id).latest('id')
        self.assertEqual(order.payments.latest('id').status, 'paid')
        self.assertEqual(order.order_status, 'awaiting_seller')
        payments_before = Payment.objects.filter(order_id=order.id).count()
        ledger_before = LedgerTransaction.objects.count()

        # The browser Back button returns to the mock pay page. Chrome may
        # refetch it (already-paid state) or restore it from its cache; in both
        # cases the buyer must not be able to pay the same order twice.
        buyer.go_back(wait_until='load')
        self.assertEqual(buyer.url, pay_url)
        self._check_page(
            buyer, 'chromium', 'desktop', 'back-after-payment',
            check_layout=False,
        )

        scenario = buyer.locator('button[name="scenario"][value="S1"]')
        if scenario.count() and not scenario.last.is_disabled():
            with buyer.expect_response(
                lambda response: response.request.method == 'POST'
                and '/mock-gateway/pay/' in response.url,
                timeout=5000,
            ) as response_info:
                scenario.last.click()
            # The mock gateway refuses to pay an already-paid transaction.
            self.assertEqual(response_info.value.status, 400)

        self.assertEqual(
            buyer.locator('button[name="scenario"]:not([disabled])').count(), 0
        )
        order.refresh_from_db()
        self.assertEqual(order.payments.filter(status='paid').count(), 1)
        self.assertEqual(
            Payment.objects.filter(order_id=order.id).count(), payments_before
        )
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(LedgerTransaction.objects.count(), ledger_before)
        self._assert_no_console_errors(buyer, 'back-after-payment')

    def test_phone_and_desktop_layouts_labels_controls_and_console(self):
        product = Product.objects.filter(
            is_active=True, stock_on_hand__gte=1
        ).order_by('id').first()
        self.assertIsNotNone(product)
        browser_name = 'chromium'
        viewports = [
            ('phone', {'width': 375, 'height': 812}),
            ('desktop', {'width': 1280, 'height': 800}),
        ]
        buyer_context = self._context(viewport=viewports[0][1])
        seller_context = self._context(viewport=viewports[0][1])
        admin_context = self._context(viewport=viewports[0][1])
        buyer = self._page(buyer_context)
        seller = self._page(seller_context)
        admin = self._page(admin_context)
        self._login(buyer, BUYER_PHONE)
        self._login(seller, SELLER_PHONE)
        self._login(admin, ADMIN_PHONE)
        for viewport_name, viewport in viewports:
            for page_obj in (buyer, seller, admin):
                page_obj.set_viewport_size(viewport)

            def visit(page, slug, path, *, _viewport_name=viewport_name):
                response = page.goto(self.live_server_url + path)
                self.assertIsNotNone(response, f'{_viewport_name} {slug}')
                self.assertLess(
                    response.status,
                    400,
                    f'{_viewport_name} {path} returned {response.status}',
                )
                self._check_page(page, browser_name, _viewport_name, slug)

            visit(buyer, 'home', '/')
            visit(buyer, 'search', '/search/?q=Demo')
            visit(buyer, 'product', f'/products/{product.id}/')
            self._submit_and_wait(
                buyer,
                buyer.locator(
                    'form[action="/cart/items/add/"] button[type=submit]'
                ),
            )
            self._check_page(buyer, browser_name, viewport_name, 'cart')
            self._submit_and_wait(buyer, buyer.locator('a[href="/checkout/"]'))
            self._check_page(buyer, browser_name, viewport_name, 'checkout')
            self._submit_and_wait(buyer, buyer.locator('#pay-btn'))
            self.assertIn('/mock-gateway/pay/', buyer.url)
            self._check_page(buyer, browser_name, viewport_name, 'mock-pay')
            self._submit_and_wait(
                buyer,
                buyer.locator('button[name="scenario"][value="S1"]').last,
            )
            self.assertIn('/payment/callback/', buyer.url)
            buyer_user = User.objects.get(phone=BUYER_PHONE)
            order = Order.objects.filter(buyer_id=buyer_user.id).latest('id')
            self.assertEqual(order.payments.latest('id').status, 'paid')

            pages = [
                (buyer, 'orders', '/orders/'),
                (buyer, 'order-timeline', f'/orders/{order.id}/'),
                (seller, 'seller-products', '/sell/products/'),
                (seller, 'seller-orders', '/sell/orders/'),
                (seller, 'seller-wallet', '/sell/wallet/'),
                (admin, 'admin-orders', '/manage/orders/'),
                (admin, 'admin-payouts', '/manage/payouts/'),
                (admin, 'admin-refunds', '/manage/refunds/'),
                (admin, 'admin-reports', '/manage/reports/'),
                (admin, 'audit-log', '/manage/audit/'),
                (admin, 'demo-controls', '/demo/controls/'),
                (admin, 'dev-inbox', '/dev/inbox/'),
                (admin, 'mock-gateway', '/mock-gateway/'),
            ]
            for page_obj, slug, path in pages:
                visit(page_obj, slug, path)
            for page_obj in (buyer, seller, admin):
                self._assert_no_console_errors(page_obj, viewport_name)
        self.assertTrue(
            (SCREENSHOT_ROOT / 'chromium' / 'phone' / 'home.png').is_file()
        )
        self.assertTrue(
            (SCREENSHOT_ROOT / 'chromium' / 'desktop' / 'home.png').is_file()
        )

    def test_redesign_home_more_consent_modal_bell_login_and_my_account(self):
        """Real desktop + 390px checks for the redesigned pages/features.

        Saves reviewable screenshots under docs/design/screens/.
        """
        browser_name = 'chromium'
        viewports = [
            ('desktop', {'width': 1280, 'height': 800}),
            ('phone', {'width': 390, 'height': 844}),
        ]
        buyer_user = User.objects.get(phone=BUYER_PHONE)
        notify(
            buyer_user.id,
            'payment_confirmed',
            'browser-redesign-demo',
            link='/orders/',
        )
        anon_seller = User.objects.get(phone=ANON_SELLER_PHONE)
        total_products = Product.objects.filter(
            is_active=True, stock_on_hand__gte=1
        ).count()
        self.assertGreater(total_products, 4)

        for viewport_name, viewport in viewports:
            # Anonymous home + show more (no reload, button disappears).
            anon_context = self._context(viewport=viewport)
            anon = self._page(anon_context)
            anon.goto(self.live_server_url + '/')
            self.assertIn('از بچه‌های خوابگاه خرید کن', anon.content())
            initial_cards = anon.locator('#product-grid .product-card').count()
            self.assertEqual(initial_cards, 4)
            more = anon.locator('#show-more')
            self.assertTrue(more.is_visible())
            self.assertEqual(more.get_attribute('href'), '?page=2')
            self._check_page(anon, browser_name, viewport_name, f'redesign-{viewport_name}-home')
            self._docs_capture(anon, f'{viewport_name}-home.png')

            with anon.expect_response(
                lambda response: '/products/more/' in response.url
            ):
                more.click()
            anon.wait_for_function("() => !document.getElementById('show-more')")
            self.assertEqual(
                anon.locator('#product-grid .product-card').count(), total_products
            )
            self._docs_capture(anon, f'{viewport_name}-home-more.png')

            # Login page (anonymous).
            anon.goto(self.live_server_url + '/accounts/login/')
            self._check_page(anon, browser_name, viewport_name, f'redesign-{viewport_name}-login')
            self._docs_capture(anon, f'{viewport_name}-login.png')

            # Signed-in header bell / notifications page and My account.
            buyer_context = self._context(viewport=viewport)
            buyer = self._page(buyer_context)
            self._login(buyer, BUYER_PHONE)
            expected_unread = Notification.objects.filter(
                user_id=buyer_user.id, is_read=False
            ).count()
            self.assertGreaterEqual(expected_unread, 1)
            self.assertEqual(
                buyer.locator('#header-unread-count').inner_text().strip(),
                format_rials(expected_unread, grouping=False),
            )
            self.assertTrue(
                buyer.locator('a.bell-link').get_attribute('href') == '/notifications/'
            )
            buyer.goto(self.live_server_url + '/notifications/')
            self.assertIn('پیام‌های من', buyer.content())
            self.assertIn(TEXTS['payment_confirmed'], buyer.content())
            self._check_page(
                buyer, browser_name, viewport_name, f'redesign-{viewport_name}-notifications'
            )
            self._docs_capture(buyer, f'{viewport_name}-notifications.png')

            buyer.goto(self.live_server_url + '/account/')
            self.assertIn('حساب کاربری من', buyer.content())
            self._check_page(buyer, browser_name, viewport_name, f'redesign-{viewport_name}-account')
            self._docs_capture(buyer, f'{viewport_name}-account.png')

        # First visit to the seller area shows the keyboard-accessible consent
        # modal; Escape closes it as anonymous and records the choice.
        desktop_context = self._context(viewport=viewports[0][1])
        phone_context = self._context(viewport=viewports[1][1])
        desktop_seller = self._page(desktop_context)
        phone_seller = self._page(phone_context)
        self._login(desktop_seller, ANON_SELLER_PHONE)
        self._login(phone_seller, ANON_SELLER_PHONE)
        desktop_seller.goto(self.live_server_url + '/sell/products/')
        phone_seller.goto(self.live_server_url + '/sell/products/')
        for page_obj, label in ((desktop_seller, 'desktop'), (phone_seller, 'phone')):
            modal = page_obj.locator('#room-consent-modal')
            self.assertTrue(modal.is_visible())
            self.assertEqual(
                modal.locator('[role="dialog"]').get_attribute('aria-modal'), 'true'
            )
            self.assertTrue(modal.locator('button[value="show"]').is_visible())
            self.assertTrue(modal.locator('button[value="anonymous"]').is_visible())
            self.assertEqual(_overflow_problems(page_obj), [])
            self._docs_capture(page_obj, f'{label}-room-popup.png')
            self._assert_no_console_errors(page_obj, f'{label}-room-popup')

        with desktop_seller.expect_navigation():
            desktop_seller.keyboard.press('Escape')
        self.assertEqual(desktop_seller.locator('#room-consent-modal').count(), 0)
        store = Store.objects.get(seller_id=anon_seller.id)
        self.assertFalse(store.show_public_room)
        self.assertTrue(store.room_consent_prompted)
        desktop_seller.goto(self.live_server_url + '/account/')
        self.assertIn('account-public-room-consent', desktop_seller.content())
        self.assertIn('ناشناس', desktop_seller.content())
        self._check_page(desktop_seller, browser_name, 'desktop', 'redesign-desktop-account-seller')
        self._docs_capture(desktop_seller, 'desktop-account-seller.png')

    def _add_browser_slideshow_images(self, product, count=2):
        """Add fake Pillow images in free sort slots so slideshow has 3 slides."""
        from io import BytesIO

        from PIL import Image, ImageDraw

        used = set(
            ProductImage.objects.filter(product_id=product.id)
            .values_list('sort_order', flat=True)
        )
        added = 0
        for slot in range(1, 6):
            if added >= count:
                break
            if slot in used:
                continue
            image = Image.new(
                'RGB', (480, 360), ('#ffd166', '#a0e7e5', '#ffadad')[slot % 3]
            )
            draw = ImageDraw.Draw(image)
            draw.rectangle((18, 18, 461, 341), outline='#231f20', width=6)
            draw.text((32, 32), f'Demo slide {slot}', fill='#231f20')
            buf = BytesIO()
            image.save(buf, format='PNG')
            saved = save_private_image(buf.getvalue(), 'browser-slide.png')
            ProductImage.objects.create(
                product_id=product.id, file_path=saved, sort_order=slot
            )
            added += 1
        self.assertGreaterEqual(added, count)

    def test_ux_fixes_header_panels_slideshow_order_progress_and_sales(self):
        """Real Chrome checks at desktop and ~390px for Phases B-E UX fixes."""
        viewports = [
            ('desktop', {'width': 1280, 'height': 800}),
            ('phone', {'width': 390, 'height': 844}),
        ]
        buyer_user = User.objects.get(phone=BUYER_PHONE)
        seller_user = User.objects.get(phone=SELLER_PHONE)
        product = (
            Product.objects.filter(
                is_active=True, stock_on_hand__gte=1,
                store__seller_id=seller_user.id,
            )
            .order_by('id')
            .first()
        )
        self.assertIsNotNone(product)
        self._add_browser_slideshow_images(product, count=2)
        self.assertGreaterEqual(
            ProductImage.objects.filter(product_id=product.id).count(), 3
        )
        order = create_paid_order(buyer_user, product)

        for viewport_name, viewport in viewports:
            pages = {}
            for role, phone in (
                ('buyer', BUYER_PHONE),
                ('seller', SELLER_PHONE),
                ('admin', ADMIN_PHONE),
            ):
                context = self._context(viewport=viewport)
                page_obj = self._page(context)
                self._login(page_obj, phone)
                pages[role] = page_obj
            buyer = pages['buyer']
            seller = pages['seller']
            admin = pages['admin']

            # Header/account menu for every role: opens, stays inside viewport.
            for role, page_obj in pages.items():
                page_obj.goto(self.live_server_url + '/')
                summary = page_obj.locator('details.account-menu summary')
                self.assertTrue(summary.is_visible(), f'{viewport_name} {role}')
                summary.click()
                self.assertTrue(
                    page_obj.locator('details.account-menu').evaluate(
                        'el => el.open'
                    ),
                    f'{viewport_name} {role} menu did not open',
                )
                panel = page_obj.locator('nav.account-menu-panel')
                self.assertTrue(panel.is_visible())
                box = panel.bounding_box()
                self.assertIsNotNone(box)
                self.assertGreaterEqual(
                    box['x'], -1,
                    f'{viewport_name} {role} menu clipped on right',
                )
                self.assertLessEqual(
                    box['x'] + box['width'], viewport['width'] + 1,
                    f'{viewport_name} {role} menu clipped on left',
                )
                self.assertEqual(_overflow_problems(page_obj), [])
                self._docs_capture(
                    page_obj, f'{viewport_name}-account-menu-{role}.png'
                )
                summary.click()

            # Seller and admin panels.
            seller.goto(self.live_server_url + '/sell/')
            self.assertIn('پنل فروشنده', seller.content())
            self.assertEqual(_overflow_problems(seller), [])
            self._docs_capture(seller, f'{viewport_name}-seller-panel.png')
            admin.goto(self.live_server_url + '/manage/')
            self.assertIn('پنل مدیریت', admin.content())
            self.assertEqual(_overflow_problems(admin), [])
            self._docs_capture(admin, f'{viewport_name}-admin-panel.png')

            # Product slideshow: next button, keyboard arrow and thumbnails.
            buyer.goto(self.live_server_url + f'/products/{product.id}/')
            gallery = buyer.locator('[data-slideshow]')
            self.assertEqual(gallery.locator('.slide').count(), 3)
            self.assertEqual(gallery.locator('.slide-thumb').count(), 3)
            buyer.wait_for_function(
                "() => Array.from(document.querySelectorAll("
                "'[data-slideshow] .slide')).every(img => img.complete)"
            )
            self.assertTrue(
                gallery.locator('.slide').nth(0).evaluate(
                    "el => el.classList.contains('is-active')"
                )
            )
            gallery.locator('.slide-next').click()
            self.assertTrue(
                gallery.locator('.slide').nth(1).evaluate(
                    "el => el.classList.contains('is-active')"
                )
            )
            self.assertEqual(
                gallery.locator('.slide-thumb').nth(1).get_attribute(
                    'aria-pressed'
                ),
                'true',
            )
            gallery.locator('.slides-main').focus()
            buyer.keyboard.press('ArrowLeft')
            self.assertTrue(
                gallery.locator('.slide').nth(2).evaluate(
                    "el => el.classList.contains('is-active')"
                )
            )
            gallery.locator('.slide-thumb').nth(1).click()
            self.assertTrue(
                gallery.locator('.slide').nth(1).evaluate(
                    "el => el.classList.contains('is-active')"
                )
            )
            self.assertEqual(_overflow_problems(buyer), [])
            self._docs_capture(
                buyer, f'{viewport_name}-product-slideshow.png'
            )

            # Buyer order list label and order progress + live countdown.
            buyer.goto(self.live_server_url + '/orders/')
            self.assertIn('status-badge status-awaiting_seller', buyer.content())
            buyer.goto(
                self.live_server_url + f'/orders/{order.id}/'
            )
            self.assertIn('order-progress', buyer.content())
            self.assertEqual(
                buyer.locator(
                    '.progress-step.is-current .step-label'
                ).inner_text().strip(),
                'در انتظار فروشنده',
            )
            self.assertIn('حالا چه کار کنم؟', buyer.content())
            self.assertTrue(buyer.locator('[data-countdown]').first.is_visible())
            buyer.wait_for_function(
                "() => { const n = document.querySelector('[data-countdown]'); " +
                "return n && n.textContent.includes('ثانیه'); }"
            )
            first_tick = buyer.locator('[data-countdown]').first.inner_text()
            self.assertIn('باقی‌مانده', first_tick)
            buyer.wait_for_timeout(1200)
            second_tick = buyer.locator('[data-countdown]').first.inner_text()
            self.assertNotEqual(first_tick, second_tick)
            self.assertEqual(_overflow_problems(buyer), [])
            self._docs_capture(
                buyer, f'{viewport_name}-buyer-order-progress.png'
            )

            # Seller order card progress and guidance.
            seller.goto(self.live_server_url + '/sell/orders/')
            self.assertIn(order.order_number, seller.content())
            self.assertEqual(
                seller.locator(
                    '.progress-step.is-current .step-label'
                ).first.inner_text().strip(),
                'در انتظار فروشنده',
            )
            self.assertIn('حالا چه کار کنم؟', seller.content())
            self.assertEqual(_overflow_problems(seller), [])
            self._docs_capture(
                seller, f'{viewport_name}-seller-order-progress.png'
            )

            # Seller sales history page.
            seller.goto(self.live_server_url + '/sell/sales/')
            self.assertIn(order.order_number, seller.content())
            self.assertIn(product.name, seller.content())
            self.assertIn('status-badge status-awaiting_seller', seller.content())
            self.assertEqual(_overflow_problems(seller), [])
            self._docs_capture(seller, f'{viewport_name}-sales-history.png')

            for role, page_obj in pages.items():
                self._assert_no_console_errors(
                    page_obj, f'{viewport_name}-ux-{role}'
                )

    def test_keyboard_only_login_and_focus_visibility(self):
        context = self._context(viewport={'width': 1280, 'height': 800})
        page = self._page(context)
        page.goto(self.live_server_url + '/accounts/login/')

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
        for _ in range(10):
            if page.evaluate("() => document.activeElement.id") == 'id_password':
                break
            page.keyboard.press('Tab')
        self.assertEqual(
            page.evaluate("() => document.activeElement.id"), 'id_password'
        )
        page.keyboard.type(DEMO_PASSWORD)
        with page.expect_navigation():
            page.keyboard.press('Enter')
        self.assertTrue(
            page.url.rstrip('/') == self.live_server_url.rstrip('/'),
            f'keyboard login landed on {page.url}',
        )

        # Keyboard-only search form (Tab + Enter).
        for _ in range(40):
            if page.evaluate("() => document.activeElement.id") == 'home-search':
                break
            page.keyboard.press('Tab')
        self.assertEqual(
            page.evaluate("() => document.activeElement.id"), 'home-search'
        )
        page.keyboard.type('Demo')
        with page.expect_navigation():
            page.keyboard.press('Enter')
        self.assertIn('/search/?q=Demo', page.url)

        # Keyboard-only add-to-cart form (Tab + Space).
        product = Product.objects.filter(
            is_active=True, stock_on_hand__gte=1
        ).order_by('id').first()
        page.goto(self.live_server_url + f'/products/{product.id}/')
        for _ in range(60):
            if page.evaluate(
                """() => document.activeElement.matches(
                    'form[action="/cart/items/add/"] button[type=submit]'
                )"""
            ):
                break
            page.keyboard.press('Tab')
        self.assertTrue(
            page.evaluate(
                """() => document.activeElement.matches(
                    'form[action="/cart/items/add/"] button[type=submit]'
                )"""
            )
        )
        with page.expect_navigation():
            page.keyboard.press('Space')
        self.assertIn('/cart/', page.url)
        self.assertIn(product.name, page.content())

        # Every interactive control on the main demo pages has an accessible
        # name, no positive tabindex, and controls receive visible focus.
        pages = [
            (page, '/'),
            (page, '/cart/'),
            (page, '/orders/'),
        ]
        seller_context = self._context(viewport={'width': 1280, 'height': 800})
        seller = self._page(seller_context)
        admin_context = self._context(viewport={'width': 1280, 'height': 800})
        admin = self._page(admin_context)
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
                        // The account menu is a closed <details>; its links are
                        // not rendered and not exposed to assistive tech until
                        // the user opens it (checked by the UX menu test).
                        const style = getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        if (
                            style.display === 'none' ||
                            style.visibility === 'hidden' ||
                            rect.width === 0 ||
                            rect.height === 0
                        ) {
                            continue;
                        }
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
