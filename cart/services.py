"""Server-side single-store cart (F-07, PRD 5.7, AC-04).

The cart never reserves stock (BR-02). It checks current availability when an
item is added and again on every display/breakdown, so a stale cart cannot hide
an out-of-stock or deactivated product. Checkout (Phase 4) owns the final
server-side price/stock validation and the order amount snapshot.
"""
from django.db import transaction
from django.utils import timezone

from cart.models import Cart, CartItem
from core.models import Product
from core.money import amount_a, buyer_fee_b
from core.settings_reader import get_system_setting


class CartError(Exception):
    """A cart action the buyer cannot perform."""


class StoreConflict(CartError):
    """The product is from another store and needs explicit confirmation."""

    def __init__(self, *, current_store, new_store, product, quantity):
        super().__init__('این محصول از فروشگاه دیگری است.')
        self.current_store = current_store
        self.new_store = new_store
        self.product = product
        self.quantity = quantity


def _quantity(value):
    try:
        qty = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise CartError('تعداد نامعتبر است.') from exc
    if qty <= 0:
        raise CartError('تعداد باید بزرگ‌تر از صفر باشد.')
    return qty


def _available(product):
    return product.stock_on_hand - product.stock_reserved


def add_to_cart(user_id, product_id, *, quantity=1, replace=False):
    """Add one product to the user's single-store cart.

    Returns ``(cart, product)``. If the cart belongs to another store, raises
    StoreConflict unless ``replace=True``; only an explicit confirmation may
    replace the cart.
    """
    qty = _quantity(quantity)
    product = Product.objects.select_related('store').filter(id=product_id).first()
    if product is None or not product.is_active or product.store.status != 'active':
        raise CartError('این محصول در دسترس نیست.')
    if str(product.store.seller_id) == str(user_id):
        raise CartError('نمی‌توانید از فروشگاه خودتان خرید کنید.')
    available = _available(product)
    if available <= 0:
        raise CartError('این محصول موجود نیست.')
    if qty > available:
        raise CartError('تعداد درخواستی بیشتر از موجودی است.')

    now = timezone.now()
    with transaction.atomic():
        cart = Cart.objects.select_for_update().filter(user_id=user_id).first()
        if cart is not None:
            if cart.store_id != product.store_id and not replace:
                raise StoreConflict(
                    current_store=cart.store,
                    new_store=product.store,
                    product=product,
                    quantity=qty,
                )
            if replace:
                # Explicit replacement means the cart ends up with exactly
                # this request's product/quantity, even when the old cart was
                # already from the same store (a double-clicked Replace must
                # not add the quantity twice).
                CartItem.objects.filter(cart_id=cart.id).delete()
                cart.store_id = product.store_id

        if cart is None:
            cart = Cart.objects.create(user_id=user_id, store_id=product.store_id)

        item = CartItem.objects.filter(cart_id=cart.id, product_id=product.id).first()
        new_quantity = (item.quantity if item is not None else 0) + qty
        if new_quantity > available:
            raise CartError('تعداد درخواستی بیشتر از موجودی است.')
        if item is None:
            CartItem.objects.create(cart_id=cart.id, product_id=product.id, quantity=new_quantity)
        else:
            CartItem.objects.filter(cart_id=cart.id, product_id=product.id).update(quantity=new_quantity)

        cart.updated_at = now
        cart.save(update_fields=['store_id', 'updated_at'])
    return cart, product


def remove_from_cart(user_id, product_id):
    cart = Cart.objects.filter(user_id=user_id).first()
    if cart is None:
        return False
    deleted, _ = CartItem.objects.filter(cart_id=cart.id, product_id=product_id).delete()
    if deleted and not CartItem.objects.filter(cart_id=cart.id).exists():
        # An empty cart keeps no store lock, so the next add starts cleanly.
        cart.delete()
    return bool(deleted)


def _money_breakdown(subtotal_p):
    """Buyer-facing breakdown ``P, B, A`` through the shared PRD 3.2 math."""
    bps = int(get_system_setting('buyer_fee_bps', 0) or 0)
    fee_b = buyer_fee_b(subtotal_p, bps)
    return bps, fee_b, amount_a(subtotal_p, fee_b)


def cart_summary(user_id):
    """Return the cart with current prices/stock and the PRD price breakdown.

    ``items`` carry ``line_total``, ``available_count`` and ``is_available``.
    Unavailable lines stay visible so the buyer sees why checkout will block.
    """
    cart = Cart.objects.select_related('store').filter(user_id=user_id).first()
    if cart is None:
        bps, fee_b, total_a = _money_breakdown(0)
        return {
            'cart': None,
            'items': [],
            'subtotal_p': 0,
            'buyer_fee_bps': bps,
            'buyer_fee_b': fee_b,
            'amount_a': total_a,
            'has_unavailable': False,
        }

    items = list(
        CartItem.objects.filter(cart_id=cart.id)
        .select_related('product', 'product__store')
        .order_by('product_id')
    )
    subtotal_p = 0
    has_unavailable = False
    for item in items:
        product = item.product
        available_count = _available(product)
        item.available_count = available_count
        item.is_available = (
            product.is_active
            and product.store.status == 'active'
            and available_count >= item.quantity
            and str(product.store.seller_id) != str(user_id)
        )
        item.line_total = product.price * item.quantity
        subtotal_p += item.line_total
        if not item.is_available:
            has_unavailable = True

    bps, fee_b, total_a = _money_breakdown(subtotal_p)
    return {
        'cart': cart,
        'items': items,
        'subtotal_p': subtotal_p,
        'buyer_fee_bps': bps,
        'buyer_fee_b': fee_b,
        'amount_a': total_a,
        'has_unavailable': has_unavailable,
    }
