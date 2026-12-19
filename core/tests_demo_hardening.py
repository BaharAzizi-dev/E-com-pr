"""Phase 10 step 3: demo hardening automation (mock mode only).

This module adds the checks a live demo needs, without adding product features:

* the PRD 12.7 automated walk-through is repeated ten times in a row, each run
  ending in the real one-click reset, so every run starts from the fresh reset
  state;
* the refund part of the demo is repeated for every ``MOCK_REFUND_MODE``
  (``success``, ``delayed``, ``fail``) including the delayed confirmation and
  the admin retry of a failed refund;
* a scheduler-not-running walk-through proves the pages stay honest and the
  runbook says what to do;
* missing payout-encryption-key, stale session after reset, two concurrent
  resets, double-clicked POST buttons and browser-Back-after-payment failure
  cases are covered (the browser Back click itself is in
  ``core/browser_checks.py``);
* a cold-start check creates a throw-away PostgreSQL database, migrates and
  seeds it, starts real ``runserver`` and ``run_scheduler`` subprocesses and
  drives the demo over HTTP only (no ORM, no Django test client shortcuts).

All money still moves only through the real services. Test identities, IBANs,
national IDs and keys are obviously fake and never printed.
"""
import io
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.cookiejar import CookieJar
from io import StringIO
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import psycopg
from cryptography.fernet import Fernet
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import (
    Client,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from cart.services import cart_summary
from catalog.models import Category, ProductImage, SellerProfile
from core.demo_reset import (
    DELETE_ORDER,
    _append_only_triggers_temporarily_disabled,
    _restore_system_settings,
)
from core.models import AuditLog, Product, Store, User
from core.settings_reader import get_system_setting
from ledger.models import LedgerTransaction
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from orders.models import Order, Payment
from refunds.models import Refund
from refunds.services import poll_refunds
from wallet.crypto import KEY_ENV, encryption_key_status
from wallet.models import PayoutRequest
from wallet.services import STATUS_PAID, STATUS_REQUESTED, get_wallet
from wallet.support import create_paid_order, valid_iban

ADMIN_PHONE = '09000000000'
SECOND_ADMIN_PHONE = '09000000009'
SELLER_PHONE = '09000000011'
BUYER_PHONE = '09000000001'
PENDING_SELLER_PHONE = '09000000013'
FAKE_NATIONAL_ID = '0012345678'
FAKE_LEGAL_NAME = 'فروشنده نمایشی آزمون سخت‌سازی'
FAKE_IBAN = valid_iban('0011223344556677889900')
FAKE_REASON = 'بررسی آزمون سخت‌سازی نمایش'
RUNBOOK = Path(__file__).resolve().parent.parent / 'DEMO_RUNBOOK.md'


def path_of(location):
    parsed = urllib.parse.urlsplit(str(location))
    return parsed.path + (f'?{parsed.query}' if parsed.query else '')


def _clear_demo_world():
    """Delete only this project's domain rows, safely, for committed tests."""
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


def _assert_triggers_enabled(testcase):
    with connection.cursor() as cur:
        cur.execute(
            "SELECT c.relname, t.tgenabled FROM pg_trigger t "
            'JOIN pg_class c ON c.oid = t.tgrelid '
            "WHERE NOT t.tgisinternal AND c.relname IN "
            "('ledger_entry','ledger_transaction','audit_log')"
        )
        rows = cur.fetchall()
    testcase.assertGreaterEqual(len(rows), 8, rows)
    testcase.assertTrue(all(enabled == 'O' for _table, enabled in rows), rows)


class DemoHardeningBase(TestCase):
    """Seeded mock demo world with a runtime-only fake Fernet key."""

    def setUp(self):
        self._old_key = os.environ.get(KEY_ENV)
        os.environ[KEY_ENV] = Fernet.generate_key().decode('ascii')
        call_command('seed_demo', stdout=StringIO())

    def tearDown(self):
        if self._old_key is None:
            os.environ.pop(KEY_ENV, None)
        else:
            os.environ[KEY_ENV] = self._old_key

    def login(self, phone):
        client = Client()
        client.force_login(User.objects.get(phone=phone))
        return client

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
        verify = client.post(
            '/accounts/otp/verify/',
            {'phone': phone, 'code': match.group(1)},
            REMOTE_ADDR='127.0.0.1',
        )
        self.assertEqual(verify.status_code, 302)
        return client

    def checkout_and_pay(self, client, buyer, product, *, scenario='S1', key=None):
        add = client.post(
            reverse('cart_add'), {'product_id': product.id, 'qty': '1'}
        )
        self.assertEqual(add.status_code, 302)
        summary = cart_summary(buyer.id)
        page = client.get(reverse('checkout'))
        self.assertEqual(page.status_code, 200)
        match = re.search(
            r'name="idempotency_key" value="([^"]+)"', page.content.decode()
        )
        self.assertIsNotNone(match)
        start = client.post(
            reverse('checkout_start'),
            {
                'idempotency_key': key or match.group(1),
                'displayed_subtotal': str(summary['subtotal_p']),
                'displayed_amount': str(summary['amount_a']),
                'delivery_note': 'نشانی تحویل آزمایشی سخت‌سازی',
            },
        )
        self.assertEqual(start.status_code, 302)
        order = Order.objects.filter(buyer_id=buyer.id).latest('id')
        payment = order.payments.latest('id')
        pay_path = path_of(start['Location'])
        self.assertEqual(pay_path, reverse('mock_gateway_pay', args=[payment.authority]))
        pay_page = client.get(pay_path)
        self.assertEqual(pay_page.status_code, 200)
        paid = client.post(pay_path, {'scenario': scenario})
        return order, payment, pay_path, paid

    def assert_fresh_seed(self):
        self.assertEqual(User.objects.count(), 8)
        self.assertEqual(Category.objects.count(), 4)
        self.assertEqual(Product.objects.count(), 8)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(PayoutRequest.objects.count(), 0)
        self.assertEqual(Refund.objects.count(), 0)
        self.assertEqual(get_system_setting('commission_bps'), 500)
        seller = User.objects.get(phone=SELLER_PHONE)
        wallet = get_wallet(seller.id)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertGreater(wallet['available'], 500_000)
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(all(wallet_matches_ledger(user.id) for user in User.objects.all()))
        _assert_triggers_enabled(self)


@override_settings(PAYMENT_MODE='mock')
class RepeatedDemoWalkthroughTests(DemoHardeningBase):
    def test_prd_12_7_walkthrough_ten_consecutive_fresh_reset_runs(self):
        # Reuse the exact Phase 9 walk-through body (same assertions, same real
        # services) without duplicating it. Each run creates a new order, pays,
        # fulfils, pays out, checks the forged callback and ends with the real
        # one-click reset; the next run therefore starts from the fresh reset
        # state. Failures keep the run number in the subTest name.
        from core.tests_demo_walkthrough import Prd127DemoWalkthroughTests

        for run_number in range(1, 11):
            with self.subTest(walkthrough_run=run_number):
                Prd127DemoWalkthroughTests.test_prd_12_7_full_demo_walkthrough_real_services_and_reset(
                    self
                )
                self.assert_fresh_seed()


@override_settings(PAYMENT_MODE='mock')
class RefundModeDemoRunsTests(DemoHardeningBase):
    def _reject_paid_order(self, seller, order):
        response = seller.post(
            reverse('seller_order_action', args=[order.id, 'reject']),
            {'reason': 'آزمون حالت بازپرداخت نمایش'},
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'rejected')
        self.assertEqual(order.payment_status, 'refund_pending')

    def _reset(self, admin):
        response = admin.post(
            reverse('demo_reset'),
            {
                'confirmation': 'RESET-DEMO',
                'reason': 'پایان آزمون حالت بازپرداخت',
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'داده‌های نمایشی بازنشانی')
        self.assert_fresh_seed()

    def test_refund_demo_runs_for_every_mock_refund_mode(self):
        product_name = 'روغن آرگان مو'

        for mode in ('success', 'delayed', 'fail'):
            with self.subTest(refund_mode=mode):
                # Every reset recreates the users, so these must be re-read and
                # the seller/admin sessions re-established for each mode.
                buyer = User.objects.get(phone=BUYER_PHONE)
                seller_user = User.objects.get(phone=SELLER_PHONE)
                admin = self.login(ADMIN_PHONE)
                seller = self.login(SELLER_PHONE)
                product = Product.objects.get(name=product_name)
                order = create_paid_order(
                    buyer, product, key=f'refund-mode-{mode}-{uuid.uuid4().hex}'
                )
                self._reject_paid_order(seller, order)

                with patch.dict(os.environ, {'MOCK_REFUND_MODE': mode}):
                    result = poll_refunds(threshold_seconds=0)
                self.assertEqual(len(result['started']), 1)
                order.refresh_from_db()
                refund = Refund.objects.get(order_id=order.id)

                if mode == 'success':
                    self.assertEqual(order.payment_status, 'refunded')
                    self.assertEqual(refund.status, 'success')
                    self.assertTrue(refund.provider_ref)
                    self.assertTrue(ledger_is_balanced())
                    self.assertTrue(wallet_matches_ledger(seller_user.id))
                elif mode == 'delayed':
                    self.assertEqual(order.payment_status, 'refund_pending')
                    self.assertEqual(refund.status, 'pending')
                    self.assertFalse(refund.provider_ref)
                    # Move only the mock gateway's due moment into the past:
                    # no money or order row is hand-edited.
                    with connection.cursor() as cur:
                        cur.execute(
                            'UPDATE mock_gateway.mock_transaction '
                            "SET refunded_at = now() - interval '1 second' "
                            'WHERE ref_id = %s',
                            [Payment.objects.get(order_id=order.id, status='paid').ref_id],
                        )
                    with patch.dict(os.environ, {'MOCK_REFUND_MODE': mode}):
                        second = poll_refunds(threshold_seconds=0)
                    self.assertEqual(len(second['finished']), 1)
                    order.refresh_from_db()
                    refund.refresh_from_db()
                    self.assertEqual(order.payment_status, 'refunded')
                    self.assertEqual(refund.status, 'success')
                    self.assertTrue(refund.provider_ref)
                    self.assertTrue(ledger_is_balanced())
                else:
                    self.assertEqual(order.payment_status, 'refund_failed')
                    self.assertEqual(refund.status, 'failed')
                    queue = admin.get(reverse('admin_refund_failed'))
                    self.assertEqual(queue.status_code, 200)
                    self.assertIn(order.order_number, queue.content.decode())
                    with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
                        retry = admin.post(
                            reverse('admin_refund_retry', args=[refund.id]),
                            {'reason': 'تلاش دوباره پس از تغییر حالت آزمایشی'},
                        )
                    self.assertEqual(retry.status_code, 302)
                    order.refresh_from_db()
                    refund.refresh_from_db()
                    self.assertEqual(order.payment_status, 'refunded')
                    self.assertEqual(refund.status, 'success')
                    self.assertTrue(ledger_is_balanced())

                self._reset(admin)


@override_settings(PAYMENT_MODE='mock')
class SchedulerNotRunningTests(DemoHardeningBase):
    def test_s5_page_stays_honest_and_runbook_has_recovery_steps(self):
        buyer = User.objects.get(phone=BUYER_PHONE)
        buyer_client = self.login(BUYER_PHONE)
        product = Product.objects.get(name='کرم مرطوب‌کننده گلاب')
        order, payment, _pay_path, response = self.checkout_and_pay(
            buyer_client, buyer, product, scenario='S5'
        )

        # No scheduler is running in this test. The gateway paid but no callback
        # happened, so the shop must keep the honest pending state.
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payment.status, 'initiated')
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'initiated')
        detail = buyer_client.get(reverse('buyer_order_detail', args=[order.id]))
        self.assertEqual(detail.status_code, 200)
        html = detail.content.decode()
        self.assertIn('آغازشده', html)
        self.assertNotIn('پرداخت‌شده', html)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payment_paid', ref_type='order', ref_id=order.id
            ).count(),
            0,
        )

        runbook = RUNBOOK.read_text(encoding='utf-8')
        self.assertIn('scheduler', runbook.lower())
        self.assertIn('Run jobs now', runbook)
        self.assertIn('/demo/controls/', runbook)

        # The documented manual recovery is the real Run jobs now button. The
        # reconciliation job only considers payments older than 5 minutes.
        Payment.objects.filter(pk=payment.id).update(
            created_at=timezone.now() - timedelta(minutes=6)
        )
        admin = self.login(ADMIN_PHONE)
        run_now = admin.post(reverse('demo_run_jobs'), follow=True)
        self.assertEqual(run_now.status_code, 200)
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
        self.assertTrue(ledger_is_balanced())


