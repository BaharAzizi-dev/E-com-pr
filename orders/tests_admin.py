"""Phase 9 step 3 tests: admin orders/payments page and per-payment retry.

Covers filters (order/payment/settlement axes + seller), pagination, per-order
event history, the unknown-payments queue and the admin POST action that asks
the real gateway via ``inquire`` (never a forced override), with Audit Log and
role/CSRF protection.
"""
import uuid
from datetime import timedelta
from unittest import mock

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog
from ledger.models import LedgerEntry, LedgerTransaction
from orders.models import Order, OrderItem, OrderStatusHistory, Payment
from orders.tests import make_user
from payments.events import write_payment_event
from payments.gateway import GatewayUnavailable
from payments.tests_callback import CallbackTestBase
from refunds.tests_flow import RefundFlowTestBase


class AdminOrdersPageTests(RefundFlowTestBase):
    def test_filters_cover_three_axes_and_seller_and_are_paginated(self):
        first = self.make_order(status='awaiting_seller')
        second = self.make_order(status='completed')
        cancelled = self.make_order(status='cancelled')

        other_seller = make_user(
            '0911' + str(uuid.uuid4().int)[:7], roles=('buyer', 'seller')
        )
        from catalog.models import SellerProfile

        SellerProfile.objects.create(
            user_id=other_seller.id,
            store_name='Other Shop',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=timezone.now(),
        )
        other_store = self.store.__class__.objects.create(
            seller_id=other_seller.id,
            category_id=self.category.id,
            name='Other Shop',
            description='',
            status='active',
        )
        token = uuid.uuid4().hex
        now = timezone.now()
        other_order = Order.objects.create(
            order_number=f'OTHER-{token}',
            buyer_id=self.buyer.id,
            store_id=other_store.id,
            seller_id=other_seller.id,
            order_status='accepted',
            payment_status='paid',
            settlement_status='held',
            subtotal_p=1200000,
            buyer_fee_bps=0,
            buyer_fee_b=0,
            amount_a=1200000,
            commission_bps=500,
            commission_c=60000,
            seller_net_s=1140000,
            idempotency_key=f'other-{token}',
            expires_at=now + timedelta(minutes=15),
            paid_at=now,
            accepted_at=now,
        )
        OrderItem.objects.create(
            order_id=other_order.id,
            product_id=self.product.id,
            product_name=self.product.name,
            unit_price=self.product.price,
            quantity=1,
            line_total=self.product.price,
        )

        client = self.login(self.admin)
        body = client.get('/manage/orders/').content.decode()
        for order in (first, second, cancelled, other_order):
            self.assertIn(order.order_number, body)

        # order axis filter
        body = client.get('/manage/orders/?status=awaiting_seller').content.decode()
        self.assertIn(first.order_number, body)
        self.assertNotIn(second.order_number, body)
        self.assertNotIn(cancelled.order_number, body)
        self.assertNotIn(other_order.order_number, body)
        # payment axis filter
        body = client.get('/manage/orders/?status=paid').content.decode()
        self.assertIn(first.order_number, body)
        self.assertIn(second.order_number, body)
        self.assertIn(other_order.order_number, body)
        self.assertNotIn(cancelled.order_number, body)
        body = client.get('/manage/orders/?status=none').content.decode()
        self.assertIn(cancelled.order_number, body)
        self.assertNotIn(first.order_number, body)
        self.assertNotIn(second.order_number, body)
        # settlement axis filter
        body = client.get('/manage/orders/?status=credited').content.decode()
        self.assertIn(second.order_number, body)
        self.assertNotIn(first.order_number, body)
        self.assertNotIn(cancelled.order_number, body)
        self.assertNotIn(other_order.order_number, body)
        # seller filter (by id)
        body = client.get(
            f'/manage/orders/?seller={other_seller.id}'
        ).content.decode()
        self.assertIn(other_order.order_number, body)
        self.assertNotIn(first.order_number, body)
        self.assertNotIn(second.order_number, body)
        # seller filter (by store name text)
        body = client.get('/manage/orders/?seller=Other+Shop').content.decode()
        self.assertIn(other_order.order_number, body)
        self.assertNotIn(first.order_number, body)

        # pagination: add enough orders to need a second page
        for _ in range(21):
            self.make_order(status='awaiting_seller')
        page1 = client.get('/manage/orders/?status=awaiting_seller').content.decode()
        self.assertIn('صفحهٔ 1 از 2', page1)
        self.assertIn('?status=awaiting_seller&amp;page=2', page1)
        page2 = client.get(
            '/manage/orders/?status=awaiting_seller&page=2'
        ).content.decode()
        self.assertIn('صفحهٔ 2 از 2', page2)
        self.assertIn(first.order_number, page2)  # oldest-created order ends up here

    def test_event_history_shows_order_history_payment_and_payment_events(self):
        order = self.make_order(status='awaiting_seller')
        OrderStatusHistory.objects.create(
            order_id=order.id,
            from_status='pending_payment',
            to_status='awaiting_seller',
            actor_type='system',
            reason='payment_verified',
        )
        payment = Payment.objects.get(order_id=order.id)
        write_payment_event(
            payment.id, 'verify', {'status': 'paid', 'ref_id': payment.ref_id}
        )
        body = self.login(self.admin).get('/manage/orders/').content.decode()
        self.assertIn('<details>', body)
        self.assertIn('تاریخچهٔ رویدادها و پرداخت‌های سفارش', body)
        self.assertIn('در انتظار پرداخت', body)
        self.assertIn('در انتظار فروشنده', body)
        self.assertIn('payment_verified', body)
        self.assertIn(f'#{payment.id}', body)
        self.assertIn('verify', body)
        self.assertIn(payment.ref_id, body)

    def test_page_is_admin_only_read_only_and_csrf_protected(self):
        self.make_order(status='awaiting_seller')
        for user in (self.buyer, self.seller):
            self.assertEqual(
                self.login(user).get('/manage/orders/').status_code, 404
            )
        client = self.login(self.admin)
        self.assertEqual(client.post('/manage/orders/').status_code, 405)
        anonymous = Client()
        self.assertEqual(anonymous.get('/manage/orders/').status_code, 302)


