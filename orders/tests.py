import uuid
from datetime import timedelta

from django.db import connection
from django.test import TestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile
from core.models import Product, Store, User
from orders.models import Order, OrderItem, Payment
from orders.services import OrderTransitionError, transition_order


def make_user(phone, roles=()):
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO app_user(phone,display_name,status,created_at) VALUES(%s,%s,'active',%s) RETURNING id",
            [phone, phone, now],
        )
        uid = cur.fetchone()[0]
        for role in roles:
            cur.execute(
                "INSERT INTO user_role(user_id,role,status,created_at) VALUES(%s,%s,'active',%s) ON CONFLICT DO NOTHING",
                [uid, role, now],
            )
    return User.objects.get(id=uid)


class OrderModelTests(TestCase):
    """Step 1: unmanaged models over the pre-created tables."""

    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(name='Orders Cat', is_active=True, sort_order=0)
        self.seller = make_user('09160000001', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Orders Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09160000002', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Orders Store',
            description='',
            status='active',
        )
        self.product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Order Item',
            description='',
            price=150000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )
        token = uuid.uuid4().hex
        self.order = Order.objects.create(
            order_number=f'TEST-{token}',
            buyer_id=self.buyer.id,
            store_id=self.store.id,
            seller_id=self.seller.id,
            subtotal_p=300000,
            buyer_fee_bps=0,
            buyer_fee_b=0,
            amount_a=300000,
            commission_bps=500,
            commission_c=15000,
            seller_net_s=285000,
            idempotency_key=f'idem-{token}',
            expires_at=timezone.now() + timedelta(minutes=15),
        )
        self.item = OrderItem.objects.create(
            order_id=self.order.id,
            product_id=self.product.id,
            product_name=self.product.name,
            unit_price=self.product.price,
            quantity=2,
            line_total=self.product.price * 2,
        )

    def test_models_write_to_the_existing_tables(self):
        with connection.cursor() as cur:
            cur.execute('SELECT order_number, order_status, amount_a FROM shop_order WHERE id=%s', [self.order.id])
            number, status, amount = cur.fetchone()
            cur.execute(
                'SELECT product_name, unit_price, line_total FROM order_item WHERE id=%s', [self.item.id]
            )
            name, unit_price, line_total = cur.fetchone()
        self.assertEqual(number, self.order.order_number)
        self.assertEqual(status, 'pending_payment')
        self.assertEqual(amount, 300000)
        self.assertEqual((name, unit_price, line_total), ('Order Item', 150000, 300000))
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 0)