@override_settings(PAYMENT_MODE='mock')
class MissingPayoutKeyFailureTests(DemoHardeningBase):
    def test_missing_key_shows_clear_message_and_never_crashes(self):
        seller = self.login(SELLER_PHONE)
        admin = self.login(ADMIN_PHONE)
        with patch.dict(os.environ, {KEY_ENV: ''}):
            self.assertEqual(encryption_key_status(), 'missing')
            wallet = seller.get(reverse('seller_wallet'))
            self.assertEqual(wallet.status_code, 200)
            wallet_html = wallet.content.decode()
            self.assertIn('PAYOUT_ENCRYPTION_KEY', wallet_html)
            self.assertIn('رمزنگاری اطلاعات پرداخت', wallet_html)

            queue = admin.get(reverse('admin_payouts'))
            self.assertEqual(queue.status_code, 200)
            self.assertIn('PAYOUT_ENCRYPTION_KEY', queue.content.decode())

            submit = seller.post(
                reverse('wallet_payout_details'),
                {
                    'legal_name': FAKE_LEGAL_NAME,
                    'national_id': FAKE_NATIONAL_ID,
                    'iban': FAKE_IBAN,
                },
                follow=True,
            )
            self.assertEqual(submit.status_code, 200)
            submit_html = submit.content.decode()
            self.assertIn('PAYOUT_ENCRYPTION_KEY', submit_html)
            self.assertNotIn(FAKE_IBAN, submit_html)
            self.assertNotIn(FAKE_NATIONAL_ID, submit_html)
        profile = SellerProfile.objects.get(user__phone=SELLER_PHONE)
        self.assertEqual(profile.payout_details_status, 'none')


@override_settings(PAYMENT_MODE='mock')
class StaleSessionAfterResetTests(DemoHardeningBase):
    def test_audit_write_for_deleted_actor_records_event_with_null_actor(self):
        from core.audit import write_audit

        missing_id = User.objects.order_by('-id').first().id + 1000
        write_audit(missing_id, 'security.role_mismatch')
        row = AuditLog.objects.filter(action='security.role_mismatch').latest('id')
        self.assertIsNone(row.actor_user_id)

    def test_old_admin_session_after_another_admin_resets(self):
        stale = self.login(ADMIN_PHONE)
        other = self.login(SECOND_ADMIN_PHONE)

        reset = other.post(
            reverse('demo_reset'),
            {
                'confirmation': 'RESET-DEMO',
                'reason': 'بازنشانی توسط مدیر دوم در تب دیگر',
            },
            follow=True,
        )
        self.assertEqual(reset.status_code, 200)
        self.assertContains(reset, 'داده‌های نمایشی بازنشانی')
        # The second tab stays logged in on the recreated admin account.
        self.assertEqual(other.get(reverse('demo_controls')).status_code, 200)

        # The first tab still carries the pre-reset session cookie: its user no
        # longer exists. Every response must be a clean 404/302, never a 500.
        self.assertEqual(stale.get(reverse('demo_controls')).status_code, 404)
        self.assertEqual(stale.get('/manage/reports/').status_code, 302)
        refused = stale.post(
            reverse('demo_reset'),
            {
                'confirmation': 'RESET-DEMO',
                'reason': 'تلاش با نشست کهنه پس از بازنشانی',
            },
        )
        self.assertEqual(refused.status_code, 404)
        self.assertEqual(AuditLog.objects.filter(action='demo.reset').count(), 1)
        self.assert_fresh_seed()

        # Re-login through the real OTP flow works and the new session is fine.
        fresh = self.login_via_dev_inbox(ADMIN_PHONE)
        self.assertEqual(fresh.get(reverse('demo_controls')).status_code, 200)
        self.assertEqual(
            fresh.post(reverse('demo_set_scenario'), {'scenario': 'S2'}).status_code,
            302,
        )
        self.assert_fresh_seed()