class AdminUnknownPaymentRetryTests(CallbackTestBase):
    def setUp(self):
        super().setUp()
        self.admin = make_user('0900' + str(uuid.uuid4().int)[:7], roles=('admin',))

    def login(self, user):
        client = Client()
        client.force_login(user)
        return client

    def make_unknown_payment(self):
        """Real checkout + paid gateway; the callback verify is unreachable."""
        result = self.start_checkout()
        self.assertEqual(self.pay(result, 'S1').status_code, 302)

        class BrokenGateway:
            def verify(self, **kwargs):
                raise GatewayUnavailable('gateway down')

        with mock.patch(
            'payments.verify.get_gateway', return_value=BrokenGateway()
        ):
            response = self.fire(result.payment.authority)
        self.assertEqual(response.status_code, 200)
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'unknown')
        self.assertEqual(payment.failure_reason, 'gateway_error')
        return result

    def ledger_state(self, order_id):
        txs = LedgerTransaction.objects.filter(ref_type='order', ref_id=order_id)
        entries = LedgerEntry.objects.filter(tx_id__in=txs.values('id'))
        return list(txs.values_list('event_type', flat=True)), list(
            entries.values_list('account', 'amount')
        )

    def test_unknown_queue_lists_payment_and_retry_pays_via_inquiry(self):
        result = self.make_unknown_payment()
        client = self.login(self.admin)

        body = client.get('/manage/orders/').content.decode()
        self.assertIn('id="unknown-payments"', body)
        self.assertIn(f'/manage/payments/{result.payment.id}/reconcile/', body)
        self.assertIn(result.order.order_number, body)
        self.assertIn('خطای ارتباط با درگاه هنگام تأیید', body)
        self.assertIn('بررسی دوباره با درگاه', body)
        self.assertIn(self.buyer.display_name or '—', body)

        response = client.post(
            f'/manage/payments/{result.payment.id}/reconcile/'
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'], reverse('admin_orders') + '#unknown-payments'
        )
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'paid')
        self.assertTrue(payment.ref_id)
        self.assertIsNotNone(payment.paid_at)
        self.assertEqual(payment.last_inquiry_result, 'paid')
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(order.settlement_status, 'held')
        event_types, entries = self.ledger_state(order.id)
        self.assertEqual(event_types, ['payment_paid'])
        self.assertTrue(entries)
        self.assertEqual(sum(amount for _, amount in entries), 0)
        audit = AuditLog.objects.get(
            action='payment.reconciled', target_id=payment.id
        )
        self.assertEqual(audit.actor_user_id, self.admin.id)
        self.assertEqual(audit.target_type, 'payment')
        self.assertEqual(audit.before_state, {'status': 'unknown'})
        self.assertEqual(audit.after_state['status'], 'paid')
        self.assertEqual(audit.after_state['result'], 'paid')

        # Queue is now empty and repeating the retry is a safe no-op.
        body = client.get('/manage/orders/').content.decode()
        self.assertNotIn(
            f'/manage/payments/{result.payment.id}/reconcile/', body
        )
        ledger_before = self.ledger_state(order.id)
        audit_count = AuditLog.objects.filter(action='payment.reconciled').count()
        response = client.post(
            f'/manage/payments/{result.payment.id}/reconcile/'
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Payment.objects.get(pk=payment.id).status, 'paid')
        self.assertEqual(self.ledger_state(order.id), ledger_before)
        self.assertEqual(
            AuditLog.objects.filter(action='payment.reconciled').count(),
            audit_count,
        )

    def test_unreachable_inquire_keeps_unknown_and_records_error(self):
        result = self.make_unknown_payment()
        client = self.login(self.admin)

        class BrokenGateway:
            def inquire(self, **kwargs):
                raise GatewayUnavailable('gateway down')

        with mock.patch(
            'payments.reconciliation.get_gateway', return_value=BrokenGateway()
        ):
            response = client.post(
                f'/manage/payments/{result.payment.id}/reconcile/'
            )
        self.assertEqual(response.status_code, 302)
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'unknown')
        self.assertEqual(payment.last_inquiry_result, 'error')
        self.assertIsNotNone(payment.last_inquired_at)
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'unknown')
        self.assertEqual(self.ledger_state(order.id), ([], []))
        audit = AuditLog.objects.get(
            action='payment.reconciled', target_id=payment.id
        )
        self.assertEqual(audit.actor_user_id, self.admin.id)
        self.assertEqual(audit.after_state['status'], 'unknown')
        self.assertEqual(audit.after_state['result'], 'error')

    def test_retry_is_admin_only_post_only_csrf_protected_and_404_unknown(self):
        result = self.make_unknown_payment()
        url = f'/manage/payments/{result.payment.id}/reconcile/'
        self.assertEqual(Client().post(url).status_code, 302)  # anonymous -> login
        for user in (self.buyer, self.seller):
            self.assertEqual(self.login(user).post(url).status_code, 404)
            self.assertEqual(self.login(user).get(url).status_code, 404)
        client = self.login(self.admin)
        self.assertEqual(client.get(url).status_code, 405)
        self.assertEqual(
            client.post('/manage/payments/999999/reconcile/').status_code, 404
        )
        # status never changed by the rejected requests
        self.assertEqual(
            Payment.objects.get(pk=result.payment.id).status, 'unknown'
        )
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.admin)
        self.assertEqual(csrf_client.post(url).status_code, 403)
        self.assertEqual(
            Payment.objects.get(pk=result.payment.id).status, 'unknown'
        )
        self.assertFalse(
            AuditLog.objects.filter(action='payment.reconciled').exists()
        )
