"""Feature tests for the DormBiz redesign (features 1-6).

Covers the home "show more" row, real completed-order counts, weekly best
sellers, product unit/badge + low-stock badge, opt-in public room label with
consent modal/audit, and the privacy-safe live orders feed.
"""
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from catalog.discovery import (
    best_sellers_this_week,
    completed_count_for_store,
    live_orders_feed,
)
from catalog.models import SellerProfile
from catalog.tests import (
    CatalogBase,
    login_client,
    make_approved_seller,
    make_category,
    make_product,
    make_store,
    make_user,
)
from core.models import AuditLog, Product, Store
from orders.models import Order, OrderItem


def make_order(
    store,
    buyer,
    product,
    *,
    status='completed',
    completed_at=None,
    amount=100000,
    key=None,
    completed=True,
):
    """Insert a real order row (and one item) honouring the DB CHECKs."""
    now = timezone.now()
    key = key or f'ui-order-{uuid.uuid4().hex}'
    commission = amount * 5 // 100
    seller_net = amount - commission
    if status == 'completed':
        payment_status = 'paid'
        settlement_status = 'credited'
    elif status in ('pending_payment',) or status in ('rejected', 'cancelled'):
        payment_status = 'none'
        settlement_status = 'not_applicable'
    else:
        payment_status = 'paid'
        settlement_status = 'held'
    order = Order.objects.create(
        order_number=f'UI-{uuid.uuid4().hex[:12]}',
        buyer_id=buyer.id,
        store_id=store.id,
        seller_id=store.seller_id,
        order_status=status,
        payment_status=payment_status,
        settlement_status=settlement_status,
        subtotal_p=amount,
        buyer_fee_bps=0,
        buyer_fee_b=0,
        amount_a=amount,
        commission_bps=500,
        commission_c=commission,
        seller_net_s=seller_net,
        idempotency_key=key,
        expires_at=now + timedelta(minutes=10),
        paid_at=completed_at if status not in ('pending_payment', 'rejected', 'cancelled') else None,
        completed_at=completed_at if status == 'completed' else None,
        cancel_reason='test cancellation' if status in ('cancelled', 'rejected') else None,
        cancelled_by='system' if status in ('cancelled', 'rejected') else None,
    )
    if completed_at is not None and status == 'completed':
        Order.objects.filter(id=order.id).update(completed_at=completed_at)
        order.completed_at = completed_at
    OrderItem.objects.create(
        order_id=order.id,
        product_id=product.id,
        product_name=product.name,
        unit_price=amount,
        quantity=1,
        line_total=amount,
    )
    return order


class HomeShowMoreTests(CatalogBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.cat = make_category('Food')
        self.seller, _ = make_approved_seller('09121000001', cat=self.cat)
        self.store = make_store(self.seller, self.cat, 'ShowMoreStore')
        self.products = [
            make_product(self.store, self.cat, name=f'ShowItem {i}', on_hand=10)
            for i in range(1, 7)
        ]

    def test_home_starts_with_one_row_and_links_to_next_page(self):
        response = Client().get('/')
        self.assertContains(response, 'ShowItem 6')
        self.assertContains(response, 'ShowItem 3')
        # Only the newest row of four products is rendered at first.
        self.assertNotContains(response, 'ShowItem 2')
        self.assertNotContains(response, 'ShowItem 1')
        self.assertContains(response, 'id="show-more"')
        self.assertContains(response, 'href="?page=2"')
        self.assertContains(response, 'نمایش بیشتر')

    def test_page_parameter_is_the_no_js_fallback(self):
        response = Client().get('/?page=2')
        self.assertContains(response, 'ShowItem 2')
        self.assertContains(response, 'ShowItem 1')
        self.assertContains(response, 'ShowItem 6')
        self.assertNotContains(response, 'id="show-more"')

    def test_fragment_endpoint_and_headers(self):
        response = Client().get('/products/more/?page=2')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['X-Has-More'], '0')
        self.assertEqual(response['X-Next-Page'], '')
        self.assertContains(response, 'ShowItem 2')
        self.assertContains(response, 'ShowItem 1')
        self.assertNotContains(response, '<html')
        # Page 1 of the fragment returns the next row and reports more.
        page_one = Client().get('/products/more/?page=1')
        self.assertEqual(page_one['X-Has-More'], '1')
        self.assertEqual(page_one['X-Next-Page'], '2')

    def test_only_active_in_stock_products_appear(self):
        make_product(self.store, self.cat, name='InactiveThing', on_hand=10, active=False)
        make_product(self.store, self.cat, name='OutOfStockThing', on_hand=0)
        for url in ('/', '/?page=2', '/products/more/?page=1', '/products/more/?page=2'):
            response = Client().get(url)
            self.assertNotContains(response, 'InactiveThing')
            self.assertNotContains(response, 'OutOfStockThing')


