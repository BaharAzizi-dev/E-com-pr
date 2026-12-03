from django.db import connection
from django.test import Client, TestCase
from django.utils import timezone

from cart.models import Cart, CartItem
from cart.services import (
    CartError,
    StoreConflict,
    add_to_cart,
    cart_summary,
    remove_from_cart,
)
from catalog.models import Category, SellerProfile
from core.models import Product, Store, User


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


def login_client(user):
    client = Client()
    client.force_login(user)
    return client


class CartTestBase(TestCase):
    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(name='Cart Cat', is_active=True, sort_order=0)
        self.seller_a = make_user('09150000001', roles=('buyer', 'seller'))
        self.seller_b = make_user('09150000002', roles=('buyer', 'seller'))
        for seller, name in ((self.seller_a, 'Store A'), (self.seller_b, 'Store B')):
            SellerProfile.objects.create(
                user_id=seller.id,
                store_name=name,
                description='',
                activity_category=self.category.name,
                dorm_building='D1',
                review_status='approved',
                terms_accepted_at=now,
            )
        self.store_a = Store.objects.create(
            seller_id=self.seller_a.id, category_id=self.category.id,
            name='Store A', description='', status='active',
        )
        self.store_b = Store.objects.create(
            seller_id=self.seller_b.id, category_id=self.category.id,
            name='Store B', description='', status='active',
        )
        self.buyer = make_user('09150000003', roles=('buyer',))
        self.admin = make_user('09150000004', roles=('admin',))
        self.product_a = self.make_product(self.store_a, 'A item', price=1200000, on_hand=10)
        self.product_b = self.make_product(self.store_b, 'B item', price=500000, on_hand=10)

    def make_product(self, store, name, *, price=100000, on_hand=10, active=True):
        return Product.objects.create(
            store_id=store.id, category_id=self.category.id, name=name,
            description='', price=price, stock_on_hand=on_hand,
            stock_reserved=0, is_active=active,
        )


