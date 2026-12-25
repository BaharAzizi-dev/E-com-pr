"""Store settings, permanent soft delete, reserved-stock UX and whole-number rules.

Covers the 2026-12-25 seller-store work. Uses the real services, real DB
constraints and real HTTP views; only identities/IBANs are obviously fake.
"""
import json
import uuid

from django.core.cache import cache
from django.test import Client

from cart.services import CartError, add_to_cart, cart_summary
from catalog.discovery import best_sellers_this_week, live_orders_feed
from catalog.services import (
    ServiceError,
    create_product,
    create_store,
    delete_store,
    parse_stock_on_hand,
    set_store_status,
    store_delete_blockers,
    update_product,
    update_store,
    validate_price_rials,
)
from catalog.tests import make_approved_seller
from core.models import AuditLog, Product, Store
from inventory.models import StockReservation
from inventory.services import release_reservation
from orders.checkout import CALLBACK_PATH, CheckoutError, checkout
from orders.models import Order, OrderItem
from orders.services import transition_order
from refunds.models import Refund
from wallet.services import (
    get_wallet,
    mark_payout_paid,
    request_payout,
)
from wallet.support import (
    WalletTestCaseBase,
    approve_payout_details,
    complete_order,
    create_paid_order,
)


def _state(value):
    if isinstance(value, str):
        return json.loads(value)
    return value or {}