@override_settings(PAYMENT_MODE='mock')
class BrowserBackAfterPaymentTests(DemoHardeningBase):
    def test_back_to_pay_page_after_payment_cannot_pay_twice(self):
        buyer = User.objects.get(phone=BUYER_PHONE)
        buyer_client = self.login(BUYER_PHONE)
        product = Product.objects.get(name='کرم مرطوب‌کننده گلاب')
        order, payment, pay_path, paid = self.checkout_and_pay(
            buyer_client, buyer, product, scenario='S1'
        )
        self.assertEqual(paid.status_code, 302)
        callback = buyer_client.get(path_of(paid['Location']))
        self.assertEqual(callback.status_code, 200)
        self.assertContains(callback, 'پرداخت با موفقیت انجام شد.')
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        ledger_count = LedgerTransaction.objects.count()

        # What a browser Back button asks for: the same pay URL again.
        back_page = buyer_client.get(pay_path)
        self.assertEqual(back_page.status_code, 200)
        html = back_page.content.decode()
        self.assertNotIn('name="scenario"', html)
        self.assertIn('قبلاً', html)
        # Even a stale page that posts again is refused by the gateway and the
        # app does not credit a second time.
        again = buyer_client.post(pay_path, {'scenario': 'S1'})
        self.assertEqual(again.status_code, 400)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(LedgerTransaction.objects.count(), ledger_count)
        self.assertEqual(
            order.payments.filter(status='paid').count(), 1
        )
        self.assertTrue(ledger_is_balanced())


@override_settings(PAYMENT_MODE='mock')
class ConcurrentAdminResetTests(TransactionTestCase):
    """Two admin tabs reset at the same moment: one final fresh world."""

    def setUp(self):
        _clear_demo_world()
        self._old_key = os.environ.get(KEY_ENV)
        os.environ[KEY_ENV] = Fernet.generate_key().decode('ascii')
        call_command('seed_demo', stdout=StringIO())

    def tearDown(self):
        try:
            _clear_demo_world()
        finally:
            if self._old_key is None:
                os.environ.pop(KEY_ENV, None)
            else:
                os.environ[KEY_ENV] = self._old_key

    def test_two_admins_reset_at_the_same_time_one_consistent_seed(self):
        first = Client()
        first.force_login(User.objects.get(phone=ADMIN_PHONE))
        second = Client()
        second.force_login(User.objects.get(phone=SECOND_ADMIN_PHONE))
        barrier = Barrier(2)
        url = reverse('demo_reset')

        def click(client, reason):
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                response = client.post(
                    url,
                    {'confirmation': 'RESET-DEMO', 'reason': reason},
                )
                return response.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(click, first, 'بازنشانی هم‌زمان تب اول'),
                pool.submit(click, second, 'بازنشانی هم‌زمان تب دوم'),
            ]
            codes = [future.result(timeout=120) for future in futures]

        self.assertIn(302, codes)
        self.assertTrue(set(codes) <= {302, 404}, codes)
        self.assertEqual(User.objects.count(), 8)
        self.assertEqual(Category.objects.count(), 4)
        self.assertEqual(Product.objects.count(), 8)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(PayoutRequest.objects.count(), 0)
        self.assertEqual(Refund.objects.count(), 0)
        self.assertEqual(AuditLog.objects.filter(action='demo.reset').count(), 1)
        reset_audit = AuditLog.objects.get(action='demo.reset')
        self.assertIn(
            reset_audit.actor_user_id,
            set(User.objects.values_list('id', flat=True)),
        )
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(
            all(wallet_matches_ledger(user.id) for user in User.objects.all())
        )
        _assert_triggers_enabled(self)


