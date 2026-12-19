"""Phase 9 step 8: named AC-12 (Demo Mode) acceptance matrix.

Drives every P0 scenario from PRD 12.3 through the real checkout, mock pay
page, callback handler, reconciliation job, reservation expiry and refund
service, and checks the documented outcome (payment/order state, reservation,
wallet and balanced ledger rows). No card data is ever requested by the pay
page. S12 refund modes run through the real refund state machine and mock
adapter.
"""
import os
import re
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import override_settings
from django.utils import timezone

from cart.models import Cart
from cart.services import add_to_cart
from core.models import AuditLog
from inventory.models import StockReservation
from inventory.services import expire_reservations
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from orders.checkout import retry_payment
from orders.models import Order, Payment
from payments.reconciliation import reconcile_payments
from payments.tests_callback import CALLBACK_URL, NO_CARD_MARKERS, CallbackTestBase
from refunds.models import Refund
from refunds.services import poll_refunds
from refunds.tests_flow import RefundFlowTestBase
from wallet.services import get_wallet


@override_settings(PAYMENT_MODE='mock')
class Ac12GatewayScenarioMatrixTests(CallbackTestBase):
    def _new_checkout(self):
        cart = Cart.objects.filter(user_id=self.buyer.id).first()
        if cart is not None:
            cart.delete()
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        return self.start_checkout()

    def _open_pay_page(self, result):
        response = self.client.get(f'/mock-gateway/pay/{result.payment.authority}')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        # The random CSRF token value is not card data; strip the hidden
        # token input so a token containing e.g. "cvv" cannot flake the scan.
        scanned = re.sub(
            r'<input[^>]*name="csrfmiddlewaretoken"[^>]*>', '', html
        ).lower()
        for marker in NO_CARD_MARKERS:
            self.assertNotIn(marker, scanned)
        self.assertNotIn('شماره کارت', html)
        return response

    def _browser_return(self, result, scenario):
        """Choose a scenario on the pay page and follow the browser callback."""
        response = self.client.post(
            f'/mock-gateway/pay/{result.payment.authority}',
            {'scenario': scenario},
        )
        self.assertEqual(response.status_code, 302)
        callback = self.client.get(response['Location'])
        self.assertEqual(callback.status_code, 200)
        return callback

    def _ledger_counts(self, order_id):
        txs = LedgerTransaction.objects.filter(
            event_type='payment_paid', ref_type='order', ref_id=order_id
        )
        entries = LedgerEntry.objects.filter(tx_id__in=txs.values('id'))
        return txs.count(), entries.count()

    def test_ac12_s1_success_pays_once_and_posts_one_balanced_ledger_set(self):
        result = self._new_checkout()
        self._open_pay_page(result)
        callback = self._browser_return(result, 'S1')
        self.assertContains(callback, 'پرداخت با موفقیت انجام شد.')

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'paid')
        self.assertTrue(payment.ref_id)
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(order.settlement_status, 'held')
        self.assertEqual(StockReservation.objects.get().status, 'committed')

        self.assertEqual(self._ledger_counts(order.id), (1, 4))
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], order.seller_net_s)
        self.assertEqual(wallet['available'], 0)
        self.assertEqual(AuditLog.objects.filter(action='payment.paid').count(), 1)

    def test_ac12_s2_s3_failures_keep_reservation_for_retry_or_ttl_release(self):
        # S2 decline: failed, reservation held, retry pays the same order once.
        declined = self._new_checkout()
        self._browser_return(declined, 'S2')
        order = Order.objects.get(pk=declined.order.id)
        self.assertEqual(order.payment_status, 'failed')
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(
            StockReservation.objects.get(
                order_item_id=order.items.get().id
            ).status,
            'active',
        )
        self.assertEqual(self._ledger_counts(order.id), (0, 0))

        retried = retry_payment(
            self.buyer.id,
            order_id=order.id,
            callback_url=CALLBACK_URL,
        )
        self.assertNotEqual(retried.payment.authority, declined.payment.authority)
        self._browser_return(retried, 'S1')
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertFalse(Payment.objects.get(pk=declined.payment.id).status == 'paid')
        self.assertEqual(self._ledger_counts(order.id), (1, 4))
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(self.seller.id))

        # S3 user cancel: failed; the reservation is held until TTL, then the
        # real expiry service releases stock and cancels the order.
        cancelled = self._new_checkout()
        self._browser_return(cancelled, 'S3')
        s3_order = Order.objects.get(pk=cancelled.order.id)
        self.assertEqual(s3_order.payment_status, 'failed')
        self.assertEqual(s3_order.order_status, 'pending_payment')
        reservation = StockReservation.objects.get(
            order_item_id=s3_order.items.get().id
        )
        self.assertEqual(reservation.status, 'active')
        self.assertEqual(self._ledger_counts(s3_order.id), (0, 0))

        expired = expire_reservations(now=timezone.now() + timedelta(minutes=16))
        self.assertIn(reservation.id, expired)
        reservation.refresh_from_db()
        s3_order.refresh_from_db()
        self.assertEqual(reservation.status, 'expired')
        self.assertEqual(s3_order.order_status, 'cancelled')
        self.assertEqual(s3_order.cancel_reason, 'reservation_expired')
        self.assertEqual(self._ledger_counts(s3_order.id), (0, 0))

    def test_ac12_s4_s5_abandoned_and_lost_callback_follow_reconcile_and_ttl(self):
        # S5 lost callback: gateway paid but no callback reached the shop.
        lost = self._new_checkout()
        response = self.client.post(
            f'/mock-gateway/pay/{lost.payment.authority}', {'scenario': 'S5'}
        )
        self.assertEqual(response.status_code, 200)
        payment = Payment.objects.get(pk=lost.payment.id)
        self.assertEqual(payment.status, 'initiated')
        order = Order.objects.get(pk=lost.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(self._ledger_counts(order.id), (0, 0))

        changed = reconcile_payments(older_than_minutes=0)
        self.assertIn(lost.payment.id, changed)
        payment.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(self._ledger_counts(order.id), (1, 4))
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(self.seller.id))

        # S4 window closed: stays initiated until reconciliation marks it
        # failed(abandoned); the reservation holds until TTL then is released.
        abandoned = self._new_checkout()
        response = self.client.post(
            f'/mock-gateway/pay/{abandoned.payment.authority}',
            {'scenario': 'S4'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Payment.objects.get(pk=abandoned.payment.id).status, 'initiated'
        )
        changed = reconcile_payments(older_than_minutes=0)
        self.assertIn(abandoned.payment.id, changed)
        payment = Payment.objects.get(pk=abandoned.payment.id)
        self.assertEqual(payment.status, 'failed')
        self.assertEqual(payment.failure_reason, 'abandoned')
        order = Order.objects.get(pk=abandoned.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'failed')
        reservation = StockReservation.objects.get(
            order_item_id=order.items.get().id
        )
        self.assertEqual(reservation.status, 'active')
        self.assertEqual(self._ledger_counts(order.id), (0, 0))

        expired = expire_reservations(now=timezone.now() + timedelta(minutes=16))
        self.assertIn(reservation.id, expired)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.cancel_reason, 'reservation_expired')
        self.assertEqual(self._ledger_counts(order.id), (0, 0))

    def test_ac12_s6_duplicate_and_s10_forged_callbacks(self):
        # S6: the gateway fires one server callback and then the browser
        # callback arrives too; repeated delivery must credit exactly once.
        duplicate = self._new_checkout()
        self._browser_return(duplicate, 'S6')
        order = Order.objects.get(pk=duplicate.order.id)
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(self._ledger_counts(order.id), (1, 4))
        wallet_after = get_wallet(self.seller.id)
        self.assertEqual(wallet_after['pending'], order.seller_net_s)

        for _ in range(3):
            extra = self.fire(Payment.objects.get(pk=duplicate.payment.id).authority)
            self.assertEqual(extra.status_code, 200)
        self.assertEqual(self._ledger_counts(order.id), (1, 4))
        self.assertEqual(get_wallet(self.seller.id)['pending'], wallet_after['pending'])
        self.assertTrue(ledger_is_balanced())
        self.assertTrue(wallet_matches_ledger(self.seller.id))

        # S10 forged callback: the pay page sends a lying Status=OK for an
        # authority that does not exist. It is rejected and recorded; the
        # order/payment/ledger do not move.
        forged = self._new_checkout()
        before_orders = Order.objects.count()
        before_ledger = LedgerTransaction.objects.count()
        response = self.client.post(
            f'/mock-gateway/pay/{forged.payment.authority}',
            {'scenario': 'S10'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Payment.objects.get(pk=forged.payment.id).status, 'initiated'
        )
        forged_order = Order.objects.get(pk=forged.order.id)
        self.assertEqual(forged_order.order_status, 'pending_payment')
        self.assertEqual(forged_order.payment_status, 'initiated')
        self.assertEqual(self._ledger_counts(forged_order.id), (0, 0))
        self.assertEqual(Order.objects.count(), before_orders)
        self.assertEqual(LedgerTransaction.objects.count(), before_ledger)
        self.assertTrue(
            AuditLog.objects.filter(action='security.forged_callback').exists()
        )
        self.assertEqual(self.fire('DOES-NOT-EXIST').status_code, 404)


@override_settings(PAYMENT_MODE='mock')
class Ac12RefundModeMatrixTests(RefundFlowTestBase):
    def _reject_paid_order(self):
        order = self.make_order(status='awaiting_seller')
        seller = self.login(self.seller)
        response = seller.post(
            f'/sell/orders/{order.id}/reject/', {'reason': 'ناموجود شد'}
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'rejected')
        self.assertEqual(order.payment_status, 'refund_pending')
        return order

    def test_ac12_s12_refund_modes_success_delayed_and_fail_through_real_flow(self):
        # success -> refunded with balanced compensating ledger rows.
        success_order = self._reject_paid_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            poll_refunds(threshold_seconds=0)
        success_order.refresh_from_db()
        success_refund = Refund.objects.get(order_id=success_order.id)
        self.assertEqual(success_refund.status, 'success')
        self.assertEqual(success_order.payment_status, 'refunded')
        entries = self.refund_ledger_entries(success_refund.id)
        self.assertIsNotNone(entries)
        self.assertEqual(sum(entries.values()), 0)
        self.assertEqual(self.refund_tx_count(success_refund.id), 1)

        # delayed -> stays refund_pending; only the later inquiry confirms it.
        delayed_order = self._reject_paid_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'delayed'}):
            poll_refunds(threshold_seconds=0)
        delayed_order.refresh_from_db()
        delayed_refund = Refund.objects.get(order_id=delayed_order.id)
        self.assertEqual(delayed_refund.status, 'pending')
        self.assertEqual(delayed_order.payment_status, 'refund_pending')
        self.assertEqual(self.refund_tx_count(delayed_refund.id), 0)
        self.assertIsNone(self.refund_ledger_entries(delayed_refund.id))

        with connection.cursor() as cur:
            cur.execute(
                'UPDATE mock_gateway.mock_transaction '
                "SET refunded_at = now() - interval '1 second' "
                'WHERE ref_id = (SELECT ref_id FROM payment WHERE order_id = %s)',
                [delayed_order.id],
            )
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'delayed'}):
            result = poll_refunds(
                now=timezone.now() + timedelta(seconds=61), threshold_seconds=0
            )
        self.assertIn(delayed_refund.id, result['finished'])
        delayed_refund.refresh_from_db()
        delayed_order.refresh_from_db()
        self.assertEqual(delayed_refund.status, 'success')
        self.assertEqual(delayed_order.payment_status, 'refunded')
        entries = self.refund_ledger_entries(delayed_refund.id)
        self.assertEqual(sum(entries.values()), 0)
        self.assertEqual(self.refund_tx_count(delayed_refund.id), 1)

        # fail -> refund_failed and the order sits in the admin queue; no
        # refund ledger rows are invented.
        failed_order = self._reject_paid_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'fail'}):
            poll_refunds(threshold_seconds=0)
        failed_order.refresh_from_db()
        failed_refund = Refund.objects.get(order_id=failed_order.id)
        self.assertEqual(failed_refund.status, 'failed')
        self.assertEqual(failed_order.payment_status, 'refund_failed')
        self.assertEqual(self.refund_tx_count(failed_refund.id), 0)
        self.assertIsNone(self.refund_ledger_entries(failed_refund.id))
        queue = self.login(self.admin).get('/manage/refunds/').content.decode()
        self.assertIn(failed_order.order_number, queue)
        self.assertEqual(
            AuditLog.objects.filter(
                action__startswith='refund.', target_type='refund',
                target_id=failed_refund.id,
            ).exists(),
            True,
        )
        self.assertTrue(ledger_is_balanced())