class StoreSettingsBase(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.seller_client = self.login(self.seller)
        self.other_client = self.login(self.other_seller)

    def store_payload(self, **overrides):
        data = {
            'action': 'update',
            'name': self.store.name,
            'description': 'توضیح فروشگاه',
            'category': str(self.category.id),
            'delivery_instructions': 'تحویل در لابی',
            'delivery_contact': '09120000000',
        }
        data.update(overrides)
        return data

    def deactivate(self, client=None):
        return (client or self.seller_client).post('/sell/store/', {
            'action': 'deactivate', 'confirm': '1',
        })

    def activate(self, client=None):
        return (client or self.seller_client).post('/sell/store/', {
            'action': 'activate', 'confirm': '1',
        })

    def start_unpaid_order(self):
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        summary = cart_summary(self.buyer.id)
        result = checkout(
            self.buyer.id,
            idempotency_key=f'store-test-{uuid.uuid4().hex}',
            callback_url=CALLBACK_PATH,
            displayed_subtotal=summary['subtotal_p'],
            displayed_amount=summary['amount_a'],
        )
        return result.order

    def add_paid_order(self):
        return create_paid_order(self.buyer, self.product)

    def fund_wallet_and_pay_out(self):
        order = self.add_paid_order()
        complete_order(order, seller_id=self.seller.id, buyer_id=self.buyer.id)
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        available = get_wallet(self.seller.id)['available']
        payout = request_payout(self.seller, amount=available)
        mark_payout_paid(self.admin, payout.id)
        return order


class StoreEditOwnershipTests(StoreSettingsBase):
    def test_owner_edit_saves_and_is_audited_before_after(self):
        r = self.seller_client.post('/sell/store/', self.store_payload(
            name='فروشگاه تازه',
            description='توضیح تازه',
            delivery_instructions='تحویل پشت ساختمان',
            delivery_contact='09121112233',
        ))
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertEqual(self.store.name, 'فروشگاه تازه')
        self.assertEqual(self.store.description, 'توضیح تازه')
        self.assertEqual(self.store.delivery_instructions, 'تحویل پشت ساختمان')
        self.assertEqual(self.store.delivery_contact, '09121112233')
        audit = AuditLog.objects.filter(
            action='store.updated', target_type='store', target_id=self.store.id
        ).latest('id')
        self.assertEqual(_state(audit.before_state)['name'], 'Seller A Store')
        self.assertEqual(_state(audit.after_state)['name'], 'فروشگاه تازه')
        self.assertEqual(
            _state(audit.after_state)['delivery_instructions'],
            'تحویل پشت ساختمان',
        )

    def test_another_seller_cannot_edit_status_or_delete_this_store(self):
        with self.assertRaises(ServiceError):
            update_store(
                self.other_seller, self.store, name='Hacked', description='',
                category_id=self.category.id, delivery_instructions='',
                delivery_contact='',
            )
        with self.assertRaises(ServiceError):
            set_store_status(self.other_seller, self.store, 'inactive', confirmed=True)
        with self.assertRaises(ServiceError):
            delete_store(
                self.other_seller, self.store, typed_name=self.store.name,
                confirmed=True,
            )
        # Posting the owner's URL as the other seller only touches their own store.
        self.other_client.post('/sell/store/', self.store_payload(name='فروشگاه دیگر'))
        self.store.refresh_from_db()
        self.other_store.refresh_from_db()
        self.assertEqual(self.store.name, 'Seller A Store')
        self.assertEqual(self.other_store.name, 'فروشگاه دیگر')
        self.assertEqual(self.store.status, 'active')

    def test_empty_and_invalid_names_are_rejected_and_unaudited(self):
        before_audits = AuditLog.objects.filter(action='store.updated').count()
        for bad in ('', '   ', 'x' * 201, 'bad\x01name'):
            r = self.seller_client.post('/sell/store/', self.store_payload(name=bad))
            self.assertEqual(r.status_code, 200, msg=repr(bad))
            self.store.refresh_from_db()
            self.assertEqual(self.store.name, 'Seller A Store')
            with self.assertRaises(ServiceError):
                update_store(
                    self.seller, self.store, name=bad, description='',
                    category_id=self.category.id, delivery_instructions='',
                    delivery_contact='',
                )
        self.assertEqual(
            AuditLog.objects.filter(action='store.updated').count(), before_audits
        )
        # No partial write and no edit audit when the name is blank.
        body = self.seller_client.post(
            '/sell/store/', self.store_payload(name=''), follow=True
        ).content.decode()
        self.assertIn('نام فروشگاه الزامی است.', body)


class StoreVisibilityTests(StoreSettingsBase):
    def test_inactive_store_hidden_everywhere_and_cannot_be_bought(self):
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        r = self.deactivate()
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertEqual(self.store.status, 'inactive')
        self.assertTrue(AuditLog.objects.filter(
            action='store.deactivated', target_type='store', target_id=self.store.id
        ).exists())

        product = self.product
        anon = Client()
        for url in (
            '/', '/?page=2', '/products/more/?page=1',
            f'/categories/{self.category.id}/',
            '/search/?q=Seller A Product',
            '/search/?q=Seller A Store',
        ):
            resp = anon.get(url)
            self.assertNotContains(resp, f'/products/{product.id}/', msg_prefix=url)
            if '/search/' not in url:
                self.assertNotContains(resp, 'Seller A Store', msg_prefix=url)
        self.assertEqual(anon.get(f'/products/{product.id}/').status_code, 404)

        with self.assertRaises(CartError):
            add_to_cart(self.buyer.id, product.id, quantity=1)
        summary = cart_summary(self.buyer.id)
        self.assertEqual(len(summary['items']), 1)
        self.assertFalse(summary['items'][0].is_available)
        self.assertTrue(summary['has_unavailable'])
        with self.assertRaises(CheckoutError) as ctx:
            checkout(
                self.buyer.id,
                idempotency_key=f'store-inactive-{uuid.uuid4().hex}',
                callback_url=CALLBACK_PATH,
                displayed_subtotal=summary['subtotal_p'],
                displayed_amount=summary['amount_a'],
            )
        self.assertEqual(ctx.exception.code, 'line_unavailable')
        self.assertFalse(Order.objects.filter(store_id=self.store.id).exists())

    def test_inactive_paid_order_still_shows_and_can_be_accepted_and_ready(self):
        self.store.delivery_instructions = 'تحویل در لابی'
        self.store.save(update_fields=['delivery_instructions'])
        order = self.add_paid_order()
        self.deactivate()
        page = self.seller_client.get('/sell/orders/')
        self.assertContains(page, order.order_number)
        accept = self.seller_client.post(f'/sell/orders/{order.id}/accept/')
        self.assertEqual(accept.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'accepted')
        ready = self.seller_client.post(f'/sell/orders/{order.id}/ready/')
        self.assertEqual(ready.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'ready_for_handover')
        # The buyer can still see the order and its delivery instructions.
        buyer_page = self.login(self.buyer).get(f'/orders/{order.id}/')
        self.assertContains(buyer_page, order.order_number)
        self.assertContains(buyer_page, 'تحویل در لابی')

    def test_reactivation_restores_visibility_and_audits(self):
        self.deactivate()
        r = self.activate()
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertEqual(self.store.status, 'active')
        self.assertTrue(AuditLog.objects.filter(
            action='store.activated', target_type='store', target_id=self.store.id
        ).exists())
        anon = Client()
        self.assertContains(anon.get('/'), 'Seller A Product')
        self.assertContains(
            anon.get('/search/?q=Seller A Product'), f'/products/{self.product.id}/'
        )
        self.assertEqual(anon.get(f'/products/{self.product.id}/').status_code, 200)
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        self.assertEqual(len(cart_summary(self.buyer.id)['items']), 1)

    def test_status_change_requires_confirmation_field(self):
        r = self.seller_client.post('/sell/store/', {'action': 'deactivate'})
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertEqual(self.store.status, 'active')
        self.assertFalse(AuditLog.objects.filter(action='store.deactivated').exists())
        with self.assertRaises(ServiceError):
            set_store_status(self.seller, self.store, 'inactive', confirmed=False)

    def test_best_sellers_and_live_feed_hide_inactive_store(self):
        order = self.add_paid_order()
        complete_order(order, seller_id=self.seller.id, buyer_id=self.buyer.id)
        cache.clear()
        self.assertTrue(best_sellers_this_week(limit=20))
        self.assertIn('Seller A Product', ''.join(
            row['product_name'] for row in live_orders_feed(limit=20)
        ))
        self.deactivate()
        cache.clear()
        self.assertNotIn(
            self.store.id, [row['store_id'] for row in best_sellers_this_week(limit=20)]
        )
        self.assertNotIn(
            'Seller A Product',
            ''.join(row['product_name'] for row in live_orders_feed(limit=20)),
        )
        home = Client().get('/').content.decode()
        self.assertNotIn('Seller A Store', home)
        self.assertNotIn('Seller A Product', home)


class StoreDeleteBlockerTests(StoreSettingsBase):
    def assert_delete_blocked(self, expected_text):
        blockers = store_delete_blockers(self.store)
        self.assertTrue(blockers, msg='expected at least one delete blocker')
        self.assertIn(expected_text, ' '.join(blockers))
        with self.assertRaises(ServiceError) as ctx:
            delete_store(
                self.seller, self.store, typed_name=self.store.name, confirmed=True
            )
        self.assertIn(expected_text, str(ctx.exception))
        r = self.seller_client.post('/sell/store/', {
            'action': 'delete', 'typed_name': self.store.name, 'confirm': '1',
        }, follow=True)
        self.assertContains(r, 'حذف فروشگاه ممکن نیست')
        self.store.refresh_from_db()
        self.assertEqual(self.store.status, 'active')
        self.assertIsNone(self.store.deleted_at)

    def test_delete_blocked_by_pending_payment_order_and_reserved_stock(self):
        order = self.start_unpaid_order()
        self.assertEqual(order.order_status, 'pending_payment')
        item = OrderItem.objects.get(order_id=order.id)
        self.assertTrue(StockReservation.objects.filter(
            order_item_id=item.id, status='active'
        ).exists())
        self.assert_delete_blocked('سفارش')

    def test_delete_blocked_by_paid_order_awaiting_seller(self):
        order = self.add_paid_order()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assert_delete_blocked('سفارش')

    def test_delete_blocked_by_pending_refund(self):
        order = self.add_paid_order()
        transition_order(
            order, 'rejected', actor_type='seller', actor_user_id=self.seller.id,
            reason='out_of_stock',
        )
        order.refresh_from_db()
        payment = order.payments.filter(status='paid').first()
        Refund.objects.create(
            order_id=order.id, payment_id=payment.id, amount=order.amount_a,
            status='pending', idempotency_key=f'order:{order.id}:full',
            reason='out_of_stock',
        )
        self.assert_delete_blocked('بازپرداخت')

    def test_delete_blocked_by_positive_wallet_balance(self):
        order = self.add_paid_order()
        complete_order(order, seller_id=self.seller.id, buyer_id=self.buyer.id)
        wallet = get_wallet(self.seller.id)
        self.assertGreater(wallet['available'], 0)
        self.assert_delete_blocked('کیف پول')

    def test_delete_blocked_by_open_payout_request(self):
        order = self.add_paid_order()
        complete_order(order, seller_id=self.seller.id, buyer_id=self.buyer.id)
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        available = get_wallet(self.seller.id)['available']
        request_payout(self.seller, amount=available)
        self.assert_delete_blocked('درخواست پرداخت')
        self.assert_delete_blocked('کیف پول')

    def test_delete_page_lists_blockers_and_hides_delete_form(self):
        self.add_paid_order()
        page = self.seller_client.get('/sell/store/')
        self.assertContains(page, 'تا این موارد حل نشوند')
        self.assertContains(page, 'سفارش در حال انجام داری')
        self.assertNotContains(page, 'id="delete-store-form"')


class StoreDeleteSuccessTests(StoreSettingsBase):
    def test_delete_requires_typed_exact_name_and_confirmation(self):
        for payload in (
            {'action': 'delete', 'typed_name': self.store.name},
            {'action': 'delete', 'typed_name': 'wrong name', 'confirm': '1'},
            {'action': 'delete', 'typed_name': '', 'confirm': '1'},
        ):
            r = self.seller_client.post('/sell/store/', payload)
            self.assertEqual(r.status_code, 302)
            self.store.refresh_from_db()
            self.assertEqual(self.store.status, 'active')
            self.assertIsNone(self.store.deleted_at)
        self.assertFalse(AuditLog.objects.filter(action='store.deleted').exists())
        with self.assertRaises(ServiceError):
            delete_store(
                self.seller, self.store, typed_name='wrong', confirmed=True
            )
        self.store.refresh_from_db()
        self.assertEqual(self.store.status, 'active')

    def test_permanent_delete_clears_visibility_and_keeps_history(self):
        order = self.fund_wallet_and_pay_out()
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        wallet = get_wallet(self.seller.id)
        self.assertEqual(
            (wallet['pending'], wallet['available'], wallet['payout_hold']),
            (0, 0, 0),
        )
        self.assertEqual(store_delete_blockers(self.store), [])
        product_id = self.product.id

        r = self.seller_client.post('/sell/store/', {
            'action': 'delete', 'typed_name': self.store.name, 'confirm': '1',
        })
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertEqual(self.store.status, 'deleted')
        self.assertIsNotNone(self.store.deleted_at)
        self.assertEqual(self.store.name, 'Seller A Store')
        self.assertFalse(Product.objects.get(id=product_id).is_active)
        # Rows are kept: store, product, completed order and audit trail remain.
        self.assertTrue(Product.objects.filter(id=product_id, store_id=self.store.id).exists())
        self.assertTrue(Order.objects.filter(id=order.id, order_status='completed').exists())
        audit = AuditLog.objects.filter(
            action='store.deleted', target_type='store', target_id=self.store.id
        ).latest('id')
        after = _state(audit.after_state)
        self.assertEqual(after['status'], 'deleted')
        self.assertEqual(after['products_deactivated'], 1)
        # No stock reservation was left active or stranded.
        self.assertFalse(StockReservation.objects.filter(
            product_id=product_id, status='active'
        ).exists())

        page = self.seller_client.get('/sell/store/')
        self.assertContains(page, 'حذف‌شده')
        self.assertContains(page, 'فقط خواندنی')
        self.assertNotContains(page, 'ویرایش اطلاعات فروشگاه')
        self.assertNotContains(page, 'id="delete-store-form"')
        products_page = self.seller_client.get('/sell/products/')
        self.assertContains(products_page, 'فقط خواندنی')
        self.assertNotContains(products_page, f'/sell/products/{product_id}/edit/')

        # Read-only: update/status/delete/product endpoints refuse changes.
        for payload in (
            {'action': 'update', **self.store_payload(name='تغییر')},
            {'action': 'activate', 'confirm': '1'},
            {'action': 'deactivate', 'confirm': '1'},
            {'action': 'delete', 'typed_name': self.store.name, 'confirm': '1'},
        ):
            self.seller_client.post('/sell/store/', payload)
        self.store.refresh_from_db()
        self.assertEqual(self.store.status, 'deleted')
        self.assertEqual(self.store.name, 'Seller A Store')
        with self.assertRaises(ServiceError):
            update_store(
                self.seller, self.store, name='تغییر', description='',
                category_id=self.category.id, delivery_instructions='',
                delivery_contact='',
            )
        with self.assertRaises(ServiceError):
            set_store_status(self.seller, self.store, 'active', confirmed=True)
        self.assertEqual(
            self.seller_client.get('/sell/products/new/').status_code, 302
        )
        self.assertEqual(
            self.seller_client.get(f'/sell/products/{product_id}/edit/').status_code,
            302,
        )

        # Hidden from every buyer surface; deleted store cannot be recreated.
        anon = Client()
        self.assertEqual(anon.get(f'/products/{product_id}/').status_code, 404)
        for url in (
            '/', '/?page=2', '/products/more/?page=1',
            f'/categories/{self.category.id}/',
            '/search/?q=Seller A Product', '/search/?q=Seller A Store',
        ):
            resp = anon.get(url)
            self.assertNotContains(resp, f'/products/{product_id}/', msg_prefix=url)
            if '/search/' not in url:
                self.assertNotContains(resp, 'Seller A Store', msg_prefix=url)
        with self.assertRaises(ServiceError):
            create_store(
                self.seller, name='فروشگاه دوم', description='',
                category_id=self.category.id, delivery_instructions='',
                delivery_contact='',
            )
        self.assertEqual(Store.objects.filter(seller_id=self.seller.id).count(), 1)

    def test_store_name_has_no_unique_constraint_and_deleted_name_is_not_reserved(self):
        # Two different sellers can hold stores with the same name.
        self.other_store.name = self.store.name
        self.other_store.save(update_fields=['name'])
        self.assertEqual(
            Store.objects.filter(name=self.store.name).count(), 2
        )
        # Soft-delete the first store, then a fresh seller reuses the same name.
        r = self.seller_client.post('/sell/store/', {
            'action': 'delete', 'typed_name': self.store.name, 'confirm': '1',
        })
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertEqual(self.store.status, 'deleted')
        self.assertEqual(self.store.name, 'Seller A Store')
        fresh, cat = make_approved_seller('09129990001', cat=self.category)
        created = create_store(
            fresh, name='Seller A Store', description='',
            category_id=cat.id, delivery_instructions='', delivery_contact='',
        )
        self.assertEqual(created.name, 'Seller A Store')
        self.assertEqual(Store.objects.filter(name='Seller A Store').count(), 3)
        # The deleted seller still cannot create a second store under the same account.
        with self.assertRaises(ServiceError):
            create_store(
                self.seller, name='Another', description='',
                category_id=self.category.id, delivery_instructions='',
                delivery_contact='',
            )


class ProductWholeNumberAndReservedTests(StoreSettingsBase):
    def product_payload(self, **overrides):
        data = {
            'name': 'عدد تست',
            'category': str(self.category.id),
            'description': '',
            'price': '100000',
            'unit': 'بسته',
            'badge': '',
            'stock_on_hand': '5',
            'is_active': 'on',
        }
        data.update(overrides)
        return data

    def test_stock_accepts_persian_digits_and_rejects_text_decimal_negative_empty(self):
        r = self.seller_client.post(
            '/sell/products/new/', self.product_payload(
                name='فارسی دیجیت', stock_on_hand='۱۲', price='۱۰۰۰۰۰'
            )
        )
        self.assertEqual(r.status_code, 302)
        product = Product.objects.get(store_id=self.store.id, name='فارسی دیجیت')
        self.assertEqual(product.stock_on_hand, 12)
        self.assertEqual(product.price, 100000)
        self.assertEqual(product.unit, 'بسته')

        cases = [
            ('5 بسته', 'واحد را در فیلد «واحد» بنویس'),
            ('2.5', 'عدد صحیح غیرمنفی'),
            ('-1', 'نمی‌تواند منفی باشد'),
            ('', 'موجودی فیزیکی الزامی است'),
            ('abc', 'عدد صحیح غیرمنفی'),
        ]
        count_before = Product.objects.filter(store_id=self.store.id).count()
        for index, (value, expected) in enumerate(cases):
            r = self.seller_client.post(
                '/sell/products/new/', self.product_payload(
                    name=f'بد {index}', stock_on_hand=value
                )
            )
            self.assertEqual(r.status_code, 200, msg=value)
            body = r.content.decode()
            self.assertIn('موجودی فیزیکی', body)
            self.assertIn(expected, body)
        self.assertEqual(
            Product.objects.filter(store_id=self.store.id).count(), count_before
        )

    def test_price_rejects_text_decimal_negative_zero_and_empty(self):
        count_before = Product.objects.filter(store_id=self.store.id).count()
        for index, (value, expected) in enumerate([
            ('1000.5', 'عدد صحیح مثبت'),
            ('1000abc', 'عدد صحیح مثبت'),
            ('-100', 'عدد صحیح مثبت'),
            ('0', 'بزرگ‌تر از صفر'),
            ('', 'قیمت الزامی است'),
            ('۱۰۰۰ ریال', 'عدد صحیح مثبت'),
        ]):
            r = self.seller_client.post(
                '/sell/products/new/', self.product_payload(
                    name=f'قیمت بد {index}', price=value
                )
            )
            self.assertEqual(r.status_code, 200, msg=value)
            body = r.content.decode()
            self.assertIn('قیمت', body)
            self.assertIn(expected, body)
        self.assertEqual(
            Product.objects.filter(store_id=self.store.id).count(), count_before
        )

    def test_service_layer_enforces_whole_numbers_without_the_form(self):
        self.assertEqual(parse_stock_on_hand('۰۱۲'), 12)
        self.assertEqual(validate_price_rials('۱۲۳۴'), 1234)
        for bad in ('5 بسته', '2.5', '-2', '', '1e3'):
            with self.assertRaises(ServiceError):
                parse_stock_on_hand(bad)
        for bad in ('0', '-5', '12.5', '5 بسته', '', '0x10'):
            with self.assertRaises(ServiceError):
                validate_price_rials(bad)
        product = create_product(
            self.seller, self.store, name='سرویس', category_id=self.category.id,
            description='', price='۲۰۰۰۰۰', stock_on_hand='۷', is_active=True,
            unit='دانه',
        )
        self.assertEqual((product.price, product.stock_on_hand), (200000, 7))
        before = Product.objects.count()
        with self.assertRaises(ServiceError):
            create_product(
                self.seller, self.store, name='نامعتبر', category_id=self.category.id,
                description='', price='100000', stock_on_hand='5 بسته', is_active=True,
            )
        with self.assertRaises(ServiceError):
            create_product(
                self.seller, self.store, name='نامعتبر', category_id=self.category.id,
                description='', price='1000.5', stock_on_hand='5', is_active=True,
            )
        self.assertEqual(Product.objects.count(), before)
        with self.assertRaises(ServiceError):
            update_product(
                self.seller, product, name='سرویس', category_id=self.category.id,
                description='', price='200000', stock_on_hand='-۱', is_active=True,
            )

    def test_below_reserved_error_names_the_reserved_number_and_note_visibility(self):
        product = self.product
        product.stock_on_hand = 5
        product.stock_reserved = 2
        product.save(update_fields=['stock_on_hand', 'stock_reserved'])

        edit_url = f'/sell/products/{product.id}/edit/'
        page = self.seller_client.get(edit_url)
        self.assertContains(
            page,
            '۲ عدد در سفارش‌های در حال انجام است، پس موجودی نمی‌تواند کمتر از ۲ باشد.',
        )
        # No reserved stock -> no note; create page never shows the note.
        product.stock_reserved = 0
        product.save(update_fields=['stock_reserved'])
        self.assertNotContains(
            self.seller_client.get(edit_url), 'عدد در سفارش‌های در حال انجام'
        )
        create_page = self.seller_client.get('/sell/products/new/')
        self.assertNotContains(create_page, 'عدد در سفارش‌های در حال انجام')
        self.assertNotContains(create_page, 'موجودی رزروشده توسط سیستم')

        product.stock_reserved = 2
        product.save(update_fields=['stock_reserved'])
        r = self.seller_client.post(edit_url, self.product_payload(
            name=product.name, stock_on_hand='1', price=str(product.price)
        ))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn('نمی‌تواند کمتر از ۲ باشد', body)
        self.assertIn('۲ عدد در سفارش‌های در حال انجام است', body)
        product.refresh_from_db()
        self.assertEqual((product.stock_on_hand, product.stock_reserved), (5, 2))
        # Equal to reserved is accepted (available becomes zero).
        ok = self.seller_client.post(edit_url, self.product_payload(
            name=product.name, stock_on_hand='۲', price=str(product.price)
        ))
        self.assertEqual(ok.status_code, 302)
        product.refresh_from_db()
        self.assertEqual((product.stock_on_hand, product.stock_reserved), (2, 2))

    def test_reservation_lifecycle_reserve_commit_release_and_return(self):
        product = self.product
        product.stock_on_hand = 5
        product.stock_reserved = 0
        product.save(update_fields=['stock_on_hand', 'stock_reserved'])

        # Reserve on a real pending-payment checkout: stock stays, reserved rises.
        order = self.start_unpaid_order()
        item = OrderItem.objects.get(order_id=order.id)
        product.refresh_from_db()
        self.assertEqual((product.stock_on_hand, product.stock_reserved), (5, 1))
        reservation = StockReservation.objects.get(order_item_id=item.id)
        self.assertEqual(reservation.status, 'active')
        # Releasing an active reservation (cancel path) returns held stock once.
        release_reservation(reservation.id, reason='buyer_cancelled')
        product.refresh_from_db()
        self.assertEqual((product.stock_on_hand, product.stock_reserved), (5, 0))
        self.assertEqual(
            StockReservation.objects.get(order_item_id=item.id).status,
            'released',
        )

        # Paying commits the reservation: both on-hand and reserved drop by 1.
        order = create_paid_order(self.buyer, product)
        item = OrderItem.objects.get(order_id=order.id)
        product.refresh_from_db()
        self.assertEqual((product.stock_on_hand, product.stock_reserved), (4, 0))
        self.assertEqual(
            StockReservation.objects.get(order_item_id=item.id).status,
            'committed',
        )

        # Rejecting a paid order releases the committed stock and returns it once.
        order = transition_order(
            order, 'rejected', actor_type='seller', actor_user_id=self.seller.id,
            reason='not_available',
        )
        product.refresh_from_db()
        self.assertEqual((product.stock_on_hand, product.stock_reserved), (5, 0))
        self.assertEqual(
            StockReservation.objects.get(order_item_id=item.id).status,
            'released',
        )
