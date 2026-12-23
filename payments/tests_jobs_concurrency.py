"""Concurrency proof for the two Phase 5 jobs (PRD 5.3.4, BR-12).

The scheduler may run the same job twice at once (two processes, an overlapping
tick, a manual run). These tests start both real job functions from two threads
behind a barrier on PostgreSQL and assert the observable side effects happen
exactly once:

* ``expire_reservations``: one release, one expiry movement, one cancellation.
* ``reconcile_payments``: one paid payment, one ledger set, one order transition.

The project uses unmanaged models over pre-created tables, so the usual
TransactionTestCase flush ignores them. Every test deletes the rows it commits.
The ledger and Audit Log are append-only at the database level, so their
triggers are disabled only for this test cleanup; production code never does
this.
"""
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile, StockMovement
from core.models import Product, Store, User
from inventory.services import expire_reservations, reserve_order_lines
from ledger.models import LedgerEntry, LedgerTransaction
from orders.models import Order, OrderItem, Payment
from payments import mock_service
from payments.reconciliation import reconcile_payments

# Delete in foreign-key dependency order. The ledger/audit triggers are
# disabled only while clearing these two append-only tables.
CLEANUP_TABLES = (
    'mock_gateway.mock_transaction',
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


def clear_job_tables():
    """Delete committed domain rows, bypassing append-only cleanup triggers."""
    with connection.cursor() as cur:
        cur.execute('ALTER TABLE ledger_entry DISABLE TRIGGER USER')
        cur.execute('ALTER TABLE ledger_transaction DISABLE TRIGGER USER')
        cur.execute('ALTER TABLE audit_log DISABLE TRIGGER USER')
        try:
            for table in CLEANUP_TABLES:
                cur.execute(f'DELETE FROM "{table}"' if '.' not in table else f'DELETE FROM {table}')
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


def make_order(buyer_id, store_id, seller_id, *, payment_status='initiated'):
    token = uuid.uuid4().hex
    return Order.objects.create(
        order_number=f'JOB-RACE-{token}',
        buyer_id=buyer_id,
        store_id=store_id,
        seller_id=seller_id,
        order_status='pending_payment',
        payment_status=payment_status,
        settlement_status='not_applicable',
        subtotal_p=1000,
        buyer_fee_bps=0,
        buyer_fee_b=0,
        amount_a=1000,
        commission_bps=500,
        commission_c=50,
        seller_net_s=950,
        idempotency_key=f'job-race-{token}',
        expires_at=timezone.now() + timedelta(minutes=15),
    )


class JobConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.assertEqual(
            connection.vendor, 'postgresql',
            'the job concurrency tests must run on PostgreSQL, not SQLite.',
        )
        clear_job_tables()
        now = timezone.now()
        self.category = Category.objects.create(
            name='Job Race Cat', is_active=True, sort_order=0
        )
        self.seller = make_user('09180000001', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Job Race Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09180000002', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Job Race Store',
            description='',
            status='active',
        )

    def tearDown(self):
        clear_job_tables()

    def _product_with_order(self, name):
        product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name=name,
            description='',
            price=1000,
            stock_on_hand=1,
            stock_reserved=0,
            is_active=True,
        )
        order = make_order(self.buyer.id, self.store.id, self.seller.id)
        item = OrderItem.objects.create(
            order_id=order.id,
            product_id=product.id,
            product_name=product.name,
            unit_price=product.price,
            quantity=1,
            line_total=product.price,
        )
        return product, order, item

    def _run_together(self, func):
        connections.close_all()

        def attempt():
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                return func()
            finally:
                connections.close_all()

        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt) for _ in range(2)]
            return [future.result() for future in futures]

    def test_expire_reservations_twice_at_once_expires_once(self):
        product, order, item = self._product_with_order('Expire Race Product')
        # No payment attempt is in flight, so the expiry job may cancel it.
        order.payment_status = 'none'
        order.save(update_fields=['payment_status'])
        reservation = reserve_order_lines(
            [{'order_item_id': item.id, 'product_id': product.id, 'quantity': 1}],
            expires_at=timezone.now() - timedelta(seconds=1),
        )[0]

        results = self._run_together(expire_reservations)
        expired = [reservation_id for result in results for reservation_id in result]

        self.assertEqual(expired, [reservation.id])
        reservation.refresh_from_db()
        product.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(reservation.status, 'expired')
        self.assertEqual(product.stock_reserved, 0)
        self.assertEqual(product.stock_on_hand, 1)
        self.assertEqual(
            StockMovement.objects.filter(
                ref_type='order_item', ref_id=item.id, movement_type='expire'
            ).count(),
            1,
        )
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.cancel_reason, 'reservation_expired')

    def test_reconcile_payments_twice_at_once_pays_once(self):
        product, order, item = self._product_with_order('Reconcile Race Product')
        reservation = reserve_order_lines(
            [{'order_item_id': item.id, 'product_id': product.id, 'quantity': 1}],
        )[0]
        authority, _ = mock_service.create_transaction(
            amount=order.amount_a,
            callback_url='http://test/callback/',
            order_ref=order.id,
        )
        # Gateway paid, but the browser return is withheld (scenario S5).
        mock_service.pay(authority, 'S5')
        payment = Payment.objects.create(
            order_id=order.id,
            provider='mock',
            authority=authority,
            amount=order.amount_a,
            status='initiated',
            idempotency_key=f'job-race-pay-{uuid.uuid4().hex}',
        )

        results = self._run_together(
            lambda: reconcile_payments(older_than_minutes=0, limit=200)
        )

        payment.refresh_from_db()
        order.refresh_from_db()
        reservation.refresh_from_db()
        product.refresh_from_db()
        self.assertIn(payment.id, [payment_id for result in results for payment_id in result])
        self.assertEqual(payment.status, 'paid')
        self.assertIsNotNone(payment.ref_id)

        transactions = LedgerTransaction.objects.filter(
            event_type='payment_paid', ref_type='order', ref_id=order.id
        )
        self.assertEqual(transactions.count(), 1)
        self.assertEqual(
            LedgerEntry.objects.filter(tx_id=transactions.get().id).count(), 4
        )
        self.assertEqual(
            sum(
                LedgerEntry.objects.filter(tx_id=transactions.get().id)
                .values_list('amount', flat=True)
            ),
            0,
        )

        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(order.settlement_status, 'held')
        self.assertEqual(reservation.status, 'committed')
        self.assertEqual(product.stock_on_hand, 0)
        self.assertEqual(product.stock_reserved, 0)
        # Exactly one transition row means the second run changed nothing.
        self.assertEqual(
            Order.objects.get(pk=order.id).order_status, 'awaiting_seller'
        )
        with connection.cursor() as cur:
            cur.execute(
                'SELECT COUNT(*) FROM order_status_history WHERE order_id = %s',
                [order.id],
            )
            self.assertEqual(cur.fetchone()[0], 1)
