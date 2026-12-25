"""Read-only home/catalog discovery helpers: stats, badges and live feed.

No buyer data is ever read or rendered here (PRV-01/02/04). The live feed
caches only completed order ids, product names, store ids and times; the
consent-gated room label is read fresh on every render so turning consent OFF
hides the label immediately even while the base feed is cached.
"""
from datetime import timedelta

from django.core.cache import cache
from django.db.models import Count, F
from django.utils import timezone

from catalog.models import Category, ProductImage
from core.models import Product, Store
from core.persian import format_rials, format_toman, relative_time

LIVE_FEED_CACHE_KEY = 'live_orders_feed_v1'
LIVE_FEED_CACHE_SECONDS = 60


def active_categories_with_products():
    """Active categories that have an active in-stock product in an active store."""
    product_cat_ids = (
        Product.objects.filter(
            is_active=True,
            stock_on_hand__gt=F('stock_reserved'),
            store__status='active',
        )
        .values_list('category_id', flat=True)
    )
    store_cat_ids = (
        Product.objects.filter(
            is_active=True,
            stock_on_hand__gt=F('stock_reserved'),
            store__status='active',
        )
        .values_list('store__category_id', flat=True)
    )
    ids = set(product_cat_ids) & set(store_cat_ids)
    if not ids:
        return Category.objects.none()
    return Category.objects.filter(id__in=ids, is_active=True).order_by(
        'sort_order', 'name'
    )


def stock_label(available):
    if available <= 0:
        return 'ناموجود'
    if available < 5:
        return 'محدود'
    return 'موجود'


def public_room_label(store):
    """Only an explicit consent ON with a non-empty label is public."""
    if store is None or not store.show_public_room:
        return ''
    return (store.public_room_label or '').strip()


def badge_display(product, available):
    """Automatic low-stock badge under 5, otherwise the seller's badge text."""
    if available <= 0:
        return 'ناموجود'
    if available < 5:
        return f'تنها {format_rials(available)} تا مونده'
    return (product.badge or '').strip()


def completed_order_counts(store_ids):
    ids = list({int(sid) for sid in store_ids if sid is not None})
    if not ids:
        return {}
    rows = (
        _completed_orders()
        .filter(store_id__in=ids)
        .values('store_id')
        .annotate(total=Count('id'))
    )
    return {row['store_id']: row['total'] for row in rows}


def _completed_orders():
    from orders.models import Order

    return Order.objects.filter(order_status='completed')


def completed_count_for_store(store_id):
    return completed_order_counts([store_id]).get(int(store_id), 0)


def decorate_store(store, count=None):
    if count is None:
        count = completed_count_for_store(store.id)
    store.completed_count = count
    store.completed_count_display = (
        f'{format_rials(count)} سفارش' if count else ''
    )
    store.public_room_label_display = public_room_label(store)
    return store


def decorate_product_list(products):
    products = list(products)
    if not products:
        return products
    store_ids = {p.store_id for p in products}
    product_ids = [p.id for p in products]
    cat_ids = {p.category_id for p in products} | {
        p.store.category_id for p in products
    }
    cat_names = dict(
        Category.objects.filter(id__in=cat_ids).values_list('id', 'name')
    )
    counts = completed_order_counts(store_ids)
    first_images = {}
    for product_id, image_id in (
        ProductImage.objects.filter(product_id__in=product_ids)
        .order_by('product_id', 'sort_order', 'id')
        .values_list('product_id', 'id')
    ):
        first_images.setdefault(product_id, image_id)
    for p in products:
        available = p.stock_on_hand - p.stock_reserved
        p.available = available
        p.stock_label = stock_label(available)
        p.badge_display = badge_display(p, available)
        p.price_toman = format_toman(p.price)
        p.category_name = cat_names.get(p.category_id, '')
        p.primary_image_id = first_images.get(p.id)
        count = counts.get(p.store_id, 0)
        p.store_completed_count = count
        p.store_completed_display = (
            f'{format_rials(count)} سفارش' if count else ''
        )
        p.store_public_room_label = public_room_label(p.store)
    return products


def best_sellers_this_week(*, limit=5, now=None):
    now = now or timezone.now()
    since = now - timedelta(days=7)
    rows = list(
        _completed_orders()
        .filter(completed_at__gte=since, store__status='active')
        .values('store_id')
        .annotate(total=Count('id'))
        .order_by('-total', 'store_id')[:limit]
    )
    if not rows:
        return []
    names = dict(
        Store.objects.filter(
            id__in=[r['store_id'] for r in rows], status='active'
        ).values_list('id', 'name')
    )
    return [
        {
            'store_id': row['store_id'],
            'store_name': names.get(row['store_id'], ''),
            'count': row['total'],
            'count_display': f'{format_rials(row["total"])} سفارش',
        }
        for row in rows
        if names.get(row['store_id'])
    ]


def _live_feed_base():
    cached = cache.get(LIVE_FEED_CACHE_KEY)
    if cached is not None:
        return cached
    from orders.models import Order, OrderItem

    orders = list(
        Order.objects.filter(order_status='completed', store__status='active')
        .order_by('-completed_at', '-id')
        .values_list('id', 'store_id', 'completed_at')[:5]
    )
    names = {}
    for order_id, product_name in (
        OrderItem.objects.filter(order_id__in=[o[0] for o in orders])
        .order_by('order_id', 'id')
        .values_list('order_id', 'product_name')
    ):
        names.setdefault(order_id, product_name)
    base = [
        {
            'order_id': order_id,
            'store_id': store_id,
            'completed_at': completed_at,
            'product_name': names.get(order_id, ''),
        }
        for order_id, store_id, completed_at in orders
    ]
    cache.set(LIVE_FEED_CACHE_KEY, base, LIVE_FEED_CACHE_SECONDS)
    return base


def invalidate_live_feed_cache():
    cache.delete(LIVE_FEED_CACHE_KEY)


def live_orders_feed(*, limit=5, now=None):
    now = now or timezone.now()
    base = _live_feed_base()[:limit]
    if not base:
        return []
    store_ids = {item['store_id'] for item in base}
    stores = {
        s.id: s
        for s in Store.objects.filter(id__in=store_ids).only(
            'id', 'show_public_room', 'public_room_label'
        )
    }
    result = []
    for item in base:
        label = public_room_label(stores.get(item['store_id']))
        product_name = item['product_name']
        if label:
            text = f'{label} {product_name} تحویل داد'
            anonymous = False
        else:
            text = f'یک سفارش {product_name} تحویل داده شد'
            anonymous = True
        result.append(
            {
                'product_name': product_name,
                'relative_time': relative_time(item['completed_at'], now=now),
                'room_label': label,
                'text': text,
                'is_anonymous': anonymous,
            }
        )
    return result
