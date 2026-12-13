"""Phase 4 step 7: PRD-numbered end-to-end tests for the P0 payment gates.

The behaviours already live in ``payments/tests_callback.py`` and the checkout /
mock-gateway suites. This module gives the PRD IDs their own clear names so the
checklist can cite them, and it asserts the whole acceptance criterion rather
than a single internal effect.

Phase 5 owns the ledger rows, the reconciliation job and the TTL release of an
abandoned payment. Those assertions are deliberately absent (NOT faked); the
comments below say exactly which test is BLOCKED BY Phase 5.
"""
from django.test import Client, override_settings
from django.urls import reverse

from inventory.models import StockReservation
from orders.models import Order, Payment
from payments import mock_service
from payments.tests_callback import CallbackTestBase


class Phase4NamedPaymentTests(CallbackTestBase):
    def test_t04_t34_s2_decline_then_retry_pays_exactly_once(self):
        """T-04 + T-34 S2: a decline keeps the reservation; retry pays once.

        T-04's ledger half (one ledger set) is BLOCKED BY Phase 5: no ledger
        row is written or asserted here.
        """
        result = self.start_checkout()
        self.pay(result, 'S2', follow=True)  # declined

        old = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(old.status, 'failed')
        self.assertEqual(StockReservation.objects.get().status, 'active')

        retry = self.buyer_client().post(
            reverse('payment_retry', args=[result.order.id])
        )
        self.assertEqual(retry.status_code, 302)
        page = self.buyer_client().post(
            retry['Location'], {'scenario': 'S1'}, follow=True
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'پرداخت با موفقیت انجام شد.')

        # one order, one active reservation, exactly one paid attempt
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(StockReservation.objects.count(), 1)
        self.assertEqual(Payment.objects.filter(status='paid').count(), 1)
        self.assertEqual(StockReservation.objects.get().status, 'committed')
        self.assertEqual(self.commit_movements(), 1)
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 4)
        self.assertEqual(self.product.stock_reserved, 0)

    def test_t34_s3_user_cancel_fails_the_attempt_and_allows_retry(self):
        """T-34 S3: user cancel ⇒ failed + retry, stock still held to TTL."""
        result = self.start_checkout()
        page = self.pay(result, 'S3', follow=True)
        self.assertContains(page, 'پرداخت انجام نشد.')

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'failed')
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'failed')
        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.status, 'active')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 5)
        self.assertEqual(self.product.stock_reserved, 1)

        retry = self.buyer_client().post(
            reverse('payment_retry', args=[result.order.id])
        )
        self.assertEqual(retry.status_code, 302)
        self.assertTrue(retry['Location'].startswith('/mock-gateway/pay/'))
        self.assertEqual(Payment.objects.count(), 2)
        self.assertEqual(Payment.objects.filter(status='initiated').count(), 1)

    def test_t34_s4_abandoned_payment_waits_for_the_phase5_ttl_release(self):
        """T-34 S4: the closed window sends no callback; the TTL release is
        BLOCKED BY Phase 5, so this test proves only the Phase 4 half."""
        result = self.start_checkout()
        response = self.pay(result, 'S4')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            mock_service.get_transaction(result.payment.authority)['status'],
            'abandoned',
        )

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'initiated')
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'initiated')
        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.status, 'active')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 5)
        self.assertEqual(self.product.stock_reserved, 1)
        # No paid effect and no release has happened: the reconciliation/expiry
        # job that releases this at TTL is Phase 5 (BLOCKED BY).

    def test_t36_live_mode_mock_gateway_and_dev_inbox_are_404(self):
        """T-36 / AC-12: mock URLs and the Dev Inbox do not exist in live mode."""
        result = self.start_checkout()
        authority = result.payment.authority
        with override_settings(PAYMENT_MODE='live'):
            requests = [
                ('/mock-gateway/request', 'post'),
                (f'/mock-gateway/pay/{authority}', 'get'),
                (f'/mock-gateway/pay/{authority}', 'post'),
                ('/mock-gateway/verify', 'post'),
                ('/mock-gateway/inquire', 'post'),
                ('/mock-gateway/refund', 'post'),
                ('/dev/inbox/', 'get'),
            ]
            for path, method in requests:
                with self.subTest(path=path, method=method):
                    response = getattr(self.client, method)(
                        path, {'scenario': 'S1'}
                    )
                    self.assertEqual(response.status_code, 404)
            # No Demo Controls route exists before Phase 9; a request to the
            # obvious address is therefore a 404, proving nothing demo-only is
            # registered in live mode.
            self.assertEqual(self.client.get('/demo/controls/').status_code, 404)

        # Nothing changed while live mode refused every demo route.
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'initiated')
        self.assertEqual(self.events(payment.id), ['request'])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 1)

    def test_ac05_success_stores_ref_fee_and_commits_stock_once(self):
        """AC-05 success line. The ledger rows are BLOCKED BY Phase 5."""
        result = self.start_checkout()
        page = self.pay(result, 'S1', follow=True)
        self.assertContains(page, 'پرداخت با موفقیت انجام شد.')

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.ref_id, mock_service.get_transaction(
            payment.authority
        )['ref_id'])
        self.assertEqual(payment.gateway_fee, mock_service.mock_fee(150_000))
        self.assertIsNotNone(payment.paid_at)

        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(
            (order.order_status, order.payment_status, order.settlement_status),
            ('awaiting_seller', 'paid', 'held'),
        )
        self.assertEqual(StockReservation.objects.get().status, 'committed')
        self.assertEqual(self.commit_movements(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 4)
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertEqual(len(self.audit_rows('payment.paid')), 1)
        # AC-05's "correct ledger rows" is BLOCKED BY Phase 5 (F-14); this test
        # neither writes nor fakes a ledger row.

    def test_ac05_forged_and_repeated_callbacks_create_no_extra_effects(self):
        """AC-05 forged + repeated lines (also the named T-05/T-06 evidence).

        The zero-new-ledger-rows half is BLOCKED BY Phase 5; the stock, payment
        and audit effects are proved once here.
        """
        result = self.start_checkout()
        self.pay(result, 'S1')  # gateway paid, browser return not followed

        client = Client()
        for _ in range(4):
            self.assertEqual(
                self.fire(result.payment.authority, client=client).status_code,
                200,
            )
        forged = self.fire('FORGED-AC05-0123456789', client=client)
        self.assertEqual(forged.status_code, 404)

        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(Payment.objects.filter(status='paid').count(), 1)
        self.assertEqual(Order.objects.filter(
            order_status='awaiting_seller'
        ).count(), 1)
        self.assertEqual(self.commit_movements(), 1)
        self.assertEqual(len(self.history_rows(result.order.id)), 1)
        self.assertEqual(len(self.audit_rows('payment.paid')), 1)
        self.assertEqual(len(self.audit_rows('security.forged_callback')), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 4)
        self.assertEqual(self.product.stock_reserved, 0)

    def test_ac05_lost_and_abandoned_payments_wait_for_phase5_jobs(self):
        """AC-05: user-never-returned (S5) and abandoned (S4) leave honest
        state for the reconciliation/expiry jobs, which are BLOCKED BY Phase 5.
        """
        lost = self.start_checkout()
        self.assertEqual(self.pay(lost, 'S5').status_code, 200)
        lost_payment = Payment.objects.get(pk=lost.payment.id)
        self.assertEqual(lost_payment.status, 'initiated')

        # the first checkout consumed the cart; fill it again for a second
        # order so both situations can be observed in one test
        from cart.services import add_to_cart
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        abandoned = self.start_checkout()
        self.assertEqual(self.pay(abandoned, 'S4').status_code, 200)
        abandoned_payment = Payment.objects.get(pk=abandoned.payment.id)
        self.assertEqual(abandoned_payment.status, 'initiated')

        self.assertEqual(Payment.objects.filter(status='paid').count(), 0)
        self.assertEqual(
            StockReservation.objects.filter(status='active').count(), 2
        )
        for order_id in (lost.order.id, abandoned.order.id):
            order = Order.objects.get(pk=order_id)
            self.assertEqual(order.order_status, 'pending_payment')
            self.assertEqual(order.payment_status, 'initiated')
        # The job that calls inquire (S5) and the TTL release (S4) are Phase 5;
        # no fake paid state or release is written in their absence.