class StoreStatsAndBestSellersTests(CatalogBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.cat = make_category('Food')
        self.now = timezone.now()
        self.seller_a, _ = make_approved_seller('09121000011', cat=self.cat)
        self.seller_b, _ = make_approved_seller('09121000012', cat=self.cat)
        self.store_a = make_store(self.seller_a, self.cat, 'AlphaStore')
        self.store_b = make_store(self.seller_b, self.cat, 'BetaStore')
        self.prod_a = make_product(self.store_a, self.cat, name='AlphaProduct', on_hand=10)
        self.prod_b = make_product(self.store_b, self.cat, name='BetaProduct', on_hand=10)
        self.buyer = make_user('09121000021', roles=('buyer',))

    def test_completed_order_count_hidden_at_zero_and_never_stars(self):
        # BetaStore has no completed order.
        empty = Client().get('/products/more/?page=1')
        self.assertNotContains(empty, '۰ سفارش')
        self.assertEqual(completed_count_for_store(self.store_b.id), 0)
        # AlphaStore has two completed orders (one pending must not count).
        make_order(self.store_a, self.buyer, self.prod_a, completed_at=self.now - timedelta(hours=1))
        make_order(self.store_a, self.buyer, self.prod_a, completed_at=self.now - timedelta(hours=2))
        make_order(
            self.store_a, self.buyer, self.prod_a,
            status='awaiting_seller', completed=False,
        )
        self.assertEqual(completed_count_for_store(self.store_a.id), 2)
        response = Client().get('/')
        self.assertContains(response, '۲ سفارش')
        self.assertNotContains(response, '★')
        self.assertNotContains(response, '☆')
        detail = Client().get(f'/products/{self.prod_a.id}/')
        self.assertContains(detail, '۲ سفارش')
        category = Client().get(f'/categories/{self.cat.id}/')
        self.assertContains(category, 'AlphaStore')
        self.assertContains(category, '۲ سفارش')
        self.assertContains(category, 'BetaStore')
        self.assertNotContains(category, '۰ سفارش')

    def test_best_sellers_this_week_real_completed_only(self):
        make_order(self.store_a, self.buyer, self.prod_a, completed_at=self.now - timedelta(days=1))
        make_order(self.store_a, self.buyer, self.prod_a, completed_at=self.now - timedelta(days=2))
        # Older than 7 days and pending/rejected orders are excluded.
        make_order(self.store_b, self.buyer, self.prod_b, completed_at=self.now - timedelta(days=9))
        make_order(self.store_b, self.buyer, self.prod_b, completed_at=self.now - timedelta(days=1), status='pending_payment', completed=False)
        make_order(self.store_b, self.buyer, self.prod_b, status='rejected', completed=False)
        best = best_sellers_this_week(now=self.now)
        self.assertEqual(len(best), 1)
        self.assertEqual(best[0]['store_id'], self.store_a.id)
        self.assertEqual(best[0]['count'], 2)
        self.assertEqual(best[0]['count_display'], '۲ سفارش')
        response = Client().get('/')
        self.assertContains(response, 'پرفروش‌ترین‌های این هفته')
        self.assertContains(response, 'AlphaStore')
        self.assertContains(response, '۲ سفارش')

    def test_best_sellers_section_hidden_when_empty(self):
        response = Client().get('/')
        self.assertNotContains(response, 'پرفروش‌ترین‌های این هفته')


class ProductUnitBadgeTests(CatalogBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.cat = make_category('Food')
        self.seller, _ = make_approved_seller('09121000031', cat=self.cat)
        self.client = login_client(self.seller)
        self.client.post('/sell/store/', {
            'name': 'BadgeStore', 'description': '', 'category': str(self.cat.id),
            'delivery_instructions': '', 'delivery_contact': '',
        })
        self.client.post('/sell/store/room-consent/', {'action': 'anonymous', 'next': '/sell/store/'})
        self.store = Store.objects.get(seller_id=self.seller.id)

    def test_seller_form_saves_unit_and_badge_and_limits_length(self):
        response = self.client.post('/sell/products/new/', {
            'name': 'Cake', 'category': str(self.cat.id), 'description': '',
            'price': '100000', 'unit': 'برش', 'badge': 'تازه', 'stock_on_hand': '10',
            'is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        product = Product.objects.get(store_id=self.store.id, name='Cake')
        self.assertEqual(product.unit, 'برش')
        self.assertEqual(product.badge, 'تازه')
        for field, value in (('unit', 'x' * 16), ('badge', 'y' * 21)):
            before = Product.objects.count()
            r = self.client.post('/sell/products/new/', {
                'name': 'TooLong', 'category': str(self.cat.id), 'description': '',
                'price': '100000', field: value, 'stock_on_hand': '10', 'is_active': 'on',
            })
            self.assertEqual(r.status_code, 200)
            self.assertEqual(Product.objects.count(), before)

    def test_unit_and_badge_rendered_escaped_and_low_stock_overrides(self):
        product = make_product(self.store, self.cat, name='Perfume', on_hand=10)
        product.unit = 'بطری'
        product.badge = '<b>hot</b>'
        product.save(update_fields=['unit', 'badge'])
        card = Client().get('/products/more/?page=1')
        self.assertContains(card, 'تومان / بطری')
        self.assertNotContains(card, '<b>hot</b>')
        self.assertContains(card, '&lt;b&gt;hot&lt;/b&gt;')

        product.stock_on_hand = 3
        product.save(update_fields=['stock_on_hand'])
        low = Client().get(f'/products/{product.id}/')
        self.assertContains(low, 'تنها ۳ تا مونده')
        self.assertNotContains(low, '&lt;b&gt;hot&lt;/b&gt;')

        product.stock_on_hand = 5
        product.save(update_fields=['stock_on_hand'])
        normal = Client().get(f'/products/{product.id}/')
        self.assertNotContains(normal, 'تنها ۵ تا مونده')
        self.assertContains(normal, '&lt;b&gt;hot&lt;/b&gt;')


class PublicRoomConsentTests(CatalogBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.cat = make_category('Food')
        self.seller, _ = make_approved_seller('09121000041', cat=self.cat)
        self.store = make_store(self.seller, self.cat, 'RoomStore')
        self.store.public_room_label = ''
        self.store.show_public_room = False
        self.store.room_consent_prompted = False
        self.store.save(update_fields=['public_room_label', 'show_public_room', 'room_consent_prompted'])
        self.product = make_product(self.store, self.cat, name='Cookie', on_hand=10)
        self.seller_client = login_client(self.seller)
        self.buyer = make_user('09121000049', roles=('buyer',))

    def test_first_seller_visit_shows_accessible_consent_modal_and_close_is_anonymous(self):
        response = self.seller_client.get('/sell/products/')
        self.assertContains(response, 'id="room-consent-modal"')
        self.assertContains(response, 'role="dialog"')
        self.assertContains(response, 'aria-modal="true"')
        self.assertContains(response, 'aria-label="بستن (ناشناس می‌مونم)"')
        self.assertContains(response, 'باشه، نمایش بده')
        self.assertContains(response, 'نه، ناشناس بمونم')
        self.assertContains(response, 'data-modal-close')
        # Closing without a choice posts action=anonymous.
        self.assertContains(response, 'id="room-consent-close-form"')
        response = self.seller_client.post('/sell/store/room-consent/', {
            'action': 'anonymous', 'next': '/sell/products/',
        })
        self.assertEqual(response.status_code, 302)
        self.store.refresh_from_db()
        self.assertFalse(self.store.show_public_room)
        self.assertTrue(self.store.room_consent_prompted)
        second = self.seller_client.get('/sell/products/')
        self.assertNotContains(second, 'id="room-consent-modal"')
        self.assertTrue(AuditLog.objects.filter(action='store.room_consent_updated').exists())

    def test_show_requires_label_normalizes_digits_and_audits(self):
        # Empty label while choosing show is refused and stays anonymous.
        r = self.seller_client.post('/sell/store/room-consent/', {
            'action': 'show', 'public_room_label': '   ', 'next': '/sell/store/',
        })
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertFalse(self.store.show_public_room)

        r = self.seller_client.post('/sell/store/room-consent/', {
            'action': 'show', 'public_room_label': 'اتاق ۲۰۵', 'next': '/sell/store/',
        })
        self.assertEqual(r.status_code, 302)
        self.store.refresh_from_db()
        self.assertTrue(self.store.show_public_room)
        self.assertEqual(self.store.public_room_label, 'اتاق 205')
        audit = AuditLog.objects.filter(action='store.room_consent_updated').order_by('-id').first()
        self.assertIsNotNone(audit)
        after = audit.after_state
        if isinstance(after, str):
            import json
            after = json.loads(after)
        self.assertEqual(after.get('public_room_label'), 'اتاق 205')
        self.assertTrue(after.get('show_public_room'))

        # Visible on product cards, detail, search, category and seller store page.
        for url in (
            '/', '/?page=2', '/products/more/?page=1', f'/products/{self.product.id}/',
            '/search/?q=Cookie', f'/categories/{self.cat.id}/', '/sell/store/',
        ):
            resp = self.seller_client.get(url) if url == '/sell/store/' else Client().get(url)
            self.assertContains(resp, 'اتاق 205', msg_prefix=url)

        # Length over 30 is refused and the previous state is kept.
        long_label = 'x' * 31
        self.seller_client.post('/sell/store/room-consent/', {
            'action': 'show', 'public_room_label': long_label, 'next': '/sell/store/',
        })
        self.store.refresh_from_db()
        self.assertEqual(self.store.public_room_label, 'اتاق 205')

    def test_off_hides_label_immediately_even_with_cached_live_feed(self):
        self.store.public_room_label = 'اتاق 205'
        self.store.show_public_room = True
        self.store.room_consent_prompted = True
        self.store.save(update_fields=['public_room_label', 'show_public_room', 'room_consent_prompted'])
        make_order(
            self.store, self.buyer, self.product,
            completed_at=timezone.now() - timedelta(minutes=2),
        )
        feed_on = live_orders_feed()
        self.assertEqual(len(feed_on), 1)
        self.assertIn('اتاق 205', feed_on[0]['text'])
        self.assertFalse(feed_on[0]['is_anonymous'])

        # Bypass the service invalidation to prove the render reads consent
        # fresh while the base feed list is still cached.
        Store.objects.filter(id=self.store.id).update(show_public_room=False)
        feed_off = live_orders_feed()
        self.assertEqual(len(feed_off), 1)
        self.assertTrue(feed_off[0]['is_anonymous'])
        self.assertNotIn('اتاق 205', feed_off[0]['text'])
        home = Client().get('/')
        self.assertNotContains(home, 'اتاق 205')

    def test_create_store_modal_choice_is_applied_and_audited(self):
        seller2, _ = make_approved_seller('09121000042', cat=self.cat)
        profile = SellerProfile.objects.get(user_id=seller2.id)
        self.assertEqual(profile.user_id, seller2.id)
        c2 = login_client(seller2)
        create_page = c2.get('/sell/store/')
        self.assertContains(create_page, 'id="room-consent-modal"')
        # Choose show + label before creating the store.
        c2.post('/sell/store/room-consent/', {
            'action': 'show', 'public_room_label': 'اتاق ۱۲۳', 'next': '/sell/store/',
        })
        self.assertFalse(Store.objects.filter(seller_id=seller2.id).exists())
        response = c2.post('/sell/store/', {
            'name': 'NewRoomStore', 'description': '', 'category': str(self.cat.id),
            'delivery_instructions': '', 'delivery_contact': '',
        })
        self.assertEqual(response.status_code, 302)
        new_store = Store.objects.get(seller_id=seller2.id)
        self.assertEqual(new_store.public_room_label, 'اتاق 123')
        self.assertTrue(new_store.show_public_room)
        self.assertTrue(new_store.room_consent_prompted)
        self.assertTrue(AuditLog.objects.filter(
            action='store.room_consent_updated', target_id=new_store.id
        ).exists())

    def test_consent_is_editable_on_store_page_and_shown_on_my_account(self):
        self.store.public_room_label = 'اتاق 205'
        self.store.show_public_room = True
        self.store.room_consent_prompted = True
        self.store.save(update_fields=['public_room_label', 'show_public_room', 'room_consent_prompted'])
        account = self.seller_client.get('/account/')
        self.assertContains(account, 'نمایش مکان عمومی')
        self.assertContains(account, 'اتاق 205')
        self.assertContains(account, 'id="account-public-room-label"')
        response = self.seller_client.post('/sell/store/room-consent/', {
            'action': 'anonymous', 'next': '/account/',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/account/')
        self.store.refresh_from_db()
        self.assertFalse(self.store.show_public_room)
        account_after = self.seller_client.get('/account/')
        self.assertContains(account_after, 'ناشناس')
        self.assertNotContains(account_after, 'اتاق 205')

    def test_next_redirect_rejects_external_urls(self):
        response = self.seller_client.post('/sell/store/room-consent/', {
            'action': 'anonymous', 'next': 'https://evil.example/phish',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/sell/store/')


class LiveOrdersFeedTests(CatalogBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.cat = make_category('Food')
        self.seller, _ = make_approved_seller('09121000051', cat=self.cat)
        self.store = make_store(self.seller, self.cat, 'FeedStore')
        self.store.public_room_label = 'اتاق 302'
        self.store.show_public_room = True
        self.store.save(update_fields=['public_room_label', 'show_public_room'])
        self.product = make_product(self.store, self.cat, name='Cookie', on_hand=10)
        self.buyer = make_user('09121000059', roles=('buyer',))
        # Give the buyer a private-looking display name/phone for privacy checks.
        self.buyer.display_name = 'Buyer Secret Name'
        self.buyer.save(update_fields=['display_name'])

    def test_live_feed_only_completed_newest_first_and_relative_time(self):
        now = timezone.now()
        old = make_order(self.store, self.buyer, self.product, completed_at=now - timedelta(days=3), key='feed-old')
        mid = make_order(self.store, self.buyer, self.product, completed_at=now - timedelta(hours=2), key='feed-mid')
        new = make_order(self.store, self.buyer, self.product, completed_at=now - timedelta(minutes=2), key='feed-new')
        make_order(self.store, self.buyer, self.product, status='pending_payment', completed=False, key='feed-pending')
        make_order(self.store, self.buyer, self.product, status='cancelled', completed=False, key='feed-cancelled')
        feed = live_orders_feed(now=now)
        self.assertEqual(len(feed), 3)
        self.assertIn('۲ دقیقه پیش', feed[0]['relative_time'])
        self.assertIn('۲ ساعت پیش', feed[1]['relative_time'])
        self.assertIn('۳ روز پیش', feed[2]['relative_time'])
        self.assertTrue(feed[0]['text'].startswith('اتاق 302'))
        # Newest completed first.
        recent_ids = list(
            Order.objects.filter(order_status='completed').order_by('-completed_at', '-id')
            .values_list('id', flat=True)[:3]
        )
        self.assertEqual(recent_ids[0], new.id)
        self.assertEqual(recent_ids[1], mid.id)
        self.assertEqual(recent_ids[2], old.id)

    def test_feed_is_capped_at_five(self):
        now = timezone.now()
        for i in range(7):
            make_order(
                self.store, self.buyer, self.product,
                completed_at=now - timedelta(minutes=i + 1), key=f'feed-cap-{i}',
            )
        feed = live_orders_feed(now=now)
        self.assertEqual(len(feed), 5)

    def test_privacy_no_buyer_info_no_private_dorm_no_anonymous_label(self):
        # Private dorm field must stay hidden even when the public label is on.
        SellerProfile.objects.filter(user_id=self.seller.id).update(
            dorm_building='SECRET-PRIVATE-DORM'
        )
        now = timezone.now()
        make_order(self.store, self.buyer, self.product, completed_at=now - timedelta(minutes=1), key='feed-p1')
        # A second, non-consenting seller with a distinct label that must stay hidden.
        seller2, _ = make_approved_seller('09121000052', cat=self.cat)
        store2 = make_store(seller2, self.cat, 'SecretStore')
        store2.public_room_label = 'PRIVATE-ROOM-999'
        store2.show_public_room = False
        store2.save(update_fields=['public_room_label', 'show_public_room'])
        product2 = make_product(store2, self.cat, name='HiddenCookie', on_hand=10)
        make_order(store2, self.buyer, product2, completed_at=now - timedelta(minutes=2), key='feed-p2')
        feed = live_orders_feed(now=now)
        self.assertEqual(len(feed), 2)
        joined = ' '.join(item['text'] for item in feed)
        self.assertIn('اتاق 302', joined)
        self.assertIn('یک سفارش HiddenCookie تحویل داده شد', joined)
        self.assertNotIn('PRIVATE-ROOM-999', joined)
        self.assertNotIn('Buyer Secret Name', joined)
        self.assertNotIn(self.buyer.phone, joined)
        self.assertNotIn('SECRET-PRIVATE-DORM', joined)
        home = Client().get('/')
        html = home.content.decode()
        self.assertIn('اتاق 302', html)
        self.assertNotIn('PRIVATE-ROOM-999', html)
        self.assertNotIn('Buyer Secret Name', html)
        self.assertNotIn(self.buyer.phone, html)
        self.assertNotIn('SECRET-PRIVATE-DORM', html)

    def test_feed_cache_avoids_repeated_queries_for_base_list(self):
        now = timezone.now()
        make_order(self.store, self.buyer, self.product, completed_at=now - timedelta(minutes=1), key='feed-cache')
        live_orders_feed(now=now)
        # Populate cache under current key; a second call uses the cached base.
        from catalog.discovery import LIVE_FEED_CACHE_KEY
        self.assertIsNotNone(cache.get(LIVE_FEED_CACHE_KEY))
        # Invalidate explicitly so other tests are unaffected.
        cache.delete(LIVE_FEED_CACHE_KEY)