class OrderTransitionTests(TestCase):
    """Only the two Phase 4 transitions exist; everything else is rejected."""

    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(name='Trans Cat', is_active=True, sort_order=0)
        self.seller = make_user('09160000011', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Trans Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09160000012', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Trans Store',
            description='',
            status='active',
        )

    def make_order(self, *, payment_status='none'):
        token = uuid.uuid4().hex
        return Order.objects.create(
            order_number=f'T-{token}',
            buyer_id=self.buyer.id,
            store_id=self.store.id,
            seller_id=self.seller.id,
            payment_status=payment_status,
            subtotal_p=100000,
            buyer_fee_bps=0,
            buyer_fee_b=0,
            amount_a=100000,
            commission_bps=500,
            commission_c=5000,
            seller_net_s=95000,
            idempotency_key=f't-{token}',
            expires_at=timezone.now() + timedelta(minutes=15),
        )

    def history_rows(self, order):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT from_status, to_status, actor_type, reason FROM order_status_history '
                'WHERE order_id=%s ORDER BY id',
                [order.id],
            )
            return cur.fetchall()

    def mark_payment_paid(self, order):
        """Simulate a verified payment row, which is what the real path saves."""
        token = uuid.uuid4().hex
        return Payment.objects.create(
            order_id=order.id,
            provider='mock',
            authority=f'AUTH-{token}',
            ref_id=f'REF-{token}',
            amount=order.amount_a,
            gateway_fee=1000,
            status='paid',
            idempotency_key=f'pay-{token}',
            paid_at=timezone.now(),
        )

    def test_pending_payment_to_awaiting_seller_is_allowed(self):
        order = self.make_order(payment_status='initiated')
        self.mark_payment_paid(order)
        moved = transition_order(order, 'awaiting_seller', actor_type='system')
        moved.refresh_from_db()
        self.assertEqual(moved.order_status, 'awaiting_seller')
        self.assertEqual(moved.payment_status, 'paid')
        self.assertEqual(moved.settlement_status, 'held')
        self.assertIsNotNone(moved.paid_at)
        self.assertIsNotNone(moved.sla_deadline_at)
        self.assertEqual(
            self.history_rows(order),
            [('pending_payment', 'awaiting_seller', 'system', None)],
        )

    def test_pending_payment_to_cancelled_is_allowed_with_a_reason(self):
        order = self.make_order()
        moved = transition_order(
            order, 'cancelled', actor_type='system', reason='gateway_unavailable'
        )
        moved.refresh_from_db()
        self.assertEqual(moved.order_status, 'cancelled')
        self.assertEqual(moved.cancel_reason, 'gateway_unavailable')
        self.assertEqual(moved.cancelled_by, 'system')
        self.assertIsNotNone(moved.cancelled_at)
        self.assertEqual(moved.payment_status, 'none')
        self.assertEqual(moved.settlement_status, 'not_applicable')
        self.assertEqual(
            self.history_rows(order),
            [('pending_payment', 'cancelled', 'system', 'gateway_unavailable')],
        )

    def test_cancel_without_a_reason_is_rejected(self):
        order = self.make_order()
        with self.assertRaises(OrderTransitionError):
            transition_order(order, 'cancelled', actor_type='system', reason='  ')
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(self.history_rows(order), [])

    def test_cancelling_an_order_with_payment_in_flight_is_rejected(self):
        order = self.make_order(payment_status='initiated')
        with self.assertRaises(OrderTransitionError):
            transition_order(order, 'cancelled', actor_type='buyer', reason='changed mind')
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'pending_payment')

    def test_paid_transition_requires_a_verified_payment_state(self):
        order = self.make_order(payment_status='initiated')
        # A merely initiated payment is not enough.
        with self.assertRaises(OrderTransitionError):
            transition_order(order, 'awaiting_seller', actor_type='system')
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'pending_payment')
        # A verified paid payment row is what the real path writes first.
        self.mark_payment_paid(order)
        moved = transition_order(order, 'awaiting_seller', actor_type='system')
        self.assertEqual(moved.order_status, 'awaiting_seller')

    def test_the_full_prd_chain_is_allowed_and_terminal_states_are_final(self):
        order = self.make_order(payment_status='initiated')
        self.mark_payment_paid(order)
        moved = transition_order(order, 'awaiting_seller', actor_type='system')
        self.assertEqual(moved.order_status, 'awaiting_seller')

        accepted = transition_order(
            moved, 'accepted', actor_type='seller', actor_user_id=self.seller.id
        )
        self.assertEqual(accepted.order_status, 'accepted')
        self.assertIsNotNone(accepted.accepted_at)

        ready = transition_order(
            accepted, 'ready_for_handover',
            actor_type='seller', actor_user_id=self.seller.id,
        )
        self.assertEqual(ready.order_status, 'ready_for_handover')
        self.assertIsNotNone(ready.auto_complete_at)

        completed = transition_order(
            ready, 'completed', actor_type='buyer', actor_user_id=self.buyer.id,
        )
        self.assertEqual(completed.order_status, 'completed')
        self.assertEqual(completed.settlement_status, 'credited')
        self.assertIsNotNone(completed.completed_at)

        # Terminal: nothing may leave completed.
        for to_status in ('cancelled', 'rejected', 'accepted'):
            with (
                self.subTest(transition=f'completed->{to_status}'),
                self.assertRaises(OrderTransitionError),
            ):
                transition_order(
                    completed, to_status, actor_type='admin', reason='x'
                )
        completed.refresh_from_db()
        self.assertEqual(completed.order_status, 'completed')
        self.assertEqual(len(self.history_rows(order)), 4)

    def test_illegal_transitions_change_nothing_and_are_logged(self):
        illegal = [
            ('pending_payment', 'accepted'),
            ('pending_payment', 'ready_for_handover'),
            ('pending_payment', 'completed'),
            ('pending_payment', 'rejected'),
            ('pending_payment', 'disputed'),
        ]
        for from_status, to_status in illegal:
            with self.subTest(transition=f'{from_status}->{to_status}'):
                order = self.make_order()
                with self.assertRaises(OrderTransitionError):
                    transition_order(order, to_status, actor_type='admin', reason='x')
                order.refresh_from_db()
                self.assertEqual(order.order_status, from_status)
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM audit_log WHERE action = 'order.transition_rejected'"
            )
            self.assertEqual(cur.fetchone()[0], len(illegal))
