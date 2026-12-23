"""Step 5 tests: checkout page + service (F-08, PRD 5.3.1/5.3.3/5.7, AC-04,
BR-07/10/11/17/26/41).

The AC-04 chain is tested end to end: what the page displayed, what the order
stores, and what the adapter receives must be the same number. The gateway is
replaced by duck-typed fakes through ``orders.checkout.get_gateway`` — the
app's only gateway entry point — so no test ever talks to a concrete adapter.
"""
import re
import uuid
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from cart.models import Cart, CartItem
from cart.services import StoreConflict, add_to_cart, cart_summary
from catalog.models import Category, SellerProfile
from core.models import Product, Store
from core.money import breakdown, invariant_holds
from core.persian import format_toman
from core.settings_reader import get_system_setting
from inventory.models import StockReservation
from inventory.services import ReservationError
from orders.checkout import (
    CALLBACK_PATH,
    GATEWAY_UNAVAILABLE_MESSAGE,
    CheckoutError,
    checkout,
)
from orders.models import Order, Payment
from orders.tests import make_user
from payments.gateway import CreatePaymentResult, GatewayUnavailable

CALLBACK_URL = 'http://testserver' + CALLBACK_PATH


class RecordingGateway:
    """Duck-typed adapter that records what checkout sent and what the app
    had stored at call time, then succeeds."""

    def __init__(self):
        self.calls = []

    def create_payment(self, *, amount, callback_url, order_id, description):
        payment = Payment.objects.get(order_id=order_id)
        self.calls.append({
            'amount': amount,
            'callback_url': callback_url,
            'order_id': order_id,
            'stored_status': payment.status,
            'stored_authority': payment.authority,
            'stored_amount': payment.amount,
        })
        return CreatePaymentResult(
            authority='REC-AUTHORITY', pay_url='/pay/REC-AUTHORITY'
        )

    def verify(self, **kwargs):
        raise AssertionError('checkout must never verify')

    def inquire(self, **kwargs):
        raise AssertionError('checkout must never inquire')

    def refund(self, **kwargs):
        raise AssertionError('checkout must never refund')


class RefusingGateway:
    """Adapter whose every call fails, like a provider that is down."""

    def create_payment(self, **kwargs):
        raise GatewayUnavailable('gateway down')

    def verify(self, **kwargs):
        raise GatewayUnavailable('gateway down')

    def inquire(self, **kwargs):
        raise GatewayUnavailable('gateway down')

    def refund(self, **kwargs):
        raise GatewayUnavailable('gateway down')


class CheckoutTestBase(TestCase):
    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(
            name='Checkout Cat', is_active=True, sort_order=0
        )
        self.seller = make_user('09160000021', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Checkout Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09160000022', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Checkout Store',
            description='',
            status='active',
        )
        self.product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Checkout Product',
            description='',
            price=150_000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )
        add_to_cart(self.buyer.id, self.product.id, quantity=1)

    def buyer_client(self):
        client = Client()
        client.force_login(self.buyer)
        return client

    def displayed(self, user_id=None):
        """The P and A the checkout page would display right now."""
        summary = cart_summary(user_id if user_id is not None else self.buyer.id)
        return summary['subtotal_p'], summary['amount_a']

    def do_checkout(self, user_id=None, **kwargs):
        buyer_id = user_id if user_id is not None else self.buyer.id
        subtotal, amount = self.displayed(buyer_id)
        params = {
            'idempotency_key': uuid.uuid4().hex,
            'callback_url': CALLBACK_URL,
            'displayed_subtotal': subtotal,
            'displayed_amount': amount,
            'delivery_note': '',
        }
        params.update(kwargs)
        return checkout(buyer_id, **params)

    @staticmethod
    def hidden_fields(html):
        """(idempotency key, displayed subtotal, displayed amount) of a page."""
        key = re.search(r'name="idempotency_key" value="([^"]+)"', html)
        subtotal = re.search(r'name="displayed_subtotal" value="(\d+)"', html)
        amount = re.search(r'name="displayed_amount" value="(\d+)"', html)
        return key.group(1), int(subtotal.group(1)), int(amount.group(1))

    @staticmethod
    def replace_cart_with(product, *, user_id, quantity=1):
        CheckoutTestBase.clear_cart(user_id)
        add_to_cart(user_id, product.id, quantity=quantity)

    @staticmethod
    def clear_cart(user_id):
        cart = Cart.objects.filter(user_id=user_id).first()
        if cart is not None:
            CartItem.objects.filter(cart_id=cart.id).delete()
            cart.delete()


