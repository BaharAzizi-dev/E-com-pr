"""Concurrency proof for Phase 7 refund polling (T-17, T-35, PRD 5.3.4).

``poll_refunds`` is safe to run twice and concurrently: two workers racing to
start or confirm the same order's refund must create one ``Refund`` row and one
zero-sum ledger set. These tests start the real service from two threads on
PostgreSQL and assert the observable effects happen exactly once.
"""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile
from core.models import Product, Store, User
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import post_payment_paid
from orders.models import Order, OrderItem, Payment
from refunds.models import Refund
from refunds.services import poll_refunds, request_refund

CLEANUP_TABLES = (
    'refund',
    'payment_event',
    'payment',
    'ledger_entry',
    'ledger_transaction',
    'audit_log',
    'notification',
    'order_status_history',
    'stock_reservation',
    'stock_movement',
    'order_item',
    'shop_order',
    'product_image',
    'product',
    'store',
    'seller_profile',
    'user_role',
    'app_user',
    'category',
)


def clear_tables():
    with connection.cursor() as cur:
        cur.execute('DELETE FROM mock_gateway.mock_transaction')
        cur.execute('ALTER TABLE ledger_entry DISABLE TRIGGER USER')
        cur.execute('ALTER TABLE ledger_transaction DISABLE TRIGGER USER')
        cur.execute('ALTER TABLE audit_log DISABLE TRIGGER USER')
        try:
            for table in CLEANUP_TABLES:
                cur.execute(f'DELETE FROM "{table}"')
        finally:
            cur.execute('ALTER TABLE ledger_entry ENABLE TRIGGER USER')
            cur.execute('ALTER TABLE ledger_transaction ENABLE TRIGGER USER')
            cur.execute('ALTER TABLE audit_log ENABLE TRIGGER USER')


def make_user(phone, roles=()):
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO app_user(phone,display_name,status,created_at) "
            "VALUES(%s,%s,'active',%s) RETURNING id",
            [phone, phone, now],
        )
        uid = cur.fetchone()[0]
        for role in roles:
            cur.execute(
                "INSERT INTO user_role(user_id,role,status,created_at) "
                "VALUES(%s,%s,'active',%s) ON CONFLICT DO NOTHING",
                [uid, role, now],
            )
    return User.objects.get(id=uid)


def run_together(first, second):
    barrier = Barrier(2)

    def wrapped(func):
        def run():
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                return ('ok', func())
            except Exception as exc:  # noqa: BLE001 - surfaced to the assertion
                return ('error', repr(exc))
            finally:
                connections.close_all()
        return run

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(wrapped(first)), pool.submit(wrapped(second))]
        return [future.result(timeout=30) for future in futures]


class RefundPollConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.assertEqual(
            connection.vendor, 'postgresql',
            'refund concurrency must run on PostgreSQL, not SQLite.',
        )
        clear_tables()
        now = timezone.now()
        self.category = Category.objects.create(
            name='Refund Race Cat', is_active=True, sort_order=0
        )
        self.seller = make_user('09193000001', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Refund Race Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09193000002', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Refund Race Store',
            description='',
            status='active',
        )
        self.product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Refund Race Product',
            description='',
            price=1200000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )

    def make_refund_pending_order(self):
        token = uuid.uuid4().hex
        now = timezone.now()
        order = Order.objects.create(
            order_number=f'REF-RACE-{token}',
            buyer_id=self.buyer.id,
            store_id=self.store.id,
            seller_id=self.seller.id,
            order_status='cancelled',
            payment_status='refund_pending',
            settlement_status='not_applicable',
            subtotal_p=1200000,
            buyer_fee_bps=0,
            buyer_fee_b=0,
            amount_a=1200000,
            commission_bps=500,
            commission_c=60000,
            seller_net_s=1140000,
            idempotency_key=f'ref-race-{token}',
            expires_at=now + timedelta(minutes=15),
            cancel_reason='sla_expired',
            cancelled_by='system',
            cancelled_at=now,
        )
        OrderItem.objects.create(
            order_id=order.id,
            product_id=self.product.id,
            product_name=self.product.name,
            unit_price=self.product.price,
            quantity=1,
            line_total=self.product.price,
        )
        ref_id = f'REF-RACE-R-{token}'
        payment = Payment.objects.create(
            order_id=order.id,
            provider='mock',
            authority=f'REF-RACE-A-{token}',
            ref_id=ref_id,
            amount=order.amount_a,
            gateway_fee=12000,
            status='paid',
            idempotency_key=f'ref-race-pay-{token}',
            paid_at=now,
        )
        post_payment_paid(payment=payment, order=order)
        with connection.cursor() as cur:
            cur.execute(
                'INSERT INTO mock_gateway.mock_transaction '
                '(authority, order_ref, amount, callback_url, status, ref_id, fee) '
                "VALUES (%s, %s, %s, 'http://testserver/cb', 'paid', %s, %s)",
                [payment.authority, str(order.id), order.amount_a, ref_id, 12000],
            )
        return order

    def refund_tx_count(self, refund_id):
        return LedgerTransaction.objects.filter(
            event_type='refund_before_completion',
            ref_type='refund', ref_id=refund_id,
        ).count()

    def test_two_concurrent_polls_start_one_refund_with_one_ledger_set(self):
        order = self.make_refund_pending_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            outcomes = run_together(
                lambda: poll_refunds(threshold_seconds=0),
                lambda: poll_refunds(threshold_seconds=0),
            )
        self.assertEqual(
            [outcome for outcome in outcomes if outcome[0] == 'error'], []
        )
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'refunded')
        self.assertEqual(Refund.objects.filter(order_id=order.id).count(), 1)
        refund = Refund.objects.get(order_id=order.id)
        self.assertEqual(refund.status, 'success')
        self.assertTrue(refund.provider_ref)
        self.assertEqual(self.refund_tx_count(refund.id), 1)
        tx = LedgerTransaction.objects.get(
            event_type='refund_before_completion',
            ref_type='refund', ref_id=refund.id,
        )
        self.assertEqual(
            sum(LedgerEntry.objects.filter(tx_id=tx.id).values_list('amount', flat=True)),
            0,
        )

    def test_two_concurrent_polls_confirm_a_delayed_refund_once(self):
        order = self.make_refund_pending_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'delayed'}):
            refund = request_refund(order, reason='sla_expired')
        self.assertEqual(refund.status, 'pending')
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE mock_gateway.mock_transaction "
                "SET refunded_at = now() - interval '1 second' "
                'WHERE ref_id = (SELECT ref_id FROM payment WHERE order_id = %s)',
                [order.id],
            )
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'delayed'}):
            outcomes = run_together(
                lambda: poll_refunds(
                    now=timezone.now() + timedelta(seconds=61), threshold_seconds=0
                ),
                lambda: poll_refunds(
                    now=timezone.now() + timedelta(seconds=61), threshold_seconds=0
                ),
            )
        self.assertEqual(
            [outcome for outcome in outcomes if outcome[0] == 'error'], []
        )
        finished = [
            refund_id for outcome in outcomes
            for refund_id in outcome[1]['finished']
        ]
        self.assertEqual(finished, [refund.id])
        refund.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(refund.status, 'success')
        self.assertEqual(order.payment_status, 'refunded')
        self.assertEqual(Refund.objects.filter(order_id=order.id).count(), 1)
        self.assertEqual(self.refund_tx_count(refund.id), 1)
