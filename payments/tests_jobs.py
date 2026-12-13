"""Phase 5 job tests (F-10, PRD 5.3.3/5.3.4, T-07, T-32, T-34 S4, AC-05).

The real mock gateway and the real services are used: a payment is paid
gateway-side but the browser return is withheld, then the reconciliation job
must find it. Expiry is driven through ``expire_reservations`` after forcing
one reservation past its TTL. No job result is faked.
"""
from datetime import timedelta

from django.db import connection
from django.urls import reverse
from django.utils import timezone

from inventory.models import StockReservation
from inventory.services import expire_reservations
from ledger.models import LedgerEntry, LedgerTransaction
from orders.models import Order, Payment
from payments.reconciliation import reconcile_payments
from payments.tests_callback import CallbackTestBase


class ReconciliationJobTests(CallbackTestBase):
    def assert_paid_with_one_ledger_set(self, result):
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'paid')
        self.assertTrue(payment.ref_id)
        self.assertIsNotNone(payment.gateway_fee)
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(order.settlement_status, 'held')
        self.assertEqual(StockReservation.objects.get().status, 'committed')
        self.product.refresh_from_db()
        self.assertEqual((self.product.stock_on_hand, self.product.stock_reserved), (4, 0))

        transactions = LedgerTransaction.objects.filter(
            event_type='payment_paid', ref_type='order', ref_id=order.id
        )
        self.assertEqual(transactions.count(), 1)
        entries = LedgerEntry.objects.filter(tx_id=transactions.get().id)
        self.assertEqual(entries.count(), 4)
        self.assertEqual(sum(entries.values_list('amount', flat=True)), 0)

    def test_t07_user_never_returns_is_reconciled_to_awaiting_seller(self):
        result = self.start_checkout()
        # the gateway is paid but the browser return is never followed
        self.assertEqual(self.pay(result, 'S1').status_code, 302)
        self.assertEqual(Payment.objects.get(pk=result.payment.id).status, 'initiated')
        self.assertEqual(Order.objects.get(pk=result.order.id).order_status, 'pending_payment')

        changed = reconcile_payments(older_than_minutes=0)

        self.assertIn(result.payment.id, changed)
        self.assert_paid_with_one_ledger_set(result)
        # a second pass has nothing left to do and creates no second ledger set
        self.assertEqual(reconcile_payments(older_than_minutes=0), [])
        self.assert_paid_with_one_ledger_set(result)

    def test_t32_lost_callback_s5_is_found_by_inquire_and_paid(self):
        result = self.start_checkout()
        # S5 pays gateway-side and deliberately sends the shop no callback
        self.assertEqual(self.pay(result, 'S5').status_code, 200)
        self.assertEqual(Payment.objects.get(pk=result.payment.id).status, 'initiated')

        changed = reconcile_payments(older_than_minutes=0)

        self.assertIn(result.payment.id, changed)
        self.assert_paid_with_one_ledger_set(result)
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.last_inquiry_result, 'paid')
        self.assertIsNotNone(payment.last_inquired_at)

    def test_reconciliation_leaves_a_recent_payment_alone(self):
        result = self.start_checkout()
        self.assertEqual(reconcile_payments(), [])
        self.assertEqual(Payment.objects.get(pk=result.payment.id).status, 'initiated')

    def test_t34_s4_abandoned_payment_fails_then_ttl_releases_stock(self):
        result = self.start_checkout()
        self.assertEqual(self.pay(result, 'S4').status_code, 200)

        changed = reconcile_payments(older_than_minutes=0)

        self.assertIn(result.payment.id, changed)
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'failed')
        self.assertEqual(payment.failure_reason, 'abandoned')
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'failed')
        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.status, 'active')

        # Force this reservation past its TTL, then run the registered expiry
        # job's service exactly as the scheduler would.
        past = timezone.now() - timedelta(seconds=1)
        with connection.cursor() as cur:
            cur.execute(
                'UPDATE stock_reservation SET expires_at = %s WHERE id = %s',
                [past, reservation.id],
            )
            cur.execute(
                'UPDATE shop_order SET expires_at = %s WHERE id = %s',
                [past, order.id],
            )
        expired = expire_reservations()

        self.assertEqual(expired, [reservation.id])
        reservation.refresh_from_db()
        self.assertEqual(reservation.status, 'expired')
        order = Order.objects.get(pk=order.id)
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.cancel_reason, 'reservation_expired')
        self.assertEqual(order.cancelled_by, 'system')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 5)
        self.assertEqual(self.product.stock_reserved, 0)


class LedgerPaymentEventTests(CallbackTestBase):
    """T-04 ledger half and AC-05 repeated/forged zero-ledger-row lines."""

    @staticmethod
    def ledger_counts(order_id):
        tx = LedgerTransaction.objects.filter(
            event_type='payment_paid', ref_type='order', ref_id=order_id
        )
        entries = LedgerEntry.objects.filter(tx_id__in=tx.values('id'))
        return tx.count(), entries.count()

    def test_t04_decline_then_retry_posts_exactly_one_ledger_set(self):
        result = self.start_checkout()
        self.pay(result, 'S2', follow=True)  # declined: no ledger event
        self.assertEqual(self.ledger_counts(result.order.id), (0, 0))

        retry = self.buyer_client().post(
            reverse('payment_retry', args=[result.order.id])
        )
        self.assertEqual(retry.status_code, 302)
        page = self.buyer_client().post(
            retry['Location'], {'scenario': 'S1'}, follow=True
        )
        self.assertContains(page, 'پرداخت با موفقیت انجام شد.')

        self.assertEqual(Payment.objects.filter(status='paid').count(), 1)
        self.assertEqual(StockReservation.objects.count(), 1)
        self.assertEqual(self.ledger_counts(result.order.id), (1, 4))
        tx = LedgerTransaction.objects.get(
            event_type='payment_paid', ref_id=result.order.id
        )
        self.assertEqual(
            sum(LedgerEntry.objects.filter(tx_id=tx.id).values_list('amount', flat=True)),
            0,
        )

    def test_ac05_repeated_callbacks_add_no_ledger_rows(self):
        result = self.start_checkout()
        self.pay(result, 'S1', follow=True)
        self.assertEqual(self.ledger_counts(result.order.id), (1, 4))

        for _ in range(4):
            self.assertEqual(self.fire(result.payment.authority).status_code, 200)

        self.assertEqual(self.ledger_counts(result.order.id), (1, 4))
        self.assertEqual(
            LedgerTransaction.objects.filter(ref_type='order').count(), 1
        )

    def test_ac05_forged_callback_adds_no_ledger_rows(self):
        result = self.start_checkout()
        self.assertEqual(self.fire('FORGED-LEDGER-0123456789').status_code, 404)
        self.assertEqual(self.ledger_counts(result.order.id), (0, 0))
        self.assertEqual(LedgerTransaction.objects.count(), 0)
