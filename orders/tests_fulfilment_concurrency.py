"""Concurrency proof for Phase 6 completion and fulfilment jobs (F-11, F-12).

Two independent triggers can complete the same order: the buyer's Received
button and the auto-complete job, each possibly running twice (two workers, a
manual run). PRD 5.3.4 requires every job to be safe to run twice and
concurrently. These tests start the real functions from two threads behind a
barrier on PostgreSQL and assert the observable effects happen exactly once:

* completion by two clicks: one completion, one history row, one ledger set;
* auto-complete twice at once: one completion;
* Received racing auto-complete: one completion;
* seller-SLA job twice at once: one cancellation, one stock return.

The project uses unmanaged models over pre-created tables, so
``TransactionTestCase``'s flush ignores them. Each test deletes what it
committed; the append-only triggers are disabled only for that cleanup, never
in production code.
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
from inventory.models import StockReservation
from inventory.services import commit_reservation, reserve_order_lines
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import post_payment_paid
from orders.jobs import auto_complete_orders, enforce_seller_sla
from orders.models import Order, OrderItem, Payment
from orders.services import OrderTransitionError, transition_order

CLEANUP_TABLES = (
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
    """Run both callables behind a barrier and return their outcomes."""
    barrier = Barrier(2)

    def wrapped(func):
        def run():
            connections.close_all()
            try:
                barrier.wait(timeout=10)
                return ('ok', func())
            except OrderTransitionError as exc:
                return ('rejected', str(exc))
            except Exception as exc:  # noqa: BLE001 - surfaced to the assertion
                return ('error', repr(exc))
            finally:
                connections.close_all()
        return run

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(wrapped(first)), pool.submit(wrapped(second))]
        return [future.result(timeout=30) for future in futures]


class FulfilmentConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.assertEqual(
            connection.vendor, 'postgresql',
            'fulfilment concurrency must run on PostgreSQL, not SQLite.',
        )
        clear_tables()
        now = timezone.now()
        self.category = Category.objects.create(
            name='Fulfil Cat Race', is_active=True, sort_order=0
        )
        self.seller = make_user('09191000001', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Fulfil Race Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09191000002', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Fulfil Race Store',
            description='',
            status='active',
        )
        self.product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Fulfil Race Product',
            description='',
            price=100000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )

    def make_order(self, *, status='ready_for_handover', sla_deadline_at=None,
                   auto_complete_at=None, with_reservation=False):
        token = uuid.uuid4().hex
        now = timezone.now()
        paid = status in ('awaiting_seller', 'accepted', 'ready_for_handover')
        settlement = 'held' if paid else 'not_applicable'
        order = Order.objects.create(
            order_number=f'FUL-RACE-{token}',
            buyer_id=self.buyer.id,
            store_id=self.store.id,
            seller_id=self.seller.id,
            order_status=status,
            payment_status='paid' if paid else 'none',
            settlement_status=settlement,
            subtotal_p=100000,
            buyer_fee_bps=0,
            buyer_fee_b=0,
            amount_a=100000,
            commission_bps=500,
            commission_c=5000,
            seller_net_s=95000,
            idempotency_key=f'ful-race-{token}',
            expires_at=now + timedelta(minutes=15),
            paid_at=now if paid else None,
            sla_deadline_at=(
                sla_deadline_at if sla_deadline_at is not None
                else (now + timedelta(hours=12) if status == 'awaiting_seller' else None)
            ),
            auto_complete_at=(
                auto_complete_at if auto_complete_at is not None
                else (now + timedelta(hours=48) if status == 'ready_for_handover' else None)
            ),
        )
        item = OrderItem.objects.create(
            order_id=order.id,
            product_id=self.product.id,
            product_name=self.product.name,
            unit_price=self.product.price,
            quantity=1,
            line_total=self.product.price,
        )
        if paid:
            payment = Payment.objects.create(
                order_id=order.id,
                provider='mock',
                authority=f'FUL-RACE-A-{token}',
                ref_id=f'FUL-RACE-R-{token}',
                amount=order.amount_a,
                gateway_fee=1000,
                status='paid',
                idempotency_key=f'ful-race-pay-{token}',
                paid_at=now,
            )
            post_payment_paid(payment=payment, order=order)
        if with_reservation:
            reservation = reserve_order_lines(
                [{'order_item_id': item.id, 'product_id': self.product.id, 'quantity': 1}],
            )[0]
            commit_reservation(reservation.id)
        return order

    def history(self, order_id):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT from_status, to_status, actor_type, reason '
                'FROM order_status_history WHERE order_id=%s ORDER BY id',
                [order_id],
            )
            return cur.fetchall()

    def completion_ledger_count(self, order_id):
        return LedgerTransaction.objects.filter(
            event_type='order_completed', ref_type='order', ref_id=order_id
        ).count()

    def test_two_received_clicks_complete_and_release_the_wallet_once(self):
        order = self.make_order()
        outcomes = run_together(
            lambda: transition_order(
                Order.objects.get(pk=order.pk), 'completed',
                actor_type='buyer', actor_user_id=self.buyer.id,
                reason='buyer_received',
            ),
            lambda: transition_order(
                Order.objects.get(pk=order.pk), 'completed',
                actor_type='buyer', actor_user_id=self.buyer.id,
                reason='buyer_received',
            ),
        )
        self.assertEqual(sorted(outcome[0] for outcome in outcomes), ['ok', 'rejected'])
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(order.settlement_status, 'credited')
        self.assertEqual(len(self.history(order.id)), 1)
        self.assertEqual(self.completion_ledger_count(order.id), 1)
        tx = LedgerTransaction.objects.get(
            event_type='order_completed', ref_id=order.id
        )
        entries = LedgerEntry.objects.filter(tx_id=tx.id)
        self.assertEqual(entries.count(), 4)
        self.assertEqual(sum(entries.values_list('amount', flat=True)), 0)

    def test_auto_complete_job_twice_at_once_completes_once(self):
        order = self.make_order(
            auto_complete_at=timezone.now() - timedelta(seconds=1)
        )
        outcomes = run_together(auto_complete_orders, auto_complete_orders)
        self.assertTrue(all(outcome[0] == 'ok' for outcome in outcomes))
        changed = [order_id for outcome in outcomes for order_id in outcome[1]]
        self.assertEqual(changed.count(order.id), 1)
        self.assertEqual(set(changed), {order.id})
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(len(self.history(order.id)), 1)
        self.assertEqual(self.completion_ledger_count(order.id), 1)

    def test_received_and_auto_complete_racing_complete_once(self):
        order = self.make_order(
            auto_complete_at=timezone.now() - timedelta(seconds=1)
        )
        outcomes = run_together(
            lambda: transition_order(
                Order.objects.get(pk=order.pk), 'completed',
                actor_type='buyer', actor_user_id=self.buyer.id,
                reason='buyer_received',
            ),
            auto_complete_orders,
        )
        self.assertEqual(
            [outcome for outcome in outcomes if outcome[0] == 'error'], []
        )
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(len(self.history(order.id)), 1)
        self.assertEqual(self.completion_ledger_count(order.id), 1)

    def test_seller_sla_job_twice_at_once_cancels_and_returns_stock_once(self):
        order = self.make_order(
            status='awaiting_seller',
            sla_deadline_at=timezone.now() - timedelta(seconds=1),
            with_reservation=True,
        )
        outcomes = run_together(enforce_seller_sla, enforce_seller_sla)
        self.assertTrue(all(outcome[0] == 'ok' for outcome in outcomes))
        changed = [order_id for outcome in outcomes for order_id in outcome[1]]
        self.assertEqual(changed.count(order.id), 1)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.payment_status, 'refund_pending')
        self.assertEqual(order.cancel_reason, 'sla_expired')
        self.assertEqual(len(self.history(order.id)), 1)
        self.assertEqual(
            StockMovement.objects.filter(movement_type='return').count(), 1
        )
        self.assertEqual(self.product.stock_on_hand, 5)
        reservation = StockReservation.objects.get(order_item_id=order.items.get().id)
        self.assertEqual(reservation.status, 'released')
        self.assertFalse(
            LedgerTransaction.objects.filter(
                event_type='refund_before_completion', ref_id=order.id
            ).exists()
        )