class CheckoutPageTests(CheckoutTestBase):
    """PRD 618: breakdown, rules summary, delivery note, locked pay button."""

    def test_page_shows_breakdown_rules_note_and_locked_pay_button(self):
        subtotal, amount = self.displayed()
        response = self.buyer_client().get('/checkout/')
        self.assertEqual(response.status_code, 200)
        # price breakdown: raw rials in the hidden fields, toman in the text
        self.assertContains(
            response, f'name="displayed_subtotal" value="{subtotal}"'
        )
        self.assertContains(response, f'name="displayed_amount" value="{amount}"')
        self.assertContains(response, format_toman(amount))
        # BR-41: rules summary plus the link to the full rules page
        self.assertContains(response, 'خلاصه قوانین')
        self.assertContains(response, reverse('rules'))
        # delivery note field and the pay button that locks after the click
        self.assertContains(response, 'name="delivery_note"')
        self.assertContains(response, "getElementById('pay-btn').disabled = true")
        # the form posts to the start route
        self.assertContains(response, reverse('checkout_start'))

    def test_page_carries_a_fresh_idempotency_key(self):
        client = self.buyer_client()
        first = self.hidden_fields(client.get('/checkout/').content.decode())[0]
        second = self.hidden_fields(client.get('/checkout/').content.decode())[0]
        self.assertTrue(first)
        self.assertNotEqual(first, second)

    def test_page_has_no_card_fields(self):
        html = self.buyer_client().get('/checkout/').content.decode()
        # The redesigned site header carries the visible site-wide search box
        # (id="home-search"); every other input on checkout must stay hidden.
        inputs = [
            tag for tag in re.findall(r'<input[^>]*>', html)
            if 'id="home-search"' not in tag
        ]
        self.assertTrue(inputs)
        for tag in inputs:
            self.assertIn('type="hidden"', tag)
        for needle in ('cvv', 'card_number', 'type="password"', 'type="tel"'):
            self.assertNotIn(
                needle,
                re.sub(r'<input[^>]*name="csrfmiddlewaretoken"[^>]*>', '', html),
            )

    def test_empty_cart_page_says_so(self):
        self.clear_cart(self.buyer.id)
        response = self.buyer_client().get('/checkout/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'سبد خرید شما خالی است')
        self.assertNotContains(response, 'id="pay-btn"')

    def test_cart_links_to_the_checkout_page(self):
        response = self.buyer_client().get('/cart/')
        self.assertContains(response, reverse('checkout'))

    def test_wrong_http_methods_get_405(self):
        client = self.buyer_client()
        self.assertEqual(client.post('/checkout/').status_code, 405)
        self.assertEqual(client.get('/checkout/start/').status_code, 405)

    def test_anonymous_visitor_is_redirected_to_login(self):
        response = Client().get('/checkout/')
        self.assertEqual(response.status_code, 302)

    def test_user_without_buyer_or_seller_role_gets_404(self):
        admin = make_user('09160000023', roles=('admin',))
        client = Client()
        client.force_login(admin)
        self.assertEqual(client.get('/checkout/').status_code, 404)
        self.assertEqual(client.post('/checkout/start/').status_code, 404)


class CheckoutServiceTests(CheckoutTestBase):
    """PRD 5.3.1: validate, snapshot, reserve, create the attempt, gateway."""

    def test_successful_checkout_creates_order_items_payment_and_reservation(self):
        result = self.do_checkout(delivery_note='اتاق ۱۲، ساعت ۱۸')
        order = result.order
        self.assertFalse(result.replayed)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'initiated')
        self.assertEqual(order.settlement_status, 'not_applicable')
        self.assertRegex(order.order_number, r'^D-\d+$')
        self.assertEqual(order.buyer_note, 'اتاق ۱۲، ساعت ۱۸')

        payment = result.payment
        self.assertEqual(payment.status, 'initiated')
        self.assertEqual(payment.provider, 'mock')
        self.assertTrue(payment.authority)
        self.assertEqual(payment.amount, order.amount_a)
        self.assertEqual(payment.raw_response, {'pay_url': result.pay_url})

        item = order.items.get()
        self.assertEqual(item.product_name, 'Checkout Product')
        self.assertEqual(item.unit_price, 150_000)
        self.assertEqual(item.line_total, 150_000)
        reservation = StockReservation.objects.get(order_item_id=item.id)
        self.assertEqual(reservation.status, 'active')
        self.assertEqual(reservation.expires_at, order.expires_at)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 1)
        # the cart is consumed together with the started payment session
        self.assertFalse(Cart.objects.filter(user_id=self.buyer.id).exists())

    def test_adapter_gets_the_stored_amount_and_the_attempt_precedes_the_call(self):
        subtotal, amount = self.displayed()
        gateway = RecordingGateway()
        with mock.patch('orders.checkout.get_gateway', return_value=gateway):
            result = self.do_checkout()
        call = gateway.calls[0]
        # PRD 5.3.1 step 2 before step 3: the attempt exists, still 'created',
        # with no authority yet, and carries the server-computed amount.
        self.assertEqual(call['stored_status'], 'created')
        self.assertIsNone(call['stored_authority'])
        self.assertEqual(call['stored_amount'], amount)
        # AC-04: displayed == stored == adapter amount
        self.assertEqual(result.order.subtotal_p, subtotal)
        self.assertEqual(result.order.amount_a, amount)
        self.assertEqual(result.payment.amount, amount)
        self.assertEqual(call['amount'], amount)
        self.assertEqual(call['callback_url'], CALLBACK_URL)
        self.assertEqual(call['order_id'], result.order.id)

    def test_page_displayed_amounts_equal_stored_and_adapter_amounts(self):
        client = self.buyer_client()
        html = client.get('/checkout/').content.decode()
        key, subtotal, amount = self.hidden_fields(html)
        gateway = RecordingGateway()
        with mock.patch('orders.checkout.get_gateway', return_value=gateway):
            response = client.post('/checkout/start/', {
                'idempotency_key': key,
                'displayed_subtotal': subtotal,
                'displayed_amount': amount,
                'delivery_note': '',
            })
        self.assertEqual(response.status_code, 302)
        order = Order.objects.get()
        payment = Payment.objects.get()
        self.assertEqual(order.subtotal_p, subtotal)
        self.assertEqual(order.amount_a, amount)
        self.assertEqual(order.buyer_fee_b, amount - subtotal)
        self.assertEqual(payment.amount, amount)
        self.assertEqual(gateway.calls[0]['amount'], amount)

    def test_same_key_twice_creates_one_order_and_one_reservation(self):
        key = uuid.uuid4().hex
        first = self.do_checkout(idempotency_key=key)
        second = self.do_checkout(idempotency_key=key)
        self.assertTrue(second.replayed)
        self.assertEqual(first.order.id, second.order.id)
        self.assertEqual(first.pay_url, second.pay_url)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(StockReservation.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 1)

    def test_ac04_cross_store_warning_same_key_and_amount_chain(self):
        """AC-04: cross-store replacement, one-order idempotency and the
        displayed == stored == adapter amount chain.

        The below-minimum and cart-price rules have their own tests
        (``test_below_minimum_order_is_rejected``,
        ``test_price_change_between_display_and_submit_warns_and_creates_nothing``).
        """
        now = timezone.now()
        other_seller = make_user('09160000023', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=other_seller.id,
            store_name='Other Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D2',
            review_status='approved',
            terms_accepted_at=now,
        )
        other_store = Store.objects.create(
            seller_id=other_seller.id,
            category_id=self.category.id,
            name='Other Store',
            description='',
            status='active',
        )
        other_product = Product.objects.create(
            store_id=other_store.id,
            category_id=self.category.id,
            name='Other Product',
            description='',
            price=200_000,
            stock_on_hand=3,
            stock_reserved=0,
            is_active=True,
        )

        # adding a second store's product warns and changes nothing
        with self.assertRaises(StoreConflict):
            add_to_cart(self.buyer.id, other_product.id, quantity=1)
        summary = cart_summary(self.buyer.id)
        self.assertEqual(summary['cart'].store_id, self.store.id)
        self.assertEqual([line.product_id for line in summary['items']],
                         [self.product.id])

        # only explicit confirmation replaces the cart
        add_to_cart(
            self.buyer.id, other_product.id, quantity=1, replace=True
        )
        summary = cart_summary(self.buyer.id)
        self.assertEqual(summary['cart'].store_id, other_store.id)
        self.assertEqual([line.product_id for line in summary['items']],
                         [other_product.id])

        # the displayed page, the stored order and the adapter all agree
        client = self.buyer_client()
        key, subtotal, amount = self.hidden_fields(
            client.get('/checkout/').content.decode()
        )
        gateway = RecordingGateway()
        with mock.patch('orders.checkout.get_gateway', return_value=gateway):
            first = client.post('/checkout/start/', {
                'idempotency_key': key,
                'displayed_subtotal': subtotal,
                'displayed_amount': amount,
                'delivery_note': '',
            })
            second = client.post('/checkout/start/', {
                'idempotency_key': key,
                'displayed_subtotal': subtotal,
                'displayed_amount': amount,
                'delivery_note': '',
            })
        self.assertEqual(first.status_code, 302)
        self.assertEqual(first['Location'], second['Location'])
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(StockReservation.objects.count(), 1)
        order = Order.objects.get()
        payment = Payment.objects.get()
        self.assertEqual(order.subtotal_p, subtotal)
        self.assertEqual(order.amount_a, amount)
        self.assertEqual(payment.amount, amount)
        self.assertEqual(gateway.calls[0]['amount'], amount)
        self.assertEqual(gateway.calls[0]['stored_amount'], amount)

    def test_double_post_of_the_same_form_creates_one_order(self):
        client = self.buyer_client()
        html = client.get('/checkout/').content.decode()
        key, subtotal, amount = self.hidden_fields(html)
        payload = {
            'idempotency_key': key,
            'displayed_subtotal': subtotal,
            'displayed_amount': amount,
            'delivery_note': '',
        }
        first = client.post('/checkout/start/', payload)
        second = client.post('/checkout/start/', payload)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(first['Location'], second['Location'])
        self.assertTrue(first['Location'].startswith('/mock-gateway/pay/'))
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(StockReservation.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 1)

    def test_below_minimum_order_is_rejected(self):
        cheap = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Cheap Thing',
            description='',
            price=40_000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )
        self.replace_cart_with(cheap, user_id=self.buyer.id)
        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout()
        self.assertEqual(ctx.exception.code, 'below_minimum')
        self.assertEqual(Order.objects.count(), 0)

        # BR-11: the minimum lives in system_setting, not in the code
        self.replace_cart_with(self.product, user_id=self.buyer.id)
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE system_setting SET value_int=200000 "
                "WHERE key='min_order_amount'"
            )
        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout()
        self.assertEqual(ctx.exception.code, 'below_minimum')
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(StockReservation.objects.count(), 0)

    def test_client_sent_amounts_never_compute_money(self):
        subtotal, amount = self.displayed()
        response = self.buyer_client().post('/checkout/start/', {
            'idempotency_key': uuid.uuid4().hex,
            'displayed_subtotal': subtotal,
            'displayed_amount': amount,
            'delivery_note': '',
            # forged amounts — BR-17: the server ignores all of them
            'subtotal_p': '1',
            'amount_a': '1',
            'buyer_fee_b': '999999',
            'commission_c': '0',
            'seller_net_s': '1',
        })
        self.assertEqual(response.status_code, 302)
        order = Order.objects.get()
        self.assertEqual(order.subtotal_p, subtotal)
        self.assertEqual(order.amount_a, amount)
        self.assertEqual(order.buyer_fee_b, amount - subtotal)
        self.assertEqual(order.seller_net_s, order.subtotal_p - order.commission_c)
        self.assertEqual(Payment.objects.get().amount, amount)

    def test_price_change_between_display_and_submit_warns_and_creates_nothing(self):
        client = self.buyer_client()
        html = client.get('/checkout/').content.decode()
        key, subtotal, amount = self.hidden_fields(html)
        self.product.price = 180_000
        self.product.save(update_fields=['price'])

        response = client.post('/checkout/start/', {
            'idempotency_key': key,
            'displayed_subtotal': subtotal,
            'displayed_amount': amount,
            'delivery_note': '',
        })
        # PRD 5.7: the fresh breakdown appears with a warning, nothing created
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, 'قیمت اقلام از زمان نمایش صفحه تغییر کرده است'
        )
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(StockReservation.objects.count(), 0)
        self.assertEqual(self.product.stock_reserved, 0)

        # confirming the NEW numbers goes through
        key2, subtotal2, amount2 = self.hidden_fields(response.content.decode())
        self.assertEqual(subtotal2, 180_000)
        second = client.post('/checkout/start/', {
            'idempotency_key': key2,
            'displayed_subtotal': subtotal2,
            'displayed_amount': amount2,
            'delivery_note': '',
        })
        self.assertEqual(second.status_code, 302)
        self.assertEqual(Order.objects.get().subtotal_p, 180_000)

    def test_omitting_the_displayed_amounts_is_rejected(self):
        client = self.buyer_client()
        html = client.get('/checkout/').content.decode()
        key = self.hidden_fields(html)[0]
        response = client.post('/checkout/start/', {
            'idempotency_key': key,
            'delivery_note': '',
        }, follow=True)
        self.assertEqual(Order.objects.count(), 0)
        self.assertContains(
            response, 'قیمت‌های نمایش‌داده‌شده ارسال نشده‌اند'
        )

    def test_gateway_unavailable_releases_stock_and_cancels_the_order(self):
        patcher = mock.patch(
            'orders.checkout.get_gateway', return_value=RefusingGateway()
        )
        with patcher, self.assertRaises(CheckoutError) as ctx:
            self.do_checkout()
        self.assertEqual(ctx.exception.code, 'gateway_unavailable')
        self.assertEqual(str(ctx.exception), GATEWAY_UNAVAILABLE_MESSAGE)

        order = Order.objects.get()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.cancel_reason, 'gateway_unavailable')
        self.assertEqual(order.cancelled_by, 'system')
        self.assertEqual(order.payment_status, 'failed')
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'failed')
        self.assertEqual(payment.failure_reason, 'gateway_unavailable')
        self.assertIsNone(payment.authority)

        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.status, 'released')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertEqual(self.product.stock_on_hand, 5)

        # one status-history row documents the cancellation (BR-12)
        with connection.cursor() as cur:
            cur.execute(
                'SELECT from_status, to_status, actor_type, reason '
                'FROM order_status_history WHERE order_id=%s',
                [order.id],
            )
            rows = cur.fetchall()
        self.assertEqual(
            rows,
            [('pending_payment', 'cancelled', 'system', 'gateway_unavailable')],
        )
        # the buyer keeps the cart and can simply retry (PRD 5.3.3)
        cart = Cart.objects.get(user_id=self.buyer.id)
        self.assertEqual(CartItem.objects.filter(cart_id=cart.id).count(), 1)

    def test_gateway_unavailable_shows_a_clear_message(self):
        client = self.buyer_client()
        html = client.get('/checkout/').content.decode()
        key, subtotal, amount = self.hidden_fields(html)
        with mock.patch('orders.checkout.get_gateway', return_value=RefusingGateway()):
            response = client.post('/checkout/start/', {
                'idempotency_key': key,
                'displayed_subtotal': subtotal,
                'displayed_amount': amount,
                'delivery_note': '',
            })
        self.assertEqual(response.status_code, 302)
        page = client.get(response['Location'])
        self.assertContains(page, GATEWAY_UNAVAILABLE_MESSAGE)

    def test_order_from_the_buyers_own_store_is_rejected(self):
        now = timezone.now()
        other = make_user('09160000024', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=other.id,
            store_name='Own Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        own_store = Store.objects.create(
            seller_id=other.id,
            category_id=self.category.id,
            name='Own Store',
            description='',
            status='active',
        )
        own_product = Product.objects.create(
            store_id=own_store.id,
            category_id=self.category.id,
            name='Own Product',
            description='',
            price=150_000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )
        # reach the cart by a path other than add_to_cart, which also refuses
        cart = Cart.objects.create(user_id=other.id, store_id=own_store.id)
        CartItem.objects.create(
            cart_id=cart.id, product_id=own_product.id, quantity=1
        )
        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout(other.id)
        self.assertEqual(ctx.exception.code, 'own_store')
        self.assertEqual(Order.objects.count(), 0)

    def test_inactive_product_or_store_blocks_checkout(self):
        self.product.is_active = False
        self.product.save(update_fields=['is_active'])
        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout()
        self.assertEqual(ctx.exception.code, 'line_unavailable')

        self.product.is_active = True
        self.product.save(update_fields=['is_active'])
        self.store.status = 'inactive'
        self.store.save(update_fields=['status'])
        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout()
        self.assertEqual(ctx.exception.code, 'line_unavailable')
        self.assertEqual(Order.objects.count(), 0)

    def test_insufficient_stock_blocks_checkout(self):
        self.product.stock_on_hand = 0
        self.product.save(update_fields=['stock_on_hand'])
        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout()
        self.assertEqual(ctx.exception.code, 'insufficient_stock')
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(StockReservation.objects.count(), 0)

    def test_a_failed_reservation_rolls_the_whole_attempt_back(self):
        patcher = mock.patch(
            'orders.checkout.reserve_order_lines',
            side_effect=ReservationError('موجودی کافی نیست.'),
        )
        with patcher, self.assertRaises(CheckoutError) as ctx:
            self.do_checkout()
        self.assertEqual(ctx.exception.code, 'insufficient_stock')
        # the order creation was rolled back with the failed reservation
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(StockReservation.objects.count(), 0)
        self.assertEqual(Cart.objects.filter(user_id=self.buyer.id).count(), 1)

    def test_empty_cart_is_rejected(self):
        self.clear_cart(self.buyer.id)
        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout()
        self.assertEqual(ctx.exception.code, 'empty_cart')
        self.assertEqual(Order.objects.count(), 0)

    def test_snapshot_matches_shared_money_math_and_holds_the_invariant(self):
        result = self.do_checkout()
        order = result.order
        self.assertEqual(order.subtotal_p, 150_000)
        self.assertEqual(order.buyer_fee_bps, 0)
        self.assertEqual(order.buyer_fee_b, 0)
        self.assertEqual(order.commission_bps, 500)
        self.assertEqual(order.commission_c, 7_500)  # 5% of 150,000
        self.assertEqual(order.seller_net_s, 142_500)  # S = P - C
        self.assertEqual(order.amount_a, 150_000)  # A = P + B
        expected = breakdown(
            order.subtotal_p, order.buyer_fee_bps, order.commission_bps, c_min=0
        )
        for field in (
            'subtotal_p', 'buyer_fee_bps', 'buyer_fee_b', 'amount_a',
            'commission_bps', 'commission_c', 'seller_net_s',
        ):
            with self.subTest(field=field):
                self.assertEqual(getattr(order, field), expected[field])
        self.assertTrue(
            invariant_holds(
                order.amount_a, order.seller_net_s,
                order.commission_c, order.buyer_fee_b,
            )
        )
        # BR-07: the line snapshots name and unit price
        item = order.items.get()
        self.assertEqual(item.product_name, 'Checkout Product')
        self.assertEqual(item.unit_price, 150_000)

    def test_order_number_and_ttl_come_from_schema_and_settings(self):
        result = self.do_checkout()
        self.assertRegex(result.order.order_number, r'^D-\d+$')
        ttl_minutes = int(get_system_setting('reservation_ttl_min', 15))
        delta = result.order.expires_at - result.order.created_at
        self.assertLess(
            abs((delta - timedelta(minutes=ttl_minutes)).total_seconds()), 5
        )
        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.expires_at, result.order.expires_at)

    def test_delivery_note_is_stored_and_blanked_out(self):
        result = self.do_checkout(delivery_note='   ')
        self.assertIsNone(result.order.buyer_note)
        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout(delivery_note='x' * 2001)
        self.assertEqual(ctx.exception.code, 'note_too_long')
        self.assertEqual(Order.objects.count(), 1)

    def test_replaying_a_cancelled_checkout_is_rejected(self):
        key = uuid.uuid4().hex
        patcher = mock.patch(
            'orders.checkout.get_gateway', return_value=RefusingGateway()
        )
        with patcher, self.assertRaises(CheckoutError) as ctx:
            self.do_checkout(idempotency_key=key)
        self.assertEqual(ctx.exception.code, 'gateway_unavailable')

        with self.assertRaises(CheckoutError) as ctx:
            self.do_checkout(idempotency_key=key)
        self.assertEqual(ctx.exception.code, 'order_cancelled')
        self.assertEqual(Order.objects.count(), 1)
