import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile, StockMovement
from core.models import Product, Store, User
from inventory.models import StockReservation
from inventory.services import ReservationError, reserve_order_lines

# The project uses unmanaged models over pre-created tables, so Django's
# TransactionTestCase flush ignores them. These tests are the only ones that
# commit real rows, so they must clear the domain tables themselves; otherwise
# test_ac03 leaves a Category behind and test_t02 collides with it.
#
# Delete in foreign-key dependency order. TRUNCATE ... CASCADE cannot be used
# because audit_log and the ledger tables are append-only and reject truncation
# even when they are empty.
CLEANUP_TABLES = (
    'cart_item',
    'cart',
    'stock_reservation',
    'stock_movement',
    'order_status_history',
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


def clear_project_tables():
    """Delete committed rows from the unmanaged domain tables we create."""
    with connection.cursor() as cur:
        for table in CLEANUP_TABLES:
            cur.execute(f'DELETE FROM "{table}"')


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


def make_order(buyer_id, store_id, seller_id):
    token = uuid.uuid4().hex
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO shop_order(order_number,buyer_id,store_id,seller_id,order_status,payment_status,"
            "settlement_status,subtotal_p,buyer_fee_bps,buyer_fee_b,amount_a,commission_bps,commission_c,"
            "seller_net_s,idempotency_key,expires_at,created_at) "
            "VALUES(%s,%s,%s,%s,'pending_payment','none','not_applicable',1000,0,0,1000,0,0,1000,%s,%s,now()) "
            "RETURNING id",
            [f'RACE-{token}', buyer_id, store_id, seller_id, f'race-{token}', now],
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


class T02ConcurrentLastUnitTests(TransactionTestCase):
    """T-02: 100 scripted races for the last unit of 'Last Item Demo'.

    The project database is PostgreSQL, and this test fails if it is ever run on
    SQLite: SQLite cannot provide the row locking this test is meant to prove.
    """

    def setUp(self):
        self.assertEqual(connection.vendor, 'postgresql', 'T-02 must run on PostgreSQL, not SQLite.')
        clear_project_tables()
        now = timezone.now()
        self.category = Category.objects.create(name='Race Cat', is_active=True, sort_order=0)
        self.seller = make_user('09140000001', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Race Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer_a = make_user('09140000002', roles=('buyer',))
        self.buyer_b = make_user('09140000003', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Race Store',
            description='',
            status='active',
        )

    def tearDown(self):
        clear_project_tables()

    def _attempt(self, barrier, order_item_id, product_id, quantity=1):
        connections.close_all()
        try:
            barrier.wait(timeout=10)
            reserve_order_lines([
                {'order_item_id': order_item_id, 'product_id': product_id, 'quantity': quantity},
            ])
            return 'reserved'
        except ReservationError:
            return 'sold_out'
        finally:
            connections.close_all()

    def test_ac03_two_buyers_each_want_two_of_three_units(self):
        """AC-03: on_hand=3, two buyers each check out 2 => exactly one wins."""
        runs = 20
        one_winner = 0
        for run in range(1, runs + 1):
            product = Product.objects.create(
                store_id=self.store.id,
                category_id=self.category.id,
                name='Three Units Demo',
                description=f'ac03 run {run}',
                price=1000,
                stock_on_hand=3,
                stock_reserved=0,
                is_active=True,
            )
            order_a = make_order(self.buyer_a.id, self.store.id, self.seller.id)
            order_b = make_order(self.buyer_b.id, self.store.id, self.seller.id)
            item_a = make_order_item(order_a, product, quantity=2)
            item_b = make_order_item(order_b, product, quantity=2)

            barrier = Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(self._attempt, barrier, item_a, product.id, 2),
                    pool.submit(self._attempt, barrier, item_b, product.id, 2),
                ]
                results = sorted(f.result() for f in futures)

            self.assertEqual(results, ['reserved', 'sold_out'], msg=f'run {run}: got {results}')
            product.refresh_from_db()
            self.assertEqual(product.stock_on_hand, 3)
            self.assertEqual(product.stock_reserved, 2)
            self.assertLessEqual(product.stock_reserved, product.stock_on_hand)
            reservation = StockReservation.objects.get(product_id=product.id, status='active')
            self.assertEqual(reservation.quantity, 2)
            one_winner += 1

        print(f'AC-03 result: {one_winner}/{runs} runs had exactly one order for 2 of 3 units.')
        self.assertEqual(one_winner, runs)

    def test_t02_100_runs_exactly_one_buyer_wins_the_last_item(self):
        runs = 100
        one_winner = 0
        for run in range(1, runs + 1):
            product = Product.objects.create(
                store_id=self.store.id,
                category_id=self.category.id,
                name='Last Item Demo',
                description=f'race run {run}',
                price=1000,
                stock_on_hand=1,
                stock_reserved=0,
                is_active=True,
            )
            order_a = make_order(self.buyer_a.id, self.store.id, self.seller.id)
            order_b = make_order(self.buyer_b.id, self.store.id, self.seller.id)
            item_a = make_order_item(order_a, product)
            item_b = make_order_item(order_b, product)

            barrier = Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(self._attempt, barrier, item_a, product.id),
                    pool.submit(self._attempt, barrier, item_b, product.id),
                ]
                results = sorted(f.result() for f in futures)

            self.assertEqual(
                results,
                ['reserved', 'sold_out'],
                msg=f'run {run}: expected one winner and one loser, got {results}',
            )
            product.refresh_from_db()
            self.assertEqual(product.stock_on_hand, 1, msg=f'run {run}: on_hand changed')
            self.assertEqual(product.stock_reserved, 1, msg=f'run {run}: expected exactly one reservation')
            self.assertLessEqual(product.stock_reserved, product.stock_on_hand, msg=f'run {run}: oversold')
            self.assertEqual(
                StockReservation.objects.filter(product_id=product.id, status='active').count(),
                1,
                msg=f'run {run}: active reservation count is not one',
            )
            self.assertEqual(
                StockMovement.objects.filter(product_id=product.id, movement_type='reserve').count(),
                1,
                msg=f'run {run}: reserve movement count is not one',
            )
            one_winner += 1

        print(f'T-02 result: {one_winner}/{runs} runs had exactly one winner (PostgreSQL).')
        self.assertEqual(one_winner, runs, msg=f'T-02 winners: {one_winner}/{runs}')