@override_settings(PAYMENT_MODE='mock')
class DoubleClickEveryPostButtonTests(DemoHardeningBase):
    """Step 3: every POST button is safe when the same submission arrives twice.

    The helper submits the exact same form data twice. A double-clicked button
    must not 500, must not create duplicate rows/ledger postings, and must
    leave the same consistent state. One-shot hidden tokens are read from the
    rendered form for the simple create forms; money/order forms rely on their
    real idempotency keys, row locks and state checks.
    """

    def token(self, html, name='once_token'):
        match = re.search(rf'name="{name}" value="([^"]+)"', html)
        self.assertIsNotNone(match, f'{name} missing from rendered form')
        return match.group(1)

    def double_post(self, client, url, data, *, follow=False):
        first = client.post(url, data, follow=follow)
        second = client.post(url, data, follow=follow)
        self.assertLess(first.status_code, 500, f'first {url}')
        self.assertLess(second.status_code, 500, f'second {url}')
        return first, second

    def test_otp_login_session_and_logout_post_buttons(self):
        client = Client()
        for _ in range(2):
            response = client.post(
                reverse('otp_request'), {'phone': ADMIN_PHONE},
                REMOTE_ADDR='127.0.0.1',
            )
            self.assertEqual(response.status_code, 200)
        inbox = client.get('/dev/inbox/').content.decode()
        codes = re.findall(
            rf'<tr><td>\d+</td><td>{re.escape(ADMIN_PHONE)}</td><td>(\d{{6}})</td>',
            inbox,
        )
        self.assertTrue(codes)
        verify_data = {'phone': ADMIN_PHONE, 'code': codes[0]}
        first = client.post(
            reverse('otp_verify'), verify_data, REMOTE_ADDR='127.0.0.1'
        )
        second = client.post(
            reverse('otp_verify'), verify_data, REMOTE_ADDR='127.0.0.1'
        )
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(client.get('/').status_code, 200)

        # Logout-all: second click from the already cleared session is a safe
        # redirect, never a 500.
        admin = self.login(ADMIN_PHONE)
        logout_all = reverse('logout_all_devices')
        self.assertEqual(admin.post(logout_all, {}).status_code, 302)
        self.assertEqual(admin.post(logout_all, {}).status_code, 302)

        # Admin "revoke all sessions" twice revokes once and does not crash.
        buyer = User.objects.get(phone=BUYER_PHONE)
        target = self.login(BUYER_PHONE)
        self.assertEqual(target.get('/cart/').status_code, 200)
        admin = self.login(ADMIN_PHONE)
        revoke = reverse('admin_revoke_sessions', args=[buyer.id])
        first, second = self.double_post(admin, revoke, {'reason': 'آزمون تکرار'})
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertNotEqual(target.get('/cart/').status_code, 200)

        # Plain logout twice from the same client.
        buyer_client = self.login(BUYER_PHONE)
        first, second = self.double_post(buyer_client, reverse('logout'), {})
        self.assertEqual((first.status_code, second.status_code), (302, 302))

    def test_cart_checkout_retry_cancel_and_received_post_buttons(self):
        buyer = User.objects.get(phone=BUYER_PHONE)
        client = self.login(BUYER_PHONE)
        p1 = Product.objects.get(name='کرم مرطوب‌کننده گلاب')
        p2 = Product.objects.get(name='کیک شکلاتی خانگی')
        self.assertNotEqual(p1.store_id, p2.store_id)

        # Add to cart twice with the same rendered token: one line, quantity 1.
        detail = client.get(reverse('product_detail', args=[p1.id])).content.decode()
        add_token = self.token(detail)
        add_url = reverse('cart_add')
        first, second = self.double_post(client, add_url, {
            'product_id': str(p1.id), 'qty': '1', 'once_token': add_token,
        })
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertEqual(cart_summary(buyer.id)['items'][0].quantity, 1)

        # Conflict page -> cart_replace sets the same final quantity twice.
        detail2 = client.get(reverse('product_detail', args=[p2.id])).content.decode()
        token2 = self.token(detail2)
        conflict = client.post(add_url, {
            'product_id': str(p2.id), 'qty': '1', 'once_token': token2,
        })
        self.assertEqual(conflict.status_code, 200)
        self.assertContains(conflict, '/cart/replace/')
        replace_url = reverse('cart_replace')
        first, second = self.double_post(client, replace_url, {
            'product_id': str(p2.id), 'qty': '1',
        })
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        summary = cart_summary(buyer.id)
        self.assertEqual([i.product_id for i in summary['items']], [p2.id])
        self.assertEqual(summary['items'][0].quantity, 1)

        # Remove twice: one removal, second is a safe redirect.
        first, second = self.double_post(client, reverse('cart_remove'), {
            'product_id': str(p2.id),
        })
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertEqual(cart_summary(buyer.id)['items'], [])

        # Checkout with the same idempotency key twice: one order/payment.
        detail = client.get(reverse('product_detail', args=[p1.id])).content.decode()
        client.post(add_url, {
            'product_id': str(p1.id), 'qty': '1',
            'once_token': self.token(detail),
        })
        checkout_page = client.get(reverse('checkout')).content.decode()
        key = re.search(r'name="idempotency_key" value="([^"]+)"', checkout_page).group(1)
        summary = cart_summary(buyer.id)
        orders_before = Order.objects.filter(buyer_id=buyer.id).count()
        checkout_data = {
            'idempotency_key': key,
            'displayed_subtotal': str(summary['subtotal_p']),
            'displayed_amount': str(summary['amount_a']),
            'delivery_note': 'یادداشت آزمون تکرار دکمه',
        }
        first, second = self.double_post(
            client, reverse('checkout_start'), checkout_data
        )
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertEqual(first['Location'], second['Location'])
        self.assertEqual(
            Order.objects.filter(buyer_id=buyer.id).count(), orders_before + 1
        )
        new_order = Order.objects.filter(buyer_id=buyer.id).latest('id')
        self.assertEqual(new_order.payments.count(), 1)

        # Decline S2 -> retry button twice reuses the same fresh session.
        pay_path = path_of(first['Location'])
        s2 = client.post(pay_path, {'scenario': 'S2'}, follow=True)
        self.assertEqual(s2.status_code, 200)
        new_order.refresh_from_db()
        self.assertEqual(new_order.payment_status, 'failed')
        payments_before_retry = new_order.payments.count()
        retry_url = reverse('payment_retry', args=[new_order.id])
        first, second = self.double_post(client, retry_url, {})
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertEqual(first['Location'], second['Location'])
        self.assertEqual(new_order.payments.count(), payments_before_retry + 1)

        # Buyer cancel twice on an unpaid pending order: first cancels, second
        # is a 409 conflict and changes nothing else.
        client.post(add_url, {'product_id': str(p1.id), 'qty': '1'})
        checkout_page = client.get(reverse('checkout')).content.decode()
        key = re.search(r'name="idempotency_key" value="([^"]+)"', checkout_page).group(1)
        summary = cart_summary(buyer.id)
        started = client.post(reverse('checkout_start'), {
            'idempotency_key': key,
            'displayed_subtotal': str(summary['subtotal_p']),
            'displayed_amount': str(summary['amount_a']),
        })
        self.assertEqual(started.status_code, 302)
        pending_order = Order.objects.filter(buyer_id=buyer.id).latest('id')
        # A declined payment is no longer in flight, so free cancellation works.
        client.post(path_of(started['Location']), {'scenario': 'S2'}, follow=True)
        pending_order.refresh_from_db()
        self.assertEqual(pending_order.payment_status, 'failed')
        cancel_url = reverse('buyer_order_cancel', args=[pending_order.id])
        first, second = self.double_post(client, cancel_url, {'reason': 'آزمون'})
        self.assertEqual((first.status_code, second.status_code), (302, 409))
        pending_order.refresh_from_db()
        self.assertEqual(pending_order.order_status, 'cancelled')
        self.assertEqual(
            pending_order.status_history.filter(to_status='cancelled').count(), 1
        )

        # Buyer Received twice on a ready order: one completion, one ledger set.
        paid_order = create_paid_order(
            buyer, p1, key='double-received-' + uuid.uuid4().hex
        )
        seller = self.login(SELLER_PHONE)
        seller.post(reverse('seller_order_action', args=[paid_order.id, 'accept']), {})
        seller.post(reverse('seller_order_action', args=[paid_order.id, 'ready']), {})
        received_url = reverse('buyer_order_received', args=[paid_order.id])
        first, second = self.double_post(client, received_url, {})
        self.assertEqual((first.status_code, second.status_code), (302, 409))
        paid_order.refresh_from_db()
        self.assertEqual(paid_order.order_status, 'completed')
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_type='order', ref_id=paid_order.id
            ).count(),
            1,
        )
        self.assertTrue(ledger_is_balanced())

    def test_seller_application_store_product_and_image_post_buttons(self):
        applicant = User.objects.get(phone='09000000002')
        client = self.login(applicant.phone)
        category = Category.objects.first()
        apply_data = {
            'store_name': 'فروشگاه آزمون تکرار',
            'description': 'توضیح آزمایشی',
            'activity_category': category.name,
            'dorm_building': 'ساختمان آزمون',
            'terms_accepted': 'on',
        }
        first, second = self.double_post(client, reverse('seller_apply'), apply_data)
        self.assertEqual((first.status_code, second.status_code), (302, 200))
        self.assertEqual(SellerProfile.objects.filter(user_id=applicant.id).count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(
                action='seller_application.submitted', actor_user_id=applicant.id
            ).count(),
            1,
        )

        # Approve pending seller 0013 twice through the admin review button.
        pending_user = User.objects.get(phone=PENDING_SELLER_PHONE)
        admin = self.login(ADMIN_PHONE)
        review_url = reverse(
            'admin_seller_application_review', args=[pending_user.id]
        )
        first, second = self.double_post(
            admin, review_url, {'action': 'approve', 'reason': self._reason()}
        )
        self.assertEqual((first.status_code, second.status_code), (302, 200))
        self.assertEqual(
            SellerProfile.objects.get(user_id=pending_user.id).review_status,
            'approved',
        )
        self.assertEqual(
            AuditLog.objects.filter(
                action='seller_application.approved', target_id=pending_user.id
            ).count(), 1
        )

        # Pending seller creates the one store; double-click redirects safely.
        seller = self.login(PENDING_SELLER_PHONE)
        store_url = reverse('seller_store')
        store_data = {
            'name': 'فروشگاه فروشندهٔ تأییدشده',
            'description': '',
            'category': str(category.id),
            'delivery_instructions': 'راهنمای تحویل آزمایشی',
            'delivery_contact': 'شمارهٔ تماس آزمایشی',
        }
        first, second = self.double_post(seller, store_url, store_data)
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        store = Store.objects.get(seller_id=pending_user.id)
        self.assertEqual(Store.objects.filter(seller_id=pending_user.id).count(), 1)

        # Product create with the same rendered token twice: one product and
        # one initial stock movement.
        create_page = seller.get(reverse('seller_product_create')).content.decode()
        token = self.token(create_page)
        product_data = {
            'name': 'محصول آزمون تکرار',
            'category': str(category.id),
            'description': 'توضیح',
            'price': '200000',
            'stock_on_hand': '3',
            'is_active': 'on',
            'once_token': token,
        }
        first, second = self.double_post(
            seller, reverse('seller_product_create'), product_data
        )
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        created = Product.objects.get(store_id=store.id, name='محصول آزمون تکرار')
        self.assertEqual(
            Product.objects.filter(store_id=store.id, name='محصول آزمون تکرار').count(),
            1,
        )
        self.assertEqual(
            created.stock_movements.count(), 1
        )
        self.assertEqual(
            AuditLog.objects.filter(
                action='product.created', target_id=created.id
            ).count(),
            1,
        )

        # Product edit twice with the same form token: one update.
        edit_url = reverse('seller_product_edit', args=[created.id])
        edit_page = seller.get(edit_url).content.decode()
        edit_data = {
            'name': 'محصول آزمون ویرایش‌شده',
            'category': str(category.id),
            'description': 'توضیح تازه',
            'price': '210000',
            'stock_on_hand': '3',
            'is_active': 'on',
            'once_token': self.token(edit_page),
        }
        first, second = self.double_post(seller, edit_url, edit_data)
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        created.refresh_from_db()
        self.assertEqual(created.name, 'محصول آزمون ویرایش‌شده')
        self.assertEqual(created.price, 210000)
        self.assertEqual(
            AuditLog.objects.filter(
                action='product.updated', target_id=created.id
            ).count(),
            1,
        )

        # Image upload twice with the same token and same fake PNG: one image.
        upload_url = reverse('seller_product_image_upload', args=[created.id])
        image_page = seller.get(edit_url).content.decode()
        image_token = self.token(image_page, 'image_once_token')
        png = self._png_bytes()
        with tempfile.TemporaryDirectory() as media_root, self.settings(
            PRIVATE_UPLOADS_ROOT=media_root
        ):
            first = seller.post(upload_url, {
                'image_once_token': image_token,
                'image': SimpleUploadedFile('fake.png', png, content_type='image/png'),
            })
            second = seller.post(upload_url, {
                'image_once_token': image_token,
                'image': SimpleUploadedFile('fake.png', png, content_type='image/png'),
            })
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertEqual(ProductImage.objects.filter(product=created).count(), 1)
        self.assertEqual(
            AuditLog.objects.filter(
                action='product_image.uploaded', target_id=created.id
            ).count(),
            1,
        )

        # Admin category create twice with the same token; and a direct
        # duplicate name (no token) is a form error, never an unhandled 500.
        admin = self.login(ADMIN_PHONE)
        categories_page = admin.get(reverse('admin_categories')).content.decode()
        cat_token = self.token(categories_page)
        cat_data = {
            'name': 'دستهٔ آزمون تکرار',
            'is_active': 'on',
            'sort_order': '9',
            'once_token': cat_token,
        }
        first, second = self.double_post(
            admin, reverse('admin_category_create'), cat_data
        )
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertEqual(Category.objects.filter(name='دستهٔ آزمون تکرار').count(), 1)
        duplicate = admin.post(reverse('admin_category_create'), {
            'name': category.name, 'is_active': 'on', 'sort_order': '0',
        })
        self.assertEqual(duplicate.status_code, 200)
        self.assertContains(duplicate, 'از قبل وجود دارد')
        self.assertEqual(Category.objects.filter(name=category.name).count(), 1)
        created_cat = Category.objects.get(name='دستهٔ آزمون تکرار')
        edit_cat_url = reverse('admin_category_edit', args=[created_cat.id])
        edit_cat = admin.post(edit_cat_url, {
            'name': category.name, 'is_active': 'on', 'sort_order': '1',
        })
        self.assertEqual(edit_cat.status_code, 200)
        self.assertEqual(Category.objects.filter(name=category.name).count(), 1)

    @staticmethod
    def _reason():
        return 'دلیل آزمون تکرار دکمه'

    @staticmethod
    def _png_bytes():
        buf = io.BytesIO()
        Image.new('RGB', (4, 4), (255, 0, 0)).save(buf, format='PNG')
        return buf.getvalue()

    def test_wallet_payout_buttons_paid_failed_and_rejected(self):
        seller_user = User.objects.get(phone=SELLER_PHONE)
        before_wallet = get_wallet(seller_user.id)
        seller = self.login(SELLER_PHONE)
        admin = self.login(ADMIN_PHONE)

        details = {
            'legal_name': FAKE_LEGAL_NAME,
            'national_id': FAKE_NATIONAL_ID,
            'iban': FAKE_IBAN,
        }
        first, second = self.double_post(
            seller, reverse('wallet_payout_details'), details
        )
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        profile = SellerProfile.objects.get(user_id=seller_user.id)
        self.assertEqual(profile.payout_details_status, 'pending')
        self.assertEqual(
            AuditLog.objects.filter(action='payout_details.submitted').count(), 1
        )
        self.assertNotIn(FAKE_IBAN, profile.iban_masked)

        approve_url = reverse('admin_payout_details_approve', args=[seller_user.id])
        first, second = self.double_post(
            admin, approve_url, {'reason': self._reason()}
        )
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        profile.refresh_from_db()
        self.assertEqual(profile.payout_details_status, 'approved')
        self.assertEqual(
            AuditLog.objects.filter(action='payout_details.approved').count(), 1
        )

        request_url = reverse('wallet_request_payout')
        first, second = self.double_post(seller, request_url, {'amount': '500000'})
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        self.assertEqual(PayoutRequest.objects.filter(seller_id=seller_user.id).count(), 1)
        payout = PayoutRequest.objects.get(seller_id=seller_user.id)
        self.assertEqual(payout.status, STATUS_REQUESTED)
        self.assertEqual(
            LedgerTransaction.objects.filter(event_type='payout_requested').count(), 1
        )
        self.assertEqual(get_wallet(seller_user.id)['payout_hold'], 500_000)
        self.assertEqual(AuditLog.objects.filter(action='payout.requested').count(), 1)

        mark_paid_url = reverse('admin_payout_mark_paid', args=[payout.id])
        first, second = self.double_post(admin, mark_paid_url, {})
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        payout.refresh_from_db()
        self.assertEqual(payout.status, STATUS_PAID)
        self.assertEqual(payout.bank_reference, f'DEMO-{payout.id}')
        self.assertEqual(
            LedgerTransaction.objects.filter(event_type='payout_paid').count(), 1
        )
        self.assertEqual(AuditLog.objects.filter(action='payout.paid').count(), 1)

        mark_failed_url = reverse('admin_payout_mark_failed', args=[payout.id])
        first, second = self.double_post(
            admin, mark_failed_url, {'reason': self._reason()}
        )
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        payout.refresh_from_db()
        self.assertEqual(payout.status, 'failed')
        self.assertEqual(
            LedgerTransaction.objects.filter(event_type='payout_returned').count(), 1
        )
        self.assertEqual(AuditLog.objects.filter(action='payout.failed').count(), 1)
        final_wallet = get_wallet(seller_user.id)
        self.assertEqual(final_wallet['available'], before_wallet['available'])
        self.assertEqual(final_wallet['payout_hold'], 0)
        self.assertTrue(ledger_is_balanced())

        # A fresh request is rejected twice: one rejection and one hold return.
        seller.post(request_url, {'amount': '500000'})
        second_payout = PayoutRequest.objects.filter(
            seller_id=seller_user.id, status=STATUS_REQUESTED
        ).latest('id')
        reject_url = reverse('admin_payout_reject', args=[second_payout.id])
        first, second = self.double_post(
            admin, reject_url, {'reason': self._reason()}
        )
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        second_payout.refresh_from_db()
        self.assertEqual(second_payout.status, 'rejected')
        self.assertEqual(
            LedgerTransaction.objects.filter(event_type='payout_rejected').count(), 1
        )
        self.assertEqual(AuditLog.objects.filter(action='payout.rejected').count(), 1)
        self.assertEqual(get_wallet(seller_user.id)['payout_hold'], 0)
        self.assertTrue(ledger_is_balanced())

    def test_seller_admin_order_refund_and_reconcile_post_buttons(self):
        buyer = User.objects.get(phone=BUYER_PHONE)
        product = Product.objects.get(name='کرم مرطوب‌کننده گلاب')
        seller = self.login(SELLER_PHONE)
        admin = self.login(ADMIN_PHONE)
        buyer_client = self.login(BUYER_PHONE)

        # Seller accept and ready twice each: one transition per action.
        order1 = create_paid_order(buyer, product, key='double-accept-' + uuid.uuid4().hex)
        accept_url = reverse('seller_order_action', args=[order1.id, 'accept'])
        first, second = self.double_post(seller, accept_url, {})
        self.assertEqual((first.status_code, second.status_code), (302, 409))
        ready_url = reverse('seller_order_action', args=[order1.id, 'ready'])
        first, second = self.double_post(seller, ready_url, {})
        self.assertEqual((first.status_code, second.status_code), (302, 409))
        order1.refresh_from_db()
        self.assertEqual(order1.order_status, 'ready_for_handover')

        # Seller reject twice: one rejection, still awaiting the refund job.
        order2 = create_paid_order(buyer, product, key='double-reject-' + uuid.uuid4().hex)
        reject_url = reverse('seller_order_action', args=[order2.id, 'reject'])
        first, second = self.double_post(
            seller, reject_url, {'reason': self._reason()}
        )
        self.assertEqual((first.status_code, second.status_code), (302, 409))
        order2.refresh_from_db()
        self.assertEqual(order2.order_status, 'rejected')
        self.assertEqual(order2.payment_status, 'refund_pending')
        self.assertEqual(
            order2.status_history.filter(from_status='paid').count()
            + order2.status_history.filter(to_status='rejected').count(),
            1,
        )

        # Seller cancel after accept: one cancel, one successful refund.
        order3 = create_paid_order(buyer, product, key='double-scancel-' + uuid.uuid4().hex)
        seller.post(reverse('seller_order_action', args=[order3.id, 'accept']), {})
        cancel_url = reverse('seller_order_action', args=[order3.id, 'cancel'])
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            first, second = self.double_post(
                seller, cancel_url, {'reason': self._reason()}
            )
        self.assertEqual((first.status_code, second.status_code), (302, 409))
        order3.refresh_from_db()
        self.assertEqual(order3.order_status, 'cancelled')
        self.assertEqual(order3.payment_status, 'refunded')
        refund3 = Refund.objects.get(order_id=order3.id)
        self.assertEqual(Refund.objects.filter(order_id=order3.id).count(), 1)
        self.assertEqual(refund3.status, 'success')
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='refund_before_completion',
                ref_type='refund', ref_id=refund3.id,
            ).count(),
            1,
        )

        # Admin cancel twice: one cancellation and one refund ledger set.
        order4 = create_paid_order(buyer, product, key='double-acancel-' + uuid.uuid4().hex)
        admin_cancel_url = reverse('admin_order_cancel', args=[order4.id])
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            first, second = self.double_post(
                admin, admin_cancel_url, {'reason': self._reason()}
            )
        self.assertEqual((first.status_code, second.status_code), (302, 409))
        order4.refresh_from_db()
        self.assertEqual(order4.order_status, 'cancelled')
        self.assertEqual(order4.payment_status, 'refunded')
        refund4 = Refund.objects.get(order_id=order4.id)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='refund_before_completion',
                ref_type='refund', ref_id=refund4.id,
            ).count(),
            1,
        )

        # Failed refund retried twice with the success mode: one confirmation.
        order5 = create_paid_order(buyer, product, key='double-retry-' + uuid.uuid4().hex)
        seller.post(
            reverse('seller_order_action', args=[order5.id, 'reject']),
            {'reason': self._reason()},
        )
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'fail'}):
            poll_refunds(threshold_seconds=0)
        order5.refresh_from_db()
        self.assertEqual(order5.payment_status, 'refund_failed')
        failed_refund = Refund.objects.get(order_id=order5.id)
        self.assertEqual(failed_refund.status, 'failed')
        retry_url = reverse('admin_refund_retry', args=[failed_refund.id])
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            first, second = self.double_post(
                admin, retry_url, {'reason': self._reason()}
            )
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        failed_refund.refresh_from_db()
        order5.refresh_from_db()
        self.assertEqual(failed_refund.status, 'success')
        self.assertEqual(order5.payment_status, 'refunded')
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='refund_before_completion',
                ref_type='refund', ref_id=failed_refund.id,
            ).count(),
            1,
        )
        self.assertEqual(
            AuditLog.objects.filter(
                action='refund.confirmed', target_type='refund',
                target_id=failed_refund.id,
            ).count(),
            1,
        )

        # Admin "reconcile" twice on an S5 unknown/initiated payment: one
        # gateway inquiry credits the order once.
        detail = buyer_client.get(
            reverse('product_detail', args=[product.id])
        ).content.decode()
        buyer_client.post(reverse('cart_add'), {
            'product_id': str(product.id), 'qty': '1',
            'once_token': self.token(detail),
        })
        checkout_page = buyer_client.get(reverse('checkout')).content.decode()
        key = re.search(r'name="idempotency_key" value="([^"]+)"', checkout_page).group(1)
        summary = cart_summary(buyer.id)
        started = buyer_client.post(reverse('checkout_start'), {
            'idempotency_key': key,
            'displayed_subtotal': str(summary['subtotal_p']),
            'displayed_amount': str(summary['amount_a']),
        })
        pay_path = path_of(started['Location'])
        pay_page = buyer_client.get(pay_path)
        self.assertEqual(pay_page.status_code, 200)
        buyer_client.post(pay_path, {'scenario': 'S5'})
        order6 = Order.objects.filter(buyer_id=buyer.id).latest('id')
        payment6 = order6.payments.latest('id')
        self.assertEqual(payment6.status, 'initiated')
        reconcile_url = reverse('admin_payment_reconcile', args=[payment6.id])
        first, second = self.double_post(admin, reconcile_url, {})
        self.assertEqual((first.status_code, second.status_code), (302, 302))
        payment6.refresh_from_db()
        order6.refresh_from_db()
        self.assertEqual(payment6.status, 'paid')
        self.assertEqual(order6.order_status, 'awaiting_seller')
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payment_paid', ref_type='order', ref_id=order6.id
            ).count(),
            1,
        )
        self.assertTrue(ledger_is_balanced())

    def test_mock_pay_scenario_button_twice_charges_once(self):
        buyer = User.objects.get(phone=BUYER_PHONE)
        client = self.login(BUYER_PHONE)
        product = Product.objects.get(name='کرم مرطوب‌کننده گلاب')
        detail = client.get(
            reverse('product_detail', args=[product.id])
        ).content.decode()
        client.post(reverse('cart_add'), {
            'product_id': str(product.id), 'qty': '1',
            'once_token': self.token(detail),
        })
        checkout_page = client.get(reverse('checkout')).content.decode()
        key = re.search(r'name="idempotency_key" value="([^"]+)"', checkout_page).group(1)
        summary = cart_summary(buyer.id)
        started = client.post(reverse('checkout_start'), {
            'idempotency_key': key,
            'displayed_subtotal': str(summary['subtotal_p']),
            'displayed_amount': str(summary['amount_a']),
        })
        pay_path = path_of(started['Location'])
        pay_page = client.get(pay_path).content.decode()
        self.assertIn('name="scenario" value="S1"', pay_page)
        first = client.post(pay_path, {'scenario': 'S1'})
        self.assertEqual(first.status_code, 302)
        callback = client.get(path_of(first['Location']))
        self.assertEqual(callback.status_code, 200)
        second = client.post(pay_path, {'scenario': 'S1'})
        self.assertEqual(second.status_code, 400)
        order = Order.objects.filter(buyer_id=buyer.id).latest('id')
        self.assertEqual(order.payments.filter(status='paid').count(), 1)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payment_paid', ref_type='order', ref_id=order.id
            ).count(),
            1,
        )
        self.assertTrue(ledger_is_balanced())