class CartServiceTests(CartTestBase):
    def test_add_creates_server_side_cart_and_item(self):
        add_to_cart(self.buyer.id, self.product_a.id, quantity=2)
        cart = Cart.objects.get(user_id=self.buyer.id)
        self.assertEqual(cart.store_id, self.store_a.id)
        self.assertEqual(CartItem.objects.get(cart_id=cart.id, product_id=self.product_a.id).quantity, 2)
        self.product_a.refresh_from_db()
        self.assertEqual(self.product_a.stock_reserved, 0, 'Cart must hold no stock (BR-02).')

    def test_second_store_requires_confirmation_then_replaces(self):
        add_to_cart(self.buyer.id, self.product_a.id, quantity=1)
        with self.assertRaises(StoreConflict):
            add_to_cart(self.buyer.id, self.product_b.id, quantity=2)

        cart = Cart.objects.get(user_id=self.buyer.id)
        self.assertEqual(cart.store_id, self.store_a.id)
        self.assertEqual(CartItem.objects.filter(cart_id=cart.id).count(), 1)
        self.assertFalse(CartItem.objects.filter(cart_id=cart.id, product_id=self.product_b.id).exists())

        add_to_cart(self.buyer.id, self.product_b.id, quantity=2, replace=True)
        cart.refresh_from_db()
        self.assertEqual(cart.store_id, self.store_b.id)
        self.assertEqual(list(CartItem.objects.filter(cart_id=cart.id).values_list('product_id', flat=True)), [self.product_b.id])
        self.assertEqual(CartItem.objects.get(cart_id=cart.id, product_id=self.product_b.id).quantity, 2)

    def test_out_of_stock_and_inactive_products_cannot_be_added(self):
        out = self.make_product(self.store_a, 'Out', on_hand=0)
        inactive = self.make_product(self.store_a, 'Inactive', on_hand=5, active=False)
        for product in (out, inactive):
            with self.assertRaises(CartError):
                add_to_cart(self.buyer.id, product.id)
        self.assertFalse(Cart.objects.filter(user_id=self.buyer.id).exists())

    def test_quantity_above_available_is_rejected(self):
        product = self.make_product(self.store_a, 'One left', on_hand=1)
        with self.assertRaises(CartError):
            add_to_cart(self.buyer.id, product.id, quantity=2)
        self.assertFalse(Cart.objects.filter(user_id=self.buyer.id).exists())

    def test_seller_cannot_buy_from_own_store(self):
        with self.assertRaises(CartError):
            add_to_cart(self.seller_a.id, self.product_a.id)
        self.assertFalse(Cart.objects.filter(user_id=self.seller_a.id).exists())

    def test_breakdown_uses_current_price_and_buyer_fee(self):
        add_to_cart(self.buyer.id, self.product_a.id, quantity=1)
        second = self.make_product(self.store_a, 'A second', price=300000, on_hand=10)
        add_to_cart(self.buyer.id, second.id, quantity=2)

        # Recheck on display: a later price change is reflected immediately in the cart.
        Product.objects.filter(id=self.product_a.id).update(price=1500000)
        with connection.cursor() as cur:
            cur.execute("UPDATE system_setting SET value_int=100 WHERE key='buyer_fee_bps'")

        summary = cart_summary(self.buyer.id)
        self.assertEqual(summary['subtotal_p'], 1500000 + 2 * 300000)
        self.assertEqual(summary['buyer_fee_bps'], 100)
        self.assertEqual(summary['buyer_fee_b'], (2100000 * 100 + 5000) // 10000)
        self.assertEqual(summary['amount_a'], 2100000 + summary['buyer_fee_b'])

    def test_display_flags_unavailable_items(self):
        add_to_cart(self.buyer.id, self.product_a.id, quantity=2)
        Product.objects.filter(id=self.product_a.id).update(is_active=False)
        summary = cart_summary(self.buyer.id)
        self.assertTrue(summary['has_unavailable'])
        self.assertFalse(summary['items'][0].is_available)

    def test_remove_item_and_empty_cart(self):
        add_to_cart(self.buyer.id, self.product_a.id)
        self.assertTrue(remove_from_cart(self.buyer.id, self.product_a.id))
        self.assertFalse(Cart.objects.filter(user_id=self.buyer.id).exists())


class CartViewTests(CartTestBase):
    def test_cart_page_requires_login_and_buyer_or_seller_role(self):
        self.assertEqual(Client().get('/cart/').status_code, 302)
        self.assertEqual(login_client(self.admin).get('/cart/').status_code, 404)

    def test_add_from_second_store_shows_warning_and_only_replaces_on_confirmation(self):
        client = login_client(self.buyer)
        response = client.post('/cart/items/add/', {'product_id': self.product_a.id, 'qty': 1})
        self.assertEqual(response.status_code, 302)

        response = client.post('/cart/items/add/', {'product_id': self.product_b.id, 'qty': 2})
        self.assertContains(response, 'جایگزین')
        self.assertContains(response, self.store_a.name)
        cart = Cart.objects.get(user_id=self.buyer.id)
        self.assertEqual(cart.store_id, self.store_a.id)
        self.assertFalse(CartItem.objects.filter(cart_id=cart.id, product_id=self.product_b.id).exists())

        response = client.post('/cart/replace/', {'product_id': self.product_b.id, 'qty': 2})
        self.assertEqual(response.status_code, 302)
        cart.refresh_from_db()
        self.assertEqual(cart.store_id, self.store_b.id)
        self.assertEqual(CartItem.objects.get(cart_id=cart.id, product_id=self.product_b.id).quantity, 2)

    def test_cart_page_shows_breakdown_and_service_fee_only_when_positive(self):
        client = login_client(self.buyer)
        client.post('/cart/items/add/', {'product_id': self.product_a.id, 'qty': 1})
        html = client.get('/cart/').content.decode()
        self.assertIn('جمع اقلام', html)
        self.assertIn('مبلغ قابل پرداخت', html)
        self.assertNotIn('کارمزد خدمات خریدار', html)

        with connection.cursor() as cur:
            cur.execute("UPDATE system_setting SET value_int=100 WHERE key='buyer_fee_bps'")
        html = client.get('/cart/').content.decode()
        self.assertIn('کارمزد خدمات خریدار', html)

    def test_product_detail_has_working_add_to_cart_form(self):
        response = Client().get(f'/products/{self.product_a.id}/')
        self.assertContains(response, 'action="/cart/items/add/"')
        self.assertContains(response, 'name="product_id"')
        self.assertNotContains(response, 'سبد خرید در بخش بعدی')
