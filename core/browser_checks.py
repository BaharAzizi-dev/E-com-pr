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
import json
import os
import shutil
import tempfile
import unittest
import uuid
from datetime import timedelta
from io import StringIO
from pathlib import Path
from urllib.parse import quote

from cryptography.fernet import Fernet
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.db import connection, transaction
from django.test import override_settings
from django.utils import timezone

from accounts.mixins import get_user_roles
from cart.services import add_to_cart, cart_summary
from catalog.images import save_private_image
from catalog.models import Category, ProductImage, SellerProfile
from catalog.services import ServiceError, create_store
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
from inventory.models import StockReservation
from ledger.models import LedgerTransaction
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from orders.checkout import CALLBACK_PATH, checkout
from orders.models import Order, OrderItem, Payment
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
JOURNEY_A_PHONE = '09121110001'
JOURNEY_B_PHONE = '09121110002'
JOURNEY_A_PASSWORD = 'JourneyPass-A-2026!'
JOURNEY_B_PASSWORD = 'JourneyPass-B-2026!'
JOURNEY_A_NAME = 'سارا خریدار آزمایشی'
JOURNEY_B_NAME = 'رضا فروشنده آزمایشی'
JOURNEY_STORE_NAME = 'کافهٔ شبانه'
JOURNEY_PRODUCT_NAME = 'کیک هویج آزمایشی'
JOURNEY_DELIVERY_INSTRUCTIONS = 'تحویل در لابی خوابگاه آزمایشی'
JOURNEY_BANK_REF = 'TRX-DEMO-0001'


