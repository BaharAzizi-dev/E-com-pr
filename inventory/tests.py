import uuid

from django.db import connection
from django.test import TestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile, StockMovement
from core.models import Product, Store, User
from inventory.models import StockReservation
from inventory.services import (
    ReservationError,
    commit_reservation,
    release_reservation,
    reserve_order_lines,
)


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


def make_order(buyer, store, seller, *, status='pending_payment', payment_status='none'):
    now = timezone.now()
    token = uuid.uuid4().hex
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO shop_order(order_number,buyer_id,store_id,seller_id,order_status,payment_status,"
            "settlement_status,subtotal_p,buyer_fee_bps,buyer_fee_b,amount_a,commission_bps,commission_c,"
            "seller_net_s,idempotency_key,expires_at,created_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,'not_applicable',1000,0,0,1000,0,0,1000,%s,%s,now()) RETURNING id",
            [
                f'TEST-{token}',
                buyer.id,
                store.id,
                seller.id,
                status,
                payment_status,
                f'idem-{token}',
                now,
            ],
        )
        return cur.fetchone()[0]


def make_order_item(order_id, product, quantity=1):
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO order_item(order_id,product_id,product_name,unit_price,quantity,line_total) "
            "VALUES(%s,%s,%s,%s,%s,%s) RETURNING id",
            [order_id, product.id, product.name, product.price, quantity, product.price * quantity],
        )
        return cur.fetchone()[0]


class InventoryTestBase(TestCase):
    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(name='Inventory Cat', is_active=True, sort_order=0)
        self.seller = make_user('09130000001', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Inventory Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09130000002', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Inventory Store',
            description='',
            status='active',
        )
        self.product = self.make_product('Last Item Demo', on_hand=1)
        self.order = make_order(self.buyer, self.store, self.seller)
        self.order_item = make_order_item(self.order, self.product)
        self.other_order = make_order(self.buyer, self.store, self.seller)
        self.other_item = make_order_item(self.other_order, self.product)

    def make_product(self, name, *, on_hand=10, price=1000, active=True):
        return Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name=name,
            description='',
            price=price,
            stock_on_hand=on_hand,
            stock_reserved=0,
            is_active=active,
        )


class ReservationServiceTests(InventoryTestBase):
    def test_reserve_lines_uses_condition_and_writes_movement(self):
        reservations = reserve_order_lines([
            {'order_item_id': self.order_item, 'product_id': self.product.id, 'quantity': 1},
        ])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 1)
        self.assertEqual(self.product.stock_on_hand, 1)
        self.assertEqual(len(reservations), 1)
        self.assertEqual(reservations[0].status, 'active')
        movement = StockMovement.objects.get(movement_type='reserve')
        self.assertEqual(movement.delta_reserved, 1)
        self.assertEqual(movement.delta_on_hand, 0)
        self.assertEqual(movement.ref_id, self.order_item)

    def test_reserve_more_than_available_fails_and_changes_nothing(self):
        with self.assertRaises(ReservationError):
            reserve_order_lines([
                {'order_item_id': self.order_item, 'product_id': self.product.id, 'quantity': 2},
            ])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertFalse(StockReservation.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_reserve_all_lines_is_all_or_nothing(self):
        other = self.make_product('Plenty', on_hand=10)
        other_order = make_order(self.buyer, self.store, self.seller)
        other_item = make_order_item(other_order, other)
        with self.assertRaises(ReservationError):
            reserve_order_lines([
                {'order_item_id': other_item, 'product_id': other.id, 'quantity': 1},
                {'order_item_id': self.order_item, 'product_id': self.product.id, 'quantity': 2},
            ])
        self.product.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertEqual(other.stock_reserved, 0)
        self.assertFalse(StockReservation.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_lines_are_processed_in_fixed_product_id_order(self):
        low = self.make_product('Low id', on_hand=10)
        high = self.make_product('High id', on_hand=10)
        low_order = make_order(self.buyer, self.store, self.seller)
        high_order = make_order(self.buyer, self.store, self.seller)
        low_item = make_order_item(low_order, low)
        high_item = make_order_item(high_order, high)

        # Deliberately pass the higher product id first.
        reserve_order_lines([
            {'order_item_id': high_item, 'product_id': high.id, 'quantity': 1},
            {'order_item_id': low_item, 'product_id': low.id, 'quantity': 1},
        ])
        movement_product_ids = list(
            StockMovement.objects.filter(movement_type='reserve').order_by('id').values_list('product_id', flat=True)
        )
        self.assertEqual(movement_product_ids, sorted([low.id, high.id]))

    def test_duplicate_order_item_is_rejected(self):
        with self.assertRaises(ReservationError):
            reserve_order_lines([
                {'order_item_id': self.order_item, 'product_id': self.product.id, 'quantity': 1},
                {'order_item_id': self.order_item, 'product_id': self.product.id, 'quantity': 1},
            ])

    def test_release_is_idempotent_and_happens_once(self):
        reservation = reserve_order_lines([
            {'order_item_id': self.order_item, 'product_id': self.product.id, 'quantity': 1},
        ])[0]
        self.assertTrue(release_reservation(reservation.id, reason='test_release'))
        self.assertFalse(release_reservation(reservation.id, reason='test_release'))

        self.product.refresh_from_db()
        reservation.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertEqual(reservation.status, 'released')
        self.assertIsNotNone(reservation.resolved_at)
        releases = StockMovement.objects.filter(movement_type='release')
        self.assertEqual(releases.count(), 1)
        self.assertEqual(releases[0].delta_reserved, -1)

    def test_commit_decreases_on_hand_and_reserved_once(self):
        reservation = reserve_order_lines([
            {'order_item_id': self.order_item, 'product_id': self.product.id, 'quantity': 1},
        ])[0]
        self.assertTrue(commit_reservation(reservation.id))
        self.assertFalse(commit_reservation(reservation.id))

        self.product.refresh_from_db()
        reservation.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 0)
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertEqual(reservation.status, 'committed')
        commits = StockMovement.objects.filter(movement_type='commit')
        self.assertEqual(commits.count(), 1)
        self.assertEqual(commits[0].delta_on_hand, -1)
        self.assertEqual(commits[0].delta_reserved, -1)