class ColdStartHttpOnlyTests(SimpleTestCase):
    """Fresh DB -> migrate -> seed -> real server/scheduler -> HTTP-only demo."""

    def _pg_params(self):
        db = settings.DATABASES['default']
        return {
            'dbname': 'postgres',
            'user': db['USER'],
            'password': db['PASSWORD'],
            'host': db['HOST'],
            'port': db['PORT'],
        }

    def _free_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(('127.0.0.1', 0))
            return sock.getsockname()[1]

    def _wait_for_http(self, url, timeout=60):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=3) as response:
                    if response.status == 200:
                        return
            except Exception as exc:  # noqa: BLE001 - retried until timeout
                last = exc
            time.sleep(0.4)
        self.fail(f'HTTP server did not become ready: {last}')

    def _wait_for_log(self, path, marker, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            text = Path(path).read_text(encoding='utf-8', errors='replace')
            if marker in text:
                return text
            time.sleep(0.3)
        text = Path(path).read_text(encoding='utf-8', errors='replace')
        self.fail(f'{marker!r} not found in subprocess log:\n{text[-3000:]}')

    def test_cold_start_fresh_database_http_only_full_demo(self):
        if 'postgresql' not in settings.DATABASES['default']['ENGINE']:  # pragma: no cover
            self.skipTest('cold start needs PostgreSQL')
        scratch = f'demo_cold_{uuid.uuid4().hex[:12]}'
        admin_conn = psycopg.connect(**self._pg_params(), autocommit=True)
        scratch_created = False
        server = None
        scheduler = None
        log_paths = []
        base_dir = Path(__file__).resolve().parent.parent
        python = sys.executable
        env = os.environ.copy()
        env.update(
            {
                'DB_NAME': scratch,
                'PAYMENT_MODE': 'mock',
                'DEV_INBOX_ENABLED': 'true',
                'DJANGO_SETTINGS_MODULE': 'config.settings',
                'PYTHONIOENCODING': 'utf-8',
                'PYTHONUNBUFFERED': '1',
                'PAYOUT_ENCRYPTION_KEY': Fernet.generate_key().decode('ascii'),
            }
        )
        # Empty values shadow any same-named line in .env (load_dotenv uses
        # override=False). No demo timer/refund override is active.
        for name in (
            'DEMO_RESERVATION_TTL_MIN',
            'DEMO_SELLER_SLA_MIN',
            'DEMO_AUTO_COMPLETE_MIN',
            'MOCK_REFUND_MODE',
        ):
            env[name] = ''

        total_started = time.perf_counter()
        try:
            admin_conn.execute(f'CREATE DATABASE "{scratch}"')
            scratch_created = True

            migrate_started = time.perf_counter()
            migrate = subprocess.run(
                [python, 'manage.py', 'migrate', '--noinput'],
                cwd=base_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            self.assertEqual(migrate.returncode, 0, migrate.stdout + migrate.stderr)
            migrate_seconds = time.perf_counter() - migrate_started

            seed_started = time.perf_counter()
            seed = subprocess.run(
                [python, 'manage.py', 'seed_demo'],
                cwd=base_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(seed.returncode, 0, seed.stdout + seed.stderr)
            self.assertIn('users=8', seed.stdout)
            self.assertIn('products=8', seed.stdout)
            seed_seconds = time.perf_counter() - seed_started

            port = self._free_port()
            base_url = f'http://127.0.0.1:{port}'
            server_fd, server_log_path = tempfile.mkstemp(
                prefix='demo_cold_server_', suffix='.log'
            )
            os.close(server_fd)
            scheduler_fd, scheduler_log_path = tempfile.mkstemp(
                prefix='demo_cold_scheduler_', suffix='.log'
            )
            os.close(scheduler_fd)
            log_paths = [server_log_path, scheduler_log_path]
            server_started = time.perf_counter()
            # The children keep their inherited handles; close the parent
            # handles right after spawning so cleanup is never blocked.
            with open(server_log_path, 'wb') as server_log:
                server = subprocess.Popen(
                    [python, 'manage.py', 'runserver', f'127.0.0.1:{port}', '--noreload'],
                    cwd=base_dir,
                    env=env,
                    stdout=server_log,
                    stderr=subprocess.STDOUT,
                )
            with open(scheduler_log_path, 'wb') as scheduler_log:
                scheduler = subprocess.Popen(
                    [python, 'manage.py', 'run_scheduler'],
                    cwd=base_dir,
                    env=env,
                    stdout=scheduler_log,
                    stderr=subprocess.STDOUT,
                )
            self._wait_for_http(base_url + '/')
            self._wait_for_log(
                scheduler_log_path, 'Scheduler started with 5 job(s)'
            )
            server_seconds = time.perf_counter() - server_started

            flow_started = time.perf_counter()
            self._drive_demo_over_http(base_url)
            flow_seconds = time.perf_counter() - flow_started
            total_seconds = time.perf_counter() - total_started
            print(
                'COLD START (HTTP-only): '
                f'migrate={migrate_seconds:.2f}s seed={seed_seconds:.2f}s '
                f'server+scheduler={server_seconds:.2f}s demo_flow={flow_seconds:.2f}s '
                f'total={total_seconds:.2f}s'
            )
        finally:
            for process in (scheduler, server):
                if process is not None and process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:  # pragma: no cover
                        process.kill()
                        process.wait(timeout=10)
            for path in log_paths:
                try:
                    Path(path).unlink(missing_ok=True)
                except OSError:  # pragma: no cover - best-effort temp cleanup
                    pass
            if scratch_created:
                admin_conn.execute(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)')
            admin_conn.close()

    # -- tiny HTTP-only browser (stdlib urllib, no Django test client) --------

    def _session(self):
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar())
        )
        return opener

    def _get(self, opener, url):
        with opener.open(url, timeout=20) as response:
            return response.status, response.geturl(), response.read().decode('utf-8')

    def _csrf(self, html):
        match = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"', html
        )
        self.assertIsNotNone(match, 'CSRF token missing from form page')
        return match.group(1)

    def _post(self, opener, url, data, *, form_url=None):
        form_url = form_url or url
        _status, _final, html = self._get(opener, form_url)
        payload = dict(data)
        payload['csrfmiddlewaretoken'] = self._csrf(html)
        request = urllib.request.Request(
            url,
            data=urllib.parse.urlencode(payload).encode('utf-8'),
            headers={'Referer': form_url},
            method='POST',
        )
        with opener.open(request, timeout=20) as response:
            return response.status, response.geturl(), response.read().decode('utf-8')

    def _login(self, opener, base_url, phone):
        status, _final, _html = self._get(opener, base_url + '/accounts/otp/request/')
        self.assertEqual(status, 200)
        self._post(
            opener,
            base_url + '/accounts/otp/request/',
            {'phone': phone},
            form_url=base_url + '/accounts/otp/request/',
        )
        status, _final, inbox = self._get(opener, base_url + '/dev/inbox/')
        self.assertEqual(status, 200)
        match = re.search(
            rf'<tr><td>\d+</td><td>{re.escape(phone)}</td><td>(\d{{6}})</td>',
            inbox,
        )
        self.assertIsNotNone(match, 'OTP did not appear in the Dev Inbox')
        verify_url = base_url + f'/accounts/otp/verify/?phone={phone}'
        status, final, _html = self._post(
            opener,
            base_url + '/accounts/otp/verify/',
            {'phone': phone, 'code': match.group(1)},
            form_url=verify_url,
        )
        self.assertEqual(status, 200)
        self.assertTrue(final.startswith(base_url + '/'))

    def _drive_demo_over_http(self, base_url):
        admin = self._session()
        seller = self._session()
        buyer = self._session()
        self._login(admin, base_url, ADMIN_PHONE)
        self._login(seller, base_url, SELLER_PHONE)
        self._login(buyer, base_url, BUYER_PHONE)

        # Seller sees the seeded store; admin approves the pending seller.
        status, _final, seller_products = self._get(
            seller, base_url + '/sell/products/'
        )
        self.assertEqual(status, 200)
        self.assertIn('Glow Room', seller_products)
        status, _final, applications = self._get(
            admin, base_url + '/manage/seller-applications/'
        )
        self.assertEqual(status, 200)
        match = re.search(
            r'action="(/manage/seller-applications/\d+/review/)"', applications
        )
        self.assertIsNotNone(match)
        review_path = match.group(1)
        self._post(
            admin,
            base_url + review_path,
            {'action': 'approve', 'reason': 'تأیید در آزمون شروع سرد'},
            form_url=base_url + '/manage/seller-applications/',
        )
        status, _final, applications = self._get(
            admin, base_url + '/manage/seller-applications/'
        )
        self.assertNotIn('name="action" value="approve"', applications)

        # Buyer browses through the real home page, adds to cart and checks out.
        status, _final, home = self._get(buyer, base_url + '/')
        self.assertEqual(status, 200)
        products = re.findall(r'href="(/products/\d+/)"', home)
        self.assertTrue(products, 'no product link on the seeded home page')
        # Pick the seeded moisturizer (price above the minimum order amount).
        product_path = None
        product_html = ''
        for candidate in products:
            _candidate_status, _final, candidate_html = self._get(
                buyer, base_url + candidate
            )
            if 'کرم مرطوب‌کننده گلاب' in candidate_html:
                product_path = candidate
                product_html = candidate_html
                break
        self.assertIsNotNone(product_path, 'seeded demo product not found on home')
        self.assertIn('افزودن به سبد خرید', product_html)
        product_id = re.search(r'name="product_id" value="(\d+)"', product_html).group(1)
        self._post(
            buyer,
            base_url + '/cart/items/add/',
            {'product_id': product_id, 'qty': '1'},
            form_url=base_url + product_path,
        )
        status, _final, _cart_html = self._get(buyer, base_url + '/cart/')
        self.assertEqual(status, 200)
        status, _final, checkout_html = self._get(buyer, base_url + '/checkout/')
        self.assertEqual(status, 200)
        key = re.search(
            r'name="idempotency_key" value="([^"]+)"', checkout_html
        ).group(1)
        subtotal = re.search(
            r'name="displayed_subtotal" value="(\d+)"', checkout_html
        ).group(1)
        amount = re.search(
            r'name="displayed_amount" value="(\d+)"', checkout_html
        ).group(1)
        status, final, pay_html = self._post(
            buyer,
            base_url + '/checkout/start/',
            {
                'idempotency_key': key,
                'displayed_subtotal': subtotal,
                'displayed_amount': amount,
                'delivery_note': 'نشانی تحویل آزمون شروع سرد',
            },
            form_url=base_url + '/checkout/',
        )
        self.assertEqual(status, 200)
        self.assertIn('/mock-gateway/pay/', final)
        self.assertIn('name="scenario" value="S1"', pay_html)
        status, final, callback_html = self._post(
            buyer,
            final,
            {'scenario': 'S1'},
            form_url=final,
        )
        self.assertEqual(status, 200)
        self.assertIn('/payment/callback/', final)
        self.assertIn('پرداخت با موفقیت انجام شد', callback_html)

        # Seller accepts and marks ready; buyer receives the order.
        status, _final, seller_orders = self._get(seller, base_url + '/sell/orders/')
        self.assertEqual(status, 200)
        order_match = re.search(r'href="/orders/(\d+)/"', seller_orders)
        if order_match is None:
            # seller_orders uses action forms; read the order id from them.
            order_match = re.search(r'/sell/orders/(\d+)/accept/', seller_orders)
        self.assertIsNotNone(order_match)
        order_id = order_match.group(1)
        self._post(
            seller,
            base_url + f'/sell/orders/{order_id}/accept/',
            {},
            form_url=base_url + '/sell/orders/',
        )
        self._post(
            seller,
            base_url + f'/sell/orders/{order_id}/ready/',
            {},
            form_url=base_url + '/sell/orders/',
        )
        status, _final, detail = self._get(
            buyer, base_url + f'/orders/{order_id}/'
        )
        self.assertEqual(status, 200)
        self.assertIn('نشانی تحویل آزمون شروع سرد', detail)
        self._post(
            buyer,
            base_url + f'/orders/{order_id}/received/',
            {},
            form_url=base_url + f'/orders/{order_id}/',
        )

        # Payout: fake details, admin approval, request, mark paid (simulated).
        status, _final, _wallet_html = self._get(
            seller, base_url + '/sell/wallet/'
        )
        self.assertEqual(status, 200)
        self._post(
            seller,
            base_url + '/sell/wallet/payout-details/',
            {
                'legal_name': FAKE_LEGAL_NAME,
                'national_id': FAKE_NATIONAL_ID,
                'iban': FAKE_IBAN,
            },
            form_url=base_url + '/sell/wallet/',
        )
        status, _final, payouts_html = self._get(
            admin, base_url + '/manage/payouts/'
        )
        self.assertEqual(status, 200)
        approve_match = re.search(
            r'action="(/manage/payouts/details/\d+/approve/)"', payouts_html
        )
        self.assertIsNotNone(approve_match)
        self._post(
            admin,
            base_url + approve_match.group(1),
            {'reason': 'تأیید اطلاعات در آزمون شروع سرد'},
            form_url=base_url + '/manage/payouts/',
        )
        self._post(
            seller,
            base_url + '/sell/wallet/payouts/request/',
            {'amount': '600000'},
            form_url=base_url + '/sell/wallet/',
        )
        status, _final, payouts_html = self._get(
            admin, base_url + '/manage/payouts/'
        )
        self.assertEqual(status, 200)
        paid_match = re.search(
            r'action="(/manage/payouts/\d+/mark-paid/)"', payouts_html
        )
        self.assertIsNotNone(paid_match)
        payout_id = re.search(r'/payouts/(\d+)/mark-paid/', paid_match.group(1)).group(1)
        self._post(
            admin,
            base_url + paid_match.group(1),
            {},
            form_url=base_url + '/manage/payouts/',
        )
        status, _final, final_wallet = self._get(
            seller, base_url + '/sell/wallet/'
        )
        self.assertEqual(status, 200)
        self.assertIn(f'DEMO-{payout_id}', final_wallet)
        self.assertNotIn(FAKE_IBAN, final_wallet)
        self.assertNotIn(FAKE_NATIONAL_ID, final_wallet)

        # Reports and Audit Log are readable; reset returns the fresh seed.
        for path in ('/manage/reports/', '/manage/audit/', '/demo/controls/'):
            status, _final, _html = self._get(admin, base_url + path)
            self.assertEqual(status, 200, path)
        status, final, _controls_html = self._post(
            admin,
            base_url + '/demo/controls/reset/',
            {'confirmation': 'RESET-DEMO', 'reason': 'پایان آزمون شروع سرد'},
            form_url=base_url + '/demo/controls/',
        )
        self.assertEqual(status, 200)
        self.assertIn('/demo/controls/', final)
        status, _final, payouts_html = self._get(
            admin, base_url + '/manage/payouts/'
        )
        self.assertEqual(status, 200)
        self.assertNotIn('/mark-paid/', payouts_html)