def _state(value):
    if isinstance(value, str):
        return json.loads(value)
    return value or {}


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
                // Controls inside a closed <details> are not rendered (the
                // account menu and the deactivate/delete confirmation panels).
                const closedDetails = el.closest('details:not([open])');
                if (closedDetails && !el.closest('summary')) {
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
        path = DOCS_SCREENSHOT_ROOT / filename
        path.parent.mkdir(parents=True, exist_ok=True)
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

    def _signup(self, page, phone, password):
        page.goto(self.live_server_url + '/accounts/signup/')
        page.fill('#id_phone', phone)
        page.fill('#id_password', password)
        page.fill('#id_password2', password)
        self._submit_and_wait(
            page, page.locator('form[action="/accounts/signup/"] button[type=submit]')
        )
        self.assertIn('/accounts/login/', page.url)

    def _login_with_password(self, page, phone, password):
        page.goto(self.live_server_url + '/accounts/login/')
        page.fill('#id_phone', phone)
        page.fill('#id_password', password)
        self._submit_and_wait(
            page, page.locator('form[action="/accounts/login/"] button[type=submit]')
        )
        self.assertTrue(
            page.url.rstrip('/') == self.live_server_url.rstrip('/'),
            f'login landed on {page.url}',
        )

    def _set_display_name(self, page, name):
        page.goto(self.live_server_url + '/account/')
        page.fill('#id_display_name', name)
        form = page.locator('form[action="/account/"]').first
        self._submit_and_wait(page, form.locator('button[type=submit]'))

    def _account_menu_link(self, page, href):
        menu = page.locator('details.account-menu')
        if not menu.evaluate('el => el.open'):
            menu.locator('summary').click()
        link = menu.locator(f'nav.account-menu-panel a[href="{href}"]')
        self.assertTrue(link.is_visible(), f'account menu link {href} not visible')
        self._submit_and_wait(page, link)

    def _open_bell(self, page):
        self._submit_and_wait(page, page.locator('a.nav-pill.bell-link'))

    def _start_unpaid_order(self, buyer, product):
        add_to_cart(buyer.id, product.id, quantity=1)
        summary = cart_summary(buyer.id)
        result = checkout(
            buyer.id,
            idempotency_key=f'browser-check-{uuid.uuid4().hex}',
            callback_url=CALLBACK_PATH,
            displayed_subtotal=summary['subtotal_p'],
            displayed_amount=summary['amount_a'],
        )
        return result.order

    def _buy_product(self, page, product, *, scenario='S1', delivery_note='', from_home=False):
        if from_home:
            page.goto(self.live_server_url + '/')
            link = page.locator(
                f'#product-grid a.product-name[href="/products/{product.id}/"]'
            ).first
            # The home grid loads 4 cards at a time; click the real "show more"
            # control until the wanted card has been appended.
            while link.count() == 0:
                more = page.locator('#show-more')
                if more.count() == 0:
                    break
                cards_before = page.locator('#product-grid .product-card').count()
                with page.expect_response(
                    lambda response: '/products/more/' in response.url
                ):
                    more.click()
                page.wait_for_function(
                    "(n) => document.querySelectorAll('#product-grid .product-card').length > n",
                    arg=cards_before,
                )
                link = page.locator(
                    f'#product-grid a.product-name[href="/products/{product.id}/"]'
                ).first
            self.assertTrue(link.is_visible(), f'product {product.id} not on home')
            self._submit_and_wait(page, link)
            self.assertIn(f'/products/{product.id}/', page.url)
        else:
            page.goto(self.live_server_url + f'/products/{product.id}/')
        self._submit_and_wait(
            page, page.locator('form[action="/cart/items/add/"] button[type=submit]')
        )
        self.assertIn('/cart/', page.url)
        self._submit_and_wait(page, page.locator('a[href="/checkout/"]'))
        self.assertIn('/checkout/', page.url)
        if delivery_note:
            page.fill('#delivery_note', delivery_note)
        self._submit_and_wait(page, page.locator('#pay-btn'))
        self.assertIn('/mock-gateway/pay/', page.url)
        self._submit_and_wait(
            page, page.locator(f'button[name="scenario"][value="{scenario}"]').last
        )

    def _journey_shot(self, page, name):
        self.assertEqual(_overflow_problems(page), [], f'overflow on journey/{name}')
        return self._docs_capture(page, f'journey/{name}.png')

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

    def test_store_settings_and_product_form_real_browser(self):
        """Real Chrome desktop + ~390px checks for store settings and product form."""
        browser_name = 'chromium'
        viewports = [
            ('desktop', {'width': 1280, 'height': 800}),
            ('phone', {'width': 390, 'height': 844}),
        ]
        seller_user = User.objects.get(phone=SELLER_PHONE)
        buyer_user = User.objects.get(phone=BUYER_PHONE)
        store = Store.objects.get(seller_id=seller_user.id)
        seeded_product = (
            Product.objects.filter(store_id=store.id, is_active=True)
            .order_by('-id')
            .first()
        )
        self.assertIsNotNone(seeded_product)

        for viewport_name, viewport in viewports:
            seller_context = self._context(viewport=viewport)
            seller = self._page(seller_context)
            anon_context = self._context(viewport=viewport)
            anon = self._page(anon_context)
            self._login(seller, SELLER_PHONE)
            store.refresh_from_db()
            before_description = store.description

            # Store page + validation of an empty name.
            seller.goto(self.live_server_url + '/sell/store/')
            self.assertIn('فروشگاه من', seller.content())
            self.assertEqual(seller.locator('#room-consent-modal').count(), 0)
            self._check_page(
                seller, browser_name, viewport_name, f'{viewport_name}-seller-store'
            )
            self._docs_capture(seller, f'{viewport_name}-seller-store.png')

            seller.fill('#id_name', '')
            # The browser's required attribute blocks empty submits; remove it
            # for this one request to verify the server-side message as well.
            seller.eval_on_selector(
                '#id_name', "el => el.removeAttribute('required')"
            )
            edit_form = seller.locator(
                'section[aria-labelledby="store-edit-heading"] form'
            )
            self._submit_and_wait(seller, edit_form.locator('button[type=submit]'))
            self.assertIn('نام فروشگاه الزامی است.', seller.content())
            store.refresh_from_db()
            self.assertEqual(store.name, 'Glow Room')
            self.assertEqual(_overflow_problems(seller), [])
            self._docs_capture(seller, f'{viewport_name}-seller-store-validation.png')

            # Valid update saves and is audited with before/after state.
            seller.goto(self.live_server_url + '/sell/store/')
            new_description = f'توضیح آزمایشی {viewport_name}'
            seller.fill('#id_name', store.name)
            seller.fill('#id_description', new_description)
            seller.select_option('#id_category', value=str(store.category_id))
            seller.fill('#id_delivery_instructions', 'تحویل آزمایشی در لابی')
            seller.fill('#id_delivery_contact', '09120000000')
            self._submit_and_wait(seller, edit_form.locator('button[type=submit]'))
            self.assertIn('اطلاعات فروشگاه ذخیره شد.', seller.content())
            store.refresh_from_db()
            self.assertEqual(store.description, new_description)
            audit = AuditLog.objects.filter(
                action='store.updated', target_type='store', target_id=store.id
            ).latest('id')
            self.assertEqual(_state(audit.before_state)['description'], before_description)
            self.assertEqual(_state(audit.after_state)['description'], new_description)

            # Deactivate: hidden from home, category, search and product URL.
            seller.goto(self.live_server_url + '/sell/store/')
            seller.locator('#deactivate-store-panel summary').click()
            self._submit_and_wait(
                seller,
                seller.locator('#deactivate-store-panel form button[type=submit]'),
            )
            self.assertIn('فروشگاه غیرفعال شد', seller.content())
            store.refresh_from_db()
            self.assertEqual(store.status, 'inactive')
            self.assertTrue(
                AuditLog.objects.filter(
                    action='store.deactivated', target_type='store', target_id=store.id
                ).exists()
            )
            anon.goto(self.live_server_url + '/')
            home_html = anon.content()
            self.assertNotIn(f'/products/{seeded_product.id}/', home_html)
            self.assertNotIn('Glow Room', home_html)
            anon.goto(self.live_server_url + f'/categories/{store.category_id}/')
            self.assertNotIn('Glow Room', anon.content())
            anon.goto(self.live_server_url + '/search/?q=' + quote('Glow Room'))
            self.assertNotIn(f'/products/{seeded_product.id}/', anon.content())
            response = anon_context.request.get(
                self.live_server_url + f'/products/{seeded_product.id}/'
            )
            self.assertEqual(response.status, 404)

            # Reactivate restores the store and its products.
            seller.goto(self.live_server_url + '/sell/store/')
            seller.locator('#activate-store-panel summary').click()
            self._submit_and_wait(
                seller,
                seller.locator('#activate-store-panel form button[type=submit]'),
            )
            self.assertIn('فروشگاه دوباره فعال شد', seller.content())
            store.refresh_from_db()
            self.assertEqual(store.status, 'active')
            anon.goto(self.live_server_url + '/')
            self.assertIn(f'/products/{seeded_product.id}/', anon.content())

            # Permanent-delete panel explains consequences and is blocked by
            # the seeded wallet balance before any test order exists.
            seller.goto(self.live_server_url + '/sell/store/')
            self.assertTrue(seller.locator('#store-delete-blockers').is_visible())
            self.assertIn('کیف پول', seller.locator('#store-delete-blockers').inner_text())
            seller.locator('#delete-store-panel summary').click()
            panel_text = seller.locator('#delete-store-panel').inner_text()
            self.assertIn('قابل بازگشت نیست', panel_text)
            self.assertIn('محصولات در همان لحظه غیرفعال می‌شوند', panel_text)
            self.assertEqual(seller.locator('#delete-store-form').count(), 0)
            self._docs_capture(seller, f'{viewport_name}-seller-store-delete-panel.png')

            # Product create form: client-side whole-number validation.
            seller.goto(self.live_server_url + '/sell/products/new/')
            self.assertIn('افزودن محصول', seller.content())
            self.assertEqual(seller.locator('#reserved-stock-note').count(), 0)
            self.assertNotIn('موجودی رزروشده توسط سیستم', seller.content())
            self._check_page(
                seller, browser_name, viewport_name, f'{viewport_name}-product-form'
            )
            self._docs_capture(seller, f'{viewport_name}-product-form.png')

            product_name = f'Test Product {viewport_name}'
            seller.fill('#id_name', product_name)
            seller.select_option('#id_category', value=str(store.category_id))
            seller.fill('#id_description', 'توضیح آزمایشی محصول')
            seller.fill('#id_price', '100000')
            seller.fill('#id_unit', 'بسته')
            seller.fill('#id_badge', 'تازه')
            seller.fill('#id_stock_on_hand', '5 بسته')
            count_before = Product.objects.filter(store_id=store.id).count()
            seller.locator('main form button[type=submit]:has-text("ذخیره")').click()
            seller.wait_for_selector('[data-client-error-for="stock_on_hand"]')
            self.assertIn(
                'واحد را در فیلد «واحد» بنویس',
                seller.locator('[data-client-error-for="stock_on_hand"]').inner_text(),
            )
            self.assertIn('/sell/products/new/', seller.url)
            self.assertEqual(
                Product.objects.filter(store_id=store.id).count(), count_before
            )

            seller.fill('#id_stock_on_hand', '5')
            seller.fill('#id_price', '1000.5')
            seller.locator('main form button[type=submit]:has-text("ذخیره")').click()
            seller.wait_for_selector('[data-client-error-for="price"]')
            self.assertIn(
                'عدد صحیح مثبت',
                seller.locator('[data-client-error-for="price"]').inner_text(),
            )

            seller.fill('#id_price', '0')
            seller.locator('main form button[type=submit]:has-text("ذخیره")').click()
            seller.wait_for_selector('[data-client-error-for="price"]')
            self.assertIn(
                'بزرگ‌تر از صفر',
                seller.locator('[data-client-error-for="price"]').inner_text(),
            )

            seller.fill('#id_price', '100000')
            seller.fill('#id_stock_on_hand', '-1')
            seller.locator('main form button[type=submit]:has-text("ذخیره")').click()
            seller.wait_for_selector('[data-client-error-for="stock_on_hand"]')
            self.assertIn(
                'نمی‌تواند منفی باشد',
                seller.locator('[data-client-error-for="stock_on_hand"]').inner_text(),
            )
            self.assertEqual(
                Product.objects.filter(store_id=store.id).count(), count_before
            )
            self.assertEqual(_overflow_problems(seller), [])
            self._docs_capture(
                seller, f'{viewport_name}-product-form-validation.png'
            )

            # Persian digits pass both client and server validation.
            seller.fill('#id_price', '۴۰۰۰۰۰۰')
            seller.fill('#id_stock_on_hand', '۱۲')
            self._submit_and_wait(
                seller, seller.locator('main form button[type=submit]:has-text("ذخیره")')
            )
            self.assertIn('/sell/products/', seller.url)
            self.assertIn('محصول ذخیره شد.', seller.content())
            product = Product.objects.get(store_id=store.id, name=product_name)
            self.assertEqual(product.price, 4_000_000)
            self.assertEqual(product.stock_on_hand, 12)
            self.assertEqual(product.unit, 'بسته')
            self.assertEqual(product.badge, 'تازه')

            # An active (unpaid) order holds reserved stock and shows the note.
            order = self._start_unpaid_order(buyer_user, product)
            self.assertEqual(order.order_status, 'pending_payment')
            product.refresh_from_db()
            self.assertEqual((product.stock_on_hand, product.stock_reserved), (12, 1))
            self.assertTrue(
                StockReservation.objects.filter(
                    product_id=product.id, status='active'
                ).exists()
            )
            seller.goto(self.live_server_url + f'/sell/products/{product.id}/edit/')
            note = seller.locator('#reserved-stock-note')
            self.assertTrue(note.is_visible())
            self.assertIn(
                '۱ عدد در سفارش‌های در حال انجام است، پس موجودی نمی‌تواند کمتر از ۱ باشد.',
                note.inner_text(),
            )
            self.assertEqual(_overflow_problems(seller), [])
            self._docs_capture(seller, f'{viewport_name}-product-reserved-note.png')

            seller.fill('#id_stock_on_hand', '0')
            self._submit_and_wait(
                seller, seller.locator('main form button[type=submit]:has-text("ذخیره")')
            )
            self.assertIn(
                'موجودی فیزیکی نمی‌تواند کمتر از ۱ باشد؛ ۱ عدد در سفارش‌های در حال انجام است، '
                'پس موجودی نمی‌تواند کمتر از ۱ باشد.',
                seller.content(),
            )
            product.refresh_from_db()
            self.assertEqual((product.stock_on_hand, product.stock_reserved), (12, 1))
            self._docs_capture(seller, f'{viewport_name}-product-reserved-error.png')

            # Store deletion stays blocked while an order/reservation is open.
            seller.goto(self.live_server_url + '/sell/store/')
            blockers = seller.locator('#store-delete-blockers')
            self.assertTrue(blockers.is_visible())
            blockers_text = blockers.inner_text()
            self.assertIn('سفارش در حال انجام داری', blockers_text)
            self.assertIn('رزرو موجودی فعال', blockers_text)
            seller.locator('#delete-store-panel summary').click()
            self.assertEqual(seller.locator('#delete-store-form').count(), 0)
            self.assertEqual(_overflow_problems(seller), [])
            self._docs_capture(seller, f'{viewport_name}-seller-store-blockers.png')
            self._assert_no_console_errors(seller, f'{viewport_name}-store-product')
            self._assert_no_console_errors(anon, f'{viewport_name}-anon-visibility')

    def test_store_soft_delete_and_room_consent_modal_real_browser(self):
        """Room-consent modal then permanent soft delete in real Chrome."""
        viewport = {'width': 1280, 'height': 800}
        seller_context = self._context(viewport=viewport)
        seller = self._page(seller_context)
        anon_context = self._context(viewport=viewport)
        anon = self._page(anon_context)
        seller_user = User.objects.get(phone=ANON_SELLER_PHONE)
        store = Store.objects.get(seller_id=seller_user.id)
        store_id = store.id
        old_name = store.name
        product_ids = list(
            Product.objects.filter(store_id=store.id).values_list('id', flat=True)
        )
        self.assertTrue(product_ids)
        self._login(seller, ANON_SELLER_PHONE)

        # First visit to the store page opens the room-consent modal.
        seller.goto(self.live_server_url + '/sell/store/')
        modal = seller.locator('#room-consent-modal')
        self.assertTrue(modal.is_visible())
        self.assertEqual(
            modal.locator('[role="dialog"]').get_attribute('aria-modal'), 'true'
        )
        self.assertTrue(modal.locator('button[value="show"]').is_visible())
        self.assertTrue(modal.locator('button[value="anonymous"]').is_visible())
        self.assertEqual(_overflow_problems(seller), [])
        self._docs_capture(seller, 'desktop-store-room-consent-modal.png')
        modal.locator('#public-room-label').fill('اتاق ۲۰۵')
        self._submit_and_wait(seller, modal.locator('button[value="show"]'))
        self.assertEqual(seller.locator('#room-consent-modal').count(), 0)
        self.assertIn('نمایش داده می‌شود — اتاق 205', seller.content())
        store.refresh_from_db()
        self.assertTrue(store.show_public_room)
        self.assertTrue(store.room_consent_prompted)
        self.assertEqual(store.public_room_label, 'اتاق 205')
        self._check_page(seller, 'chromium', 'desktop', 'store-consent-saved')

        # Delete panel: explanation, typed-name mismatch, then exact name.
        seller.locator('#delete-store-panel summary').click()
        panel_text = seller.locator('#delete-store-panel').inner_text()
        self.assertIn('حذف دائمی', panel_text)
        self.assertIn('قابل بازگشت نیست', panel_text)
        self.assertIn('محصولات در همان لحظه غیرفعال می‌شوند', panel_text)
        self.assertIn('نام دقیق فروشگاه', panel_text)
        seller.fill('#delete-store-typed-name', 'نام اشتباه')
        self._submit_and_wait(
            seller, seller.locator('#delete-store-form button[type=submit]')
        )
        self.assertIn('نام واردشده با نام فروشگاه یکسان نیست.', seller.content())
        store.refresh_from_db()
        self.assertEqual(store.status, 'active')
        self.assertIsNone(store.deleted_at)
        self.assertFalse(AuditLog.objects.filter(action='store.deleted').exists())

        seller.locator('#delete-store-panel summary').click()
        seller.fill('#delete-store-typed-name', old_name)
        self._submit_and_wait(
            seller, seller.locator('#delete-store-form button[type=submit]')
        )
        self.assertIn('فروشگاه به‌صورت دائمی حذف شد', seller.content())
        store.refresh_from_db()
        self.assertEqual(store.status, 'deleted')
        self.assertIsNotNone(store.deleted_at)
        self.assertEqual(store.name, old_name)
        self.assertIn('حذف‌شده', seller.content())
        self.assertTrue(seller.locator('#store-deleted-readonly').is_visible())
        self.assertNotIn('ویرایش اطلاعات فروشگاه', seller.content())
        self.assertEqual(seller.locator('#delete-store-form').count(), 0)
        self.assertEqual(seller.locator('#room-consent-modal').count(), 0)
        self.assertFalse(
            Product.objects.filter(store_id=store_id, is_active=True).exists()
        )
        self.assertFalse(
            StockReservation.objects.filter(
                product_id__in=product_ids, status='active'
            ).exists()
        )
        self._check_page(seller, 'chromium', 'desktop', 'store-deleted')
        self._docs_capture(seller, 'desktop-store-deleted.png')

        # Products list is read-only; create/edit URLs redirect with a message.
        seller.goto(self.live_server_url + '/sell/products/')
        self.assertTrue(seller.locator('#products-readonly-note').is_visible())
        self.assertEqual(seller.locator('a[href="/sell/products/new/"]').count(), 0)
        self.assertIn('فقط خواندنی', seller.content())
        for product_id in product_ids:
            self.assertEqual(
                seller.locator(f'a[href="/sell/products/{product_id}/edit/"]').count(),
                0,
            )
        self._check_page(seller, 'chromium', 'desktop', 'store-deleted-products')
        seller.goto(self.live_server_url + '/sell/products/new/')
        self.assertIn('/sell/products/', seller.url)
        self.assertIn('فقط خواندنی', seller.content())
        seller.goto(self.live_server_url + f'/sell/products/{product_ids[0]}/edit/')
        self.assertIn('/sell/products/', seller.url)

        # Hidden from every buyer surface; product URLs are 404.
        anon.goto(self.live_server_url + '/')
        self.assertNotIn(old_name, anon.content())
        for product_id in product_ids:
            self.assertNotIn(f'/products/{product_id}/', anon.content())
        anon.goto(self.live_server_url + f'/categories/{store.category_id}/')
        self.assertNotIn(old_name, anon.content())
        anon.goto(self.live_server_url + '/search/?q=' + quote(old_name))
        for product_id in product_ids:
            self.assertNotIn(f'/products/{product_id}/', anon.content())
        for product_id in product_ids:
            response = anon_context.request.get(
                self.live_server_url + f'/products/{product_id}/'
            )
            self.assertEqual(response.status, 404)

        # A deleted store cannot be recreated under the same account.
        seller.goto(self.live_server_url + '/sell/store/')
        self.assertEqual(seller.locator('main form').count(), 0)
        self.assertNotIn('ایجاد فروشگاه', seller.content())
        with self.assertRaises(ServiceError):
            create_store(
                seller_user,
                name='فروشگاه دوم',
                description='',
                category_id=store.category_id,
                delivery_instructions='',
                delivery_contact='',
            )
        self.assertEqual(Store.objects.filter(seller_id=seller_user.id).count(), 1)
        # A redirecting POST as well cannot recreate or edit it.
        csrf_token = next(
            cookie['value']
            for cookie in seller_context.cookies()
            if cookie['name'] == 'csrftoken'
        )
        with seller.expect_navigation():
            seller.evaluate(
                """(token) => {
                    const f = document.createElement('form');
                    f.method = 'post';
                    f.action = '/sell/store/';
                    const csrf = document.createElement('input');
                    csrf.name = 'csrfmiddlewaretoken';
                    csrf.value = token;
                    const name = document.createElement('input');
                    name.name = 'name';
                    name.value = 'فروشگاه دوم';
                    f.appendChild(csrf);
                    f.appendChild(name);
                    document.body.appendChild(f);
                    f.submit();
                }""",
                csrf_token,
            )
        self.assertIn('فقط خواندنی', seller.content())
        self.assertEqual(Store.objects.filter(seller_id=seller_user.id).count(), 1)
        self._assert_no_console_errors(seller, 'store-delete-seller')
        self._assert_no_console_errors(anon, 'store-delete-anon')

    def test_two_account_buyer_seller_admin_journey_real_browser(self):
        """One real-browser journey: buyer + new seller + admin through the UI.

        Uses only visible links/buttons and clear Persian labels; the only
        non-UI shortcut is the test-only ORM backdating of the seller SLA
        deadline after the timer was set through Demo Controls. Screenshots
        are saved under docs/design/screens/journey/.
        """
        from PIL import Image, ImageDraw

        base = self.live_server_url
        viewport = {'width': 1280, 'height': 800}
        a_context = self._context(viewport=viewport)
        b_context = self._context(viewport=viewport)
        admin_context = self._context(viewport=viewport)
        anon_context = self._context(viewport=viewport)
        a = self._page(a_context)
        b = self._page(b_context)
        admin = self._page(admin_context)
        anon = self._page(anon_context)
        category = Category.objects.get(name='خوراکی و شیرینی')

        def open_buyer_order(page, order_id):
            self._account_menu_link(page, '/orders/')
            self._submit_and_wait(
                page, page.locator(f'a[href="/orders/{order_id}/"]')
            )
            self.assertIn(f'/orders/{order_id}/', page.url)

        # ------------------------------------------------------------------
        # 1. Buyer A signs up, logs in, sets a display name and buys a seeded
        #    Glow Room product through the home page.
        # ------------------------------------------------------------------
        self._signup(a, JOURNEY_A_PHONE, JOURNEY_A_PASSWORD)
        self._login_with_password(a, JOURNEY_A_PHONE, JOURNEY_A_PASSWORD)
        self._set_display_name(a, JOURNEY_A_NAME)
        a_user = User.objects.get(phone=JOURNEY_A_PHONE)
        self.assertEqual(a_user.display_name, JOURNEY_A_NAME)

        glow_store = Store.objects.get(
            seller_id=User.objects.get(phone=SELLER_PHONE).id
        )
        seeded_product = (
            Product.objects.filter(
                store_id=glow_store.id,
                category_id=glow_store.category_id,
                is_active=True,
                stock_on_hand__gt=0,
            )
            .order_by('-created_at', '-id')
            .first()
        )
        self.assertIsNotNone(seeded_product)
        a.goto(base + '/')
        self._journey_shot(a, '01-buyer-home')
        self._buy_product(a, seeded_product, from_home=True)
        self.assertIn('پرداخت با موفقیت انجام شد.', a.content())
        order_first = Order.objects.filter(buyer_id=a_user.id).latest('id')
        order_first.refresh_from_db()
        self.assertEqual(order_first.order_status, 'awaiting_seller')
        self.assertEqual(order_first.payments.latest('id').status, 'paid')
        self._journey_shot(a, '02-buyer-payment-success')

        # ------------------------------------------------------------------
        # 2. Seller B signs up, applies, admin approves via the notification
        #    and the panel, then B chooses a public room, creates a store and
        #    creates a product with three fake images.
        # ------------------------------------------------------------------
        self._signup(b, JOURNEY_B_PHONE, JOURNEY_B_PASSWORD)
        self._login_with_password(b, JOURNEY_B_PHONE, JOURNEY_B_PASSWORD)
        self._set_display_name(b, JOURNEY_B_NAME)
        b_user = User.objects.get(phone=JOURNEY_B_PHONE)
        self.assertEqual(b_user.display_name, JOURNEY_B_NAME)

        self._account_menu_link(b, '/sell/apply/')
        self.assertEqual(b.url.rstrip('/'), base + '/sell/apply')
        self.assertIn('درخواست فروشندگی', b.content())
        b.fill('#id_store_name', JOURNEY_STORE_NAME)
        b.fill('#id_description', 'فروشگاه آزمایشی کافهٔ شبانه در خوابگاه')
        self.assertEqual(
            b.locator('#id_activity_category option[value="سایر"]').count(), 1
        )
        b.select_option('#id_activity_category', value='سایر')
        b.fill('#id_dorm_building', 'خوابگاه آزمایشی مرورگر')
        b.check('#id_terms_accepted')
        self._submit_and_wait(
            b, b.locator('form[method="post"] button[type=submit]').last
        )
        self.assertIn('/sell/status/', b.url)
        self.assertIn('در انتظار بررسی', b.content())
        self.assertEqual(
            SellerProfile.objects.get(user_id=b_user.id).review_status,
            'pending_review',
        )
        self._journey_shot(b, '03-seller-application-submitted')

        # Admin sees the real bell notification, opens the panel's today-tasks
        # link and approves B's application with a reason.
        self._login(admin, ADMIN_PHONE)
        self._open_bell(admin)
        self.assertIn(TEXTS['admin_seller_application_submitted'], admin.content())
        self._journey_shot(admin, '04-admin-notification')
        self._account_menu_link(admin, '/manage/')
        self.assertIn('پنل مدیریت', admin.content())
        self._submit_and_wait(
            admin,
            admin.locator('#today-tasks a[href="/manage/seller-applications/"]'),
        )
        self.assertIn('/manage/seller-applications/', admin.url)
        review_form = admin.locator(
            f'form[action="/manage/seller-applications/{b_user.id}/review/"]'
        )
        review_form.locator('input[name="reason"]').fill('تأیید درخواست آزمایشی')
        self._submit_and_wait(admin, review_form.locator('button[value="approve"]'))
        self.assertEqual(
            SellerProfile.objects.get(user_id=b_user.id).review_status, 'approved'
        )
        self.assertIn('seller', get_user_roles(b_user.id))
        self._journey_shot(admin, '05-admin-approved-application')

        # B opens the approval notification, lands on the apply page and
        # follows "فروشگاه من" to the create-store page + room-consent modal.
        self._open_bell(b)
        self.assertIn(TEXTS['application_approved'], b.content())
        approval_link = b.locator(
            'a.notification-message', has_text=TEXTS['application_approved']
        )
        self.assertEqual(approval_link.count(), 1)
        self._submit_and_wait(b, approval_link)
        self.assertIn('/sell/apply/', b.url)
        self.assertIn('درخواست شما تأیید شده است.', b.content())
        self._submit_and_wait(b, b.locator('main a[href="/sell/store/"]'))
        self.assertIn('/sell/store/', b.url)
        modal = b.locator('#room-consent-modal')
        self.assertTrue(modal.is_visible())
        modal.locator('#public-room-label').fill('اتاق ۲۰۵')
        self._submit_and_wait(b, modal.locator('button[name="action"][value="show"]'))
        self.assertEqual(b.locator('#room-consent-modal').count(), 0)
        self.assertIn('/sell/store/', b.url)
        self._journey_shot(b, '06-seller-store-create-form')

        create_form = b.locator('form:has(#id_name)')
        create_form.locator('#id_name').fill(JOURNEY_STORE_NAME)
        create_form.locator('#id_description').fill('کافهٔ کوچک آزمایشی خوابگاه')
        create_form.locator('#id_category').select_option(value=str(category.id))
        create_form.locator('#id_delivery_instructions').fill(
            JOURNEY_DELIVERY_INSTRUCTIONS
        )
        create_form.locator('#id_delivery_contact').fill(JOURNEY_B_PHONE)
        self._submit_and_wait(b, create_form.locator('button[type=submit]'))
        self.assertIn('/sell/store/', b.url)
        store = Store.objects.get(seller_id=b_user.id)
        self.assertEqual(store.name, JOURNEY_STORE_NAME)
        self.assertEqual(store.status, 'active')
        self.assertTrue(store.show_public_room)
        self.assertTrue(store.room_consent_prompted)
        self.assertEqual(store.public_room_label, 'اتاق 205')
        self.assertIn('اتاق 205', b.content())
        self._journey_shot(b, '07-seller-store-created')

        # B creates one product with Persian-digit stock and three images.
        self._account_menu_link(b, '/sell/products/')
        self.assertIn('محصولات من', b.content())
        self._submit_and_wait(b, b.locator('a[href="/sell/products/new/"]'))
        self.assertIn('/sell/products/new/', b.url)
        with tempfile.TemporaryDirectory() as tmpdir:
            image_paths = []
            for index, color in enumerate(('#ffd166', '#a0e7e5', '#ffadad'), start=1):
                image = Image.new('RGB', (480, 360), color)
                draw = ImageDraw.Draw(image)
                draw.rectangle((18, 18, 461, 341), outline='#231f20', width=6)
                draw.text((32, 32), f'Journey fake image {index}', fill='#231f20')
                path = Path(tmpdir) / f'journey-{index}.png'
                image.save(path, format='PNG')
                image_paths.append(str(path))
            b.set_input_files('#product-image-create', image_paths)

            b.fill('#id_name', JOURNEY_PRODUCT_NAME)
            b.select_option('#id_category', value=str(category.id))
            b.fill('#id_description', 'کیک هویج خانگی آزمایشی برای مرورگر')
            b.fill('#id_price', '4000000')
            b.fill('#id_unit', 'بسته')
            b.fill('#id_badge', 'تازه')
            b.fill('#id_stock_on_hand', '۸')
            if not b.is_checked('#id_is_active'):
                b.check('#id_is_active')
            self._submit_and_wait(
                b, b.locator('main form button[type=submit]:has-text("ذخیره")')
            )
        self.assertIn('/sell/products/', b.url)
        self.assertIn('محصول ذخیره شد.', b.content())
        self.assertIn(JOURNEY_PRODUCT_NAME, b.content())
        product = Product.objects.get(store_id=store.id, name=JOURNEY_PRODUCT_NAME)
        self.assertEqual(product.price, 4_000_000)
        self.assertEqual(product.stock_on_hand, 8)
        self.assertEqual(product.stock_reserved, 0)
        self.assertTrue(product.is_active)
        self.assertEqual(product.unit, 'بسته')
        self.assertEqual(product.category_id, category.id)
        images = list(
            ProductImage.objects.filter(product_id=product.id).order_by('sort_order')
        )
        self.assertEqual(len(images), 3)
        self.assertEqual([img.sort_order for img in images], [1, 2, 3])
        self._journey_shot(b, '08-seller-products')

        # ------------------------------------------------------------------
        # 3. The new product is visible on home, category, search and detail
        #    with its room label and a working three-image slideshow.
        # ------------------------------------------------------------------
        anon.goto(base + '/')
        product_link = anon.locator(
            f'#product-grid a.product-name[href="/products/{product.id}/"]'
        )
        self.assertTrue(product_link.is_visible())
        home_html = anon.content()
        self.assertIn(JOURNEY_STORE_NAME, home_html)
        self.assertIn('📍 اتاق 205', home_html)
        self._journey_shot(anon, '09-buyer-home-new-product')

        anon.goto(base + f'/categories/{category.id}/')
        category_html = anon.content()
        self.assertIn(JOURNEY_STORE_NAME, category_html)
        self.assertIn('📍 اتاق 205', category_html)
        self._journey_shot(anon, '10-buyer-category-new-store')

        anon.goto(base + '/search/?q=' + quote('کیک هویج'))
        search_html = anon.content()
        self.assertIn(f'/products/{product.id}/', search_html)
        self.assertIn(JOURNEY_PRODUCT_NAME, search_html)
        self._journey_shot(anon, '11-buyer-search')

        anon.goto(base + f'/products/{product.id}/')
        detail_html = anon.content()
        self.assertIn(JOURNEY_STORE_NAME, detail_html)
        self.assertIn('📍 اتاق 205', detail_html)
        self.assertIn('تازه', detail_html)
        self.assertEqual(anon.locator('[data-slideshow] .slide').count(), 3)
        self.assertEqual(anon.locator('[data-slideshow] .slide-thumb').count(), 3)
        anon.wait_for_function(
            "() => Array.from(document.querySelectorAll('[data-slideshow] .slide'))"
            ".every(img => img.complete && img.naturalWidth > 0)"
        )
        self.assertEqual(
            anon.locator('.slide.is-active').get_attribute('data-slide-index'), '0'
        )
        anon.locator('.slide-next').click()
        self.assertEqual(
            anon.locator('.slide.is-active').get_attribute('data-slide-index'), '1'
        )
        self.assertEqual(
            anon.locator('.slide-thumb.is-active').get_attribute('data-slide-thumb'),
            '1',
        )
        self.assertEqual(
            anon.locator('.slide-thumb.is-active').get_attribute('aria-pressed'),
            'true',
        )
        self._journey_shot(anon, '12-buyer-product-gallery')

        # ------------------------------------------------------------------
        # 4. Happy path: A buys B's product, B accepts and marks ready, A
        #    confirms receipt; the seller wallet moves pending -> available.
        # ------------------------------------------------------------------
        self._buy_product(a, product, scenario='S1', delivery_note='لطفاً تماس بگیرید')
        self.assertIn('پرداخت با موفقیت انجام شد.', a.content())
        order_happy = Order.objects.filter(buyer_id=a_user.id).latest('id')
        order_happy.refresh_from_db()
        self.assertEqual(order_happy.store_id, store.id)
        self.assertEqual(order_happy.seller_id, b_user.id)
        self.assertEqual(order_happy.order_status, 'awaiting_seller')
        self.assertEqual(order_happy.payment_status, 'paid')
        seller_net_s = order_happy.seller_net_s
        self.assertGreater(seller_net_s, 0)
        wallet_before = get_wallet(b_user.id)
        self.assertEqual(wallet_before['pending'], seller_net_s)
        self.assertEqual(wallet_before['available'], 0)

        open_buyer_order(a, order_happy.id)
        self.assertEqual(
            a.locator('.progress-step.is-current .step-label').inner_text().strip(),
            'در انتظار فروشنده',
        )
        self.assertEqual(
            a.locator('#guidance-heading').inner_text().strip(), 'حالا چه کار کنم؟'
        )
        guidance = a.locator('.order-guidance').inner_text()
        self.assertIn('در انتظار پذیرش فروشنده', guidance)
        self.assertIn('بازپرداخت کامل', guidance)
        countdown = a.locator('.sla-countdown[data-countdown]')
        self.assertTrue(countdown.is_visible())
        a.wait_for_function(
            "() => { const n = document.querySelector('.sla-countdown[data-countdown]');"
            " return !!n && n.textContent.includes('ثانیه'); }"
        )
        first_tick = countdown.inner_text()
        a.wait_for_function(
            "(prev) => document.querySelector('.sla-countdown[data-countdown]')"
            ".textContent !== prev",
            arg=first_tick,
        )
        self._journey_shot(a, '13-buyer-order-awaiting-seller')

        self._open_bell(b)
        self.assertIn(TEXTS['new_paid_order'], b.content())
        new_order_link = b.locator(
            'a.notification-message', has_text=TEXTS['new_paid_order']
        ).first
        self._submit_and_wait(b, new_order_link)
        self.assertIn('/sell/orders/', b.url)
        self.assertIn(order_happy.order_number, b.content())
        self.assertTrue(b.locator('.sla-countdown[data-countdown]').first.is_visible())
        b.wait_for_function(
            "() => { const n = document.querySelector('.sla-countdown[data-countdown]');"
            " return !!n && n.textContent.includes('ثانیه'); }"
        )
        seller_guidance = b.locator('.order-guidance').first.inner_text()
        self.assertIn('حالا چه کار کنم؟', seller_guidance)
        self.assertIn('منتظر پذیرش شماست', seller_guidance)
        self._journey_shot(b, '14-seller-new-order')

        self._submit_and_wait(
            b, b.locator(f'form[action="/sell/orders/{order_happy.id}/accept/"] button')
        )
        order_happy.refresh_from_db()
        self.assertEqual(order_happy.order_status, 'accepted')
        self._submit_and_wait(
            b, b.locator(f'form[action="/sell/orders/{order_happy.id}/ready/"] button')
        )
        order_happy.refresh_from_db()
        self.assertEqual(order_happy.order_status, 'ready_for_handover')
        self._journey_shot(b, '15-seller-order-ready')

        self._open_bell(a)
        self.assertIn(TEXTS['seller_accepted'], a.content())
        self.assertIn(TEXTS['ready_for_handover'], a.content())
        self._journey_shot(a, '16-buyer-notifications')

        open_buyer_order(a, order_happy.id)
        accepted_html = a.content()
        self.assertIn('اطلاعات تحویل', accepted_html)
        self.assertIn(JOURNEY_DELIVERY_INSTRUCTIONS, accepted_html)
        self._submit_and_wait(
            a, a.locator(f'form[action="/orders/{order_happy.id}/received/"] button')
        )
        order_happy.refresh_from_db()
        self.assertEqual(order_happy.order_status, 'completed')
        self.assertEqual(order_happy.settlement_status, 'credited')
        self.assertIn('تکمیل شده', a.locator('.order-guidance').inner_text())
        wallet_after = get_wallet(b_user.id)
        self.assertEqual(wallet_after['pending'], 0)
        self.assertEqual(wallet_after['available'], seller_net_s)
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(b_user.id))
        self._journey_shot(a, '17-buyer-order-completed')

        self._account_menu_link(b, '/sell/wallet/')
        sales_history = b.locator('#sales-history').inner_text()
        self.assertIn(order_happy.order_number, sales_history)
        self.assertIn(JOURNEY_A_NAME, sales_history)
        self.assertNotIn(JOURNEY_A_PHONE, sales_history)
        self.assertNotIn(JOURNEY_A_PHONE, b.content())
        self._journey_shot(b, '18-seller-wallet-sales')
        self._account_menu_link(b, '/sell/sales/')
        sales_page = b.content()
        self.assertIn(order_happy.order_number, sales_page)
        self.assertIn(JOURNEY_A_NAME, sales_page)
        self.assertNotIn(JOURNEY_A_PHONE, sales_page)

        # ------------------------------------------------------------------
        # 5. Payout: B submits fake identity + IBAN, admin approves, B asks
        #    for the full available amount, admin marks it paid; secrets stay
        #    masked on the seller pages.
        # ------------------------------------------------------------------
        self._account_menu_link(b, '/sell/wallet/')
        b.fill('#legal_name', FAKE_LEGAL_NAME)
        b.fill('#national_id', FAKE_NATIONAL_ID)
        b.fill('#iban', FAKE_IBAN)
        self._submit_and_wait(
            b, b.locator('form[action="/sell/wallet/payout-details/"] button')
        )
        self.assertEqual(
            SellerProfile.objects.get(user_id=b_user.id).payout_details_status,
            DETAILS_PENDING,
        )
        details_html = b.content()
        self.assertIn(mask_iban(FAKE_IBAN), details_html)
        self.assertIn(mask_national_id(FAKE_NATIONAL_ID), details_html)
        self.assertNotIn(FAKE_IBAN, details_html)
        self.assertNotIn(FAKE_NATIONAL_ID, details_html)
        self._journey_shot(b, '19-seller-payout-details')

        self._account_menu_link(admin, '/manage/payouts/')
        details_form = admin.locator(
            f'form[action="/manage/payouts/details/{b_user.id}/approve/"]'
        )
        details_form.locator('input[name="reason"]').fill('تأیید اطلاعات آزمایشی')
        self._submit_and_wait(admin, details_form.locator('button[type=submit]'))
        self.assertEqual(
            SellerProfile.objects.get(user_id=b_user.id).payout_details_status,
            DETAILS_APPROVED,
        )

        self._account_menu_link(b, '/sell/wallet/')
        available = get_wallet(b_user.id)['available']
        self.assertEqual(available, seller_net_s)
        b.fill('#amount', str(available))
        self._submit_and_wait(
            b, b.locator('form[action="/sell/wallet/payouts/request/"] button')
        )
        payout = PayoutRequest.objects.get(seller_id=b_user.id)
        self.assertEqual(payout.status, STATUS_REQUESTED)
        self.assertEqual(payout.amount, available)
        self.assertTrue(payout.payout_ref.startswith('PO-'))
        wallet_hold = get_wallet(b_user.id)
        self.assertEqual(wallet_hold['available'], 0)
        self.assertEqual(wallet_hold['payout_hold'], available)
        self._journey_shot(b, '20-seller-payout-requested')

        self._account_menu_link(admin, '/manage/payouts/')
        paid_form = admin.locator(
            f'form[action="/manage/payouts/{payout.id}/mark-paid/"]'
        )
        paid_form.locator(f'#bank-reference-{payout.id}').fill(JOURNEY_BANK_REF)
        self._submit_and_wait(admin, paid_form.locator('button[type=submit]'))
        payout.refresh_from_db()
        self.assertEqual(payout.status, STATUS_PAID)
        self.assertEqual(payout.bank_reference, JOURNEY_BANK_REF)
        wallet_paid = get_wallet(b_user.id)
        self.assertEqual(wallet_paid['available'], 0)
        self.assertEqual(wallet_paid['payout_hold'], 0)
        self.assertEqual(wallet_paid['lifetime_paid_out'], available)
        self.assertTrue(ledger_is_balanced())

        self._account_menu_link(b, '/sell/wallet/')
        paid_html = b.content()
        self.assertIn(payout.payout_ref, paid_html)
        self.assertIn(JOURNEY_BANK_REF, paid_html)
        self.assertIn(mask_iban(FAKE_IBAN), paid_html)
        self.assertNotIn(FAKE_IBAN, paid_html)
        self.assertNotIn(FAKE_NATIONAL_ID, paid_html)
        self._journey_shot(b, '21-seller-paid-out')

        # ------------------------------------------------------------------
        # 6a. Failure flow: seller rejects; the refund stays pending until the
        #     admin runs the real jobs from Demo Controls, then completes.
        # ------------------------------------------------------------------
        self._buy_product(a, product, scenario='S1')
        order_rej = Order.objects.filter(buyer_id=a_user.id).latest('id')
        order_rej.refresh_from_db()
        self.assertEqual(order_rej.order_status, 'awaiting_seller')
        self.assertEqual(order_rej.payment_status, 'paid')

        self._account_menu_link(b, '/sell/orders/')
        self.assertIn(order_rej.order_number, b.content())
        b.fill(f'#reject-reason-{order_rej.id}', 'ناموجود شد')
        self._submit_and_wait(
            b, b.locator(f'form[action="/sell/orders/{order_rej.id}/reject/"] button')
        )
        order_rej.refresh_from_db()
        self.assertEqual(order_rej.order_status, 'rejected')
        self.assertEqual(order_rej.payment_status, 'refund_pending')
        self.assertNotIn(order_rej.order_number, b.locator('main').inner_text())

        self._account_menu_link(admin, '/demo/controls/')
        self._submit_and_wait(
            admin, admin.locator('form[action="/demo/controls/run-jobs/"] button')
        )
        self.assertIn('/demo/controls/', admin.url)
        order_rej.refresh_from_db()
        self.assertEqual(order_rej.order_status, 'rejected')
        self.assertEqual(order_rej.payment_status, 'refunded')
        self.assertTrue(ledger_is_balanced())

        self._open_bell(a)
        a_html = a.content()
        self.assertIn(TEXTS['order_rejected'], a_html)
        self.assertIn(TEXTS['refund_pending'], a_html)
        self.assertIn(TEXTS['refund_completed'], a_html)
        self._journey_shot(a, '22-buyer-refund-notifications')

        open_buyer_order(a, order_rej.id)
        rejected_alert = a.locator('.order-status-alert.status-rejected')
        self.assertEqual(
            rejected_alert.inner_text().strip(),
            'فروشنده سفارش را رد کرد و مبلغ به‌طور کامل بازپرداخت شد.',
        )
        self._journey_shot(a, '23-buyer-order-rejected-refunded')

        # ------------------------------------------------------------------
        # 6b. Failure flow: buyer closes the mock gateway without paying
        #     (S4); the order stays pending_payment with an active reservation
        #     and the buyer sees the payment-step guidance/countdown.
        # ------------------------------------------------------------------
        a.goto(base + f'/products/{product.id}/')
        self._submit_and_wait(
            a, a.locator('form[action="/cart/items/add/"] button[type=submit]')
        )
        self.assertIn('/cart/', a.url)
        self._submit_and_wait(a, a.locator('a[href="/checkout/"]'))
        self.assertIn('/checkout/', a.url)
        self._submit_and_wait(a, a.locator('#pay-btn'))
        self.assertIn('/mock-gateway/pay/', a.url)
        a.locator('button[name="scenario"][value="S4"]').last.click()
        a.wait_for_selector(
            'p[role="status"]:has-text("پنجره پرداخت بسته شد؛ به فروشگاه اطلاعی داده نشد.")'
        )
        self.assertIn('/mock-gateway/pay/', a.url)
        order_unpaid = Order.objects.filter(buyer_id=a_user.id).latest('id')
        order_unpaid.refresh_from_db()
        self.assertEqual(order_unpaid.store_id, store.id)
        self.assertEqual(order_unpaid.order_status, 'pending_payment')
        self.assertEqual(order_unpaid.payment_status, 'initiated')
        self.assertTrue(
            StockReservation.objects.filter(
                order_item_id__in=OrderItem.objects.filter(
                    order_id=order_unpaid.id
                ).values('id'),
                status='active',
            ).exists()
        )

        self._account_menu_link(a, '/orders/')
        self.assertIn(order_unpaid.order_number, a.content())
        self.assertIn('در انتظار پرداخت', a.content())
        self._submit_and_wait(
            a, a.locator(f'a[href="/orders/{order_unpaid.id}/"]')
        )
        self.assertEqual(
            a.locator('.progress-step.is-current .step-label').inner_text().strip(),
            'پرداخت',
        )
        self.assertIn(
            'هنوز پرداختی انجام نشده است', a.locator('.order-guidance').inner_text()
        )
        unpaid_countdown = a.locator('.sla-countdown[data-countdown]')
        self.assertTrue(unpaid_countdown.is_visible())
        a.wait_for_function(
            "() => { const n = document.querySelector('.sla-countdown[data-countdown]');"
            " return !!n && n.textContent.includes('ثانیه'); }"
        )
        self._journey_shot(a, '24-buyer-order-unpaid')

        # ------------------------------------------------------------------
        # 6c. Failure flow: seller misses the SLA. The admin lowers the seller
        #     SLA through Demo Controls, the test backdates only that order's
        #     deadline in the DB, the jobs cancel + refund it, then the timer
        #     is restored through the UI.
        # ------------------------------------------------------------------
        self._account_menu_link(admin, '/demo/controls/')
        ttl_value = admin.locator('#id_reservation_ttl_min').input_value()
        admin.locator('#id_seller_sla_min').fill('1')
        auto_value = admin.locator('#id_auto_complete_min').input_value()
        self._submit_and_wait(
            admin, admin.locator('form[action="/demo/controls/timers/"] button')
        )
        self.assertIn('تایمرهای نمایش ذخیره شدند.', admin.content())
        self.assertEqual(admin.locator('#id_seller_sla_min').input_value(), '1')

        self._buy_product(a, product, scenario='S1')
        order_sla = Order.objects.filter(buyer_id=a_user.id).latest('id')
        order_sla.refresh_from_db()
        self.assertEqual(order_sla.store_id, store.id)
        self.assertEqual(order_sla.order_status, 'awaiting_seller')
        self.assertEqual(order_sla.payment_status, 'paid')
        self.assertIsNotNone(order_sla.sla_deadline_at)
        # Test-only time backdating after the timer was set via the real UI.
        Order.objects.filter(pk=order_sla.id).update(
            sla_deadline_at=timezone.now() - timedelta(minutes=1)
        )

        self._account_menu_link(admin, '/demo/controls/')
        self._submit_and_wait(
            admin, admin.locator('form[action="/demo/controls/run-jobs/"] button')
        )
        order_sla.refresh_from_db()
        self.assertEqual(order_sla.order_status, 'cancelled')
        self.assertEqual(order_sla.payment_status, 'refunded')
        self.assertTrue(ledger_is_balanced())

        self._open_bell(a)
        sla_notifications = a.content()
        self.assertIn(TEXTS['order_cancelled'], sla_notifications)
        self.assertIn(TEXTS['refund_pending'], sla_notifications)
        self.assertIn(TEXTS['refund_completed'], sla_notifications)
        self._journey_shot(a, '25-buyer-cancel-notifications')

        open_buyer_order(a, order_sla.id)
        cancelled_alert = a.locator('.order-status-alert.status-cancelled')
        self.assertEqual(
            cancelled_alert.inner_text().strip(),
            'این سفارش لغو شد و مبلغ به‌طور کامل بازپرداخت شد.',
        )
        self._journey_shot(a, '26-buyer-order-cancelled-refunded')

        # Restore the seller SLA timer via Demo Controls.
        self._account_menu_link(admin, '/demo/controls/')
        admin.locator('#id_reservation_ttl_min').fill(ttl_value)
        admin.locator('#id_seller_sla_min').fill('5')
        admin.locator('#id_auto_complete_min').fill(auto_value)
        self._submit_and_wait(
            admin, admin.locator('form[action="/demo/controls/timers/"] button')
        )
        self.assertIn('تایمرهای نمایش ذخیره شدند.', admin.content())
        self.assertEqual(admin.locator('#id_seller_sla_min').input_value(), '5')

        # ------------------------------------------------------------------
        # 6d. Failure flow: buyer already paid and then adds the same product
        #     to the cart again; seller deactivates the store midway. New
        #     purchase is blocked in cart/checkout and on the server, while
        #     the paid order still goes accept -> ready -> received.
        # ------------------------------------------------------------------
        self._buy_product(a, product, scenario='S1')
        order_deact = Order.objects.filter(buyer_id=a_user.id).latest('id')
        order_deact.refresh_from_db()
        self.assertEqual(order_deact.store_id, store.id)
        self.assertEqual(order_deact.order_status, 'awaiting_seller')
        self.assertEqual(order_deact.payment_status, 'paid')

        a.goto(base + f'/products/{product.id}/')
        self._submit_and_wait(
            a, a.locator('form[action="/cart/items/add/"] button[type=submit]')
        )
        self.assertIn('/cart/', a.url)
        self.assertIn(JOURNEY_PRODUCT_NAME, a.content())

        self._account_menu_link(b, '/sell/store/')
        b.locator('#deactivate-store-panel summary').click()
        self._submit_and_wait(
            b,
            b.locator('#deactivate-store-panel form button[type=submit]'),
        )
        self.assertIn('فروشگاه غیرفعال شد', b.content())
        store.refresh_from_db()
        self.assertEqual(store.status, 'inactive')
        self._journey_shot(b, '27-seller-store-deactivated')

        a.goto(base + '/')
        home_after = a.content()
        self.assertNotIn(f'/products/{product.id}/', home_after)
        self.assertNotIn(JOURNEY_PRODUCT_NAME, home_after)
        a.goto(base + f'/categories/{category.id}/')
        self.assertNotIn(JOURNEY_STORE_NAME, a.content())
        a.goto(base + '/search/?q=' + quote(JOURNEY_PRODUCT_NAME))
        self.assertNotIn(f'/products/{product.id}/', a.content())
        self.assertEqual(
            a_context.request.get(base + f'/products/{product.id}/').status, 404
        )
        self.assertEqual(
            anon_context.request.get(base + f'/products/{product.id}/').status, 404
        )

        a.locator('nav.navbar a[href="/cart/"]').click()
        a.wait_for_url('**/cart/')
        cart_html = a.content()
        self.assertIn('ناموجود یا موجودی ناکافی', cart_html)
        cart_alert = a.locator('[role="alert"]')
        self.assertIn(
            'یک یا چند قلم سبد خرید دیگر قابل خرید نیست', cart_alert.inner_text()
        )
        self._journey_shot(a, '28-buyer-cart-unavailable')

        self._submit_and_wait(a, a.locator('a[href="/checkout/"]'))
        self.assertIn('/checkout/', a.url)
        self.assertIn(
            'یک یا چند قلم دیگر قابل خرید نیست و پرداخت مسدود است.',
            a.locator('[role="alert"]').inner_text(),
        )
        self._journey_shot(a, '29-buyer-checkout-blocked')

        orders_before = Order.objects.filter(buyer_id=a_user.id).count()
        self._submit_and_wait(a, a.locator('#pay-btn'))
        self.assertIn('/checkout/', a.url)
        self.assertIn(
            'یکی از اقلام دیگر در دسترس نیست؛ سبد را بررسی کنید.', a.content()
        )
        self.assertEqual(
            Order.objects.filter(buyer_id=a_user.id).count(), orders_before
        )

        # The paid order placed before deactivation still completes normally.
        self._account_menu_link(b, '/sell/orders/')
        self.assertIn(order_deact.order_number, b.content())
        self._submit_and_wait(
            b, b.locator(f'form[action="/sell/orders/{order_deact.id}/accept/"] button')
        )
        order_deact.refresh_from_db()
        self.assertEqual(order_deact.order_status, 'accepted')
        self._submit_and_wait(
            b, b.locator(f'form[action="/sell/orders/{order_deact.id}/ready/"] button')
        )
        order_deact.refresh_from_db()
        self.assertEqual(order_deact.order_status, 'ready_for_handover')

        open_buyer_order(a, order_deact.id)
        deact_detail = a.content()
        self.assertIn('اطلاعات تحویل', deact_detail)
        self.assertIn(JOURNEY_DELIVERY_INSTRUCTIONS, deact_detail)
        self._submit_and_wait(
            a, a.locator(f'form[action="/orders/{order_deact.id}/received/"] button')
        )
        order_deact.refresh_from_db()
        self.assertEqual(order_deact.order_status, 'completed')
        self.assertEqual(order_deact.settlement_status, 'credited')
        self._journey_shot(a, '30-buyer-order-completed-after-deactivation')

        wallet_final = get_wallet(b_user.id)
        self.assertEqual(wallet_final['pending'], 0)
        self.assertEqual(wallet_final['payout_hold'], 0)
        self.assertEqual(wallet_final['available'], order_deact.seller_net_s)
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(b_user.id))

        self._account_menu_link(b, '/sell/wallet/')
        final_history = b.locator('#sales-history').inner_text()
        self.assertIn(order_deact.order_number, final_history)
        self.assertIn(JOURNEY_A_NAME, final_history)
        self.assertNotIn(JOURNEY_A_PHONE, final_history)
        self.assertNotIn(JOURNEY_A_PHONE, b.content())
        self._journey_shot(b, '31-seller-wallet-final')

        self._assert_no_console_errors(a, 'journey-buyer')
        self._assert_no_console_errors(b, 'journey-seller')
        self._assert_no_console_errors(admin, 'journey-admin')
        self._assert_no_console_errors(anon, 'journey-anon')
