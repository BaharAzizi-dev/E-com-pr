"""Small template context shared by every page."""
from django.conf import settings
from django.db import DatabaseError
from django.db.models import Sum

from accounts.mixins import get_user_roles


def user_roles(request):
    """Expose signed-in roles, nav counts, category chips and consent modal."""
    demo_mode = str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock'
    base = {
        'user_roles': [],
        'demo_mode': demo_mode,
        'nav_categories': [],
        'nav_unread_count': 0,
        'nav_cart_count': 0,
        'nav_has_seller_application': False,
        'nav_is_seller': False,
        'nav_is_admin': False,
        'room_consent_modal': None,
    }
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        try:
            from catalog.discovery import active_categories_with_products

            base['nav_categories'] = list(active_categories_with_products())
        except DatabaseError:
            pass
        return base

    uid = request.user.id
    roles = get_user_roles(uid)
    base['user_roles'] = roles
    base['nav_is_seller'] = 'seller' in roles
    base['nav_is_admin'] = 'admin' in roles
    try:
        from cart.models import CartItem
        from catalog.discovery import active_categories_with_products
        from catalog.models import SellerProfile
        from core.models import Notification, Store
        from core.persian import format_rials

        base['nav_has_seller_application'] = SellerProfile.objects.filter(
            user_id=uid
        ).exists()

        base['nav_categories'] = list(active_categories_with_products())
        base['nav_unread_count'] = format_rials(
            Notification.objects.filter(user_id=uid, is_read=False).count(),
            grouping=False,
        )
        base['nav_cart_count'] = format_rials(
            CartItem.objects.filter(cart__user_id=uid).aggregate(
                total=Sum('quantity')
            )['total']
            or 0,
            grouping=False,
        )
        path = getattr(request, 'path', '') or ''
        if (
            request.method == 'GET'
            and 'seller' in roles
            and path.startswith('/sell/')
        ):
            store = Store.objects.filter(seller_id=uid).first()
            if (
                store is not None
                and store.status != 'deleted'
                and not store.room_consent_prompted
            ):
                base['room_consent_modal'] = {
                    'store': store,
                    'label': store.public_room_label or '',
                    'show': store.show_public_room,
                    'creating': False,
                }
            elif (
                store is None
                and path.startswith('/sell/store/')
                and not request.session.get('room_consent_pending')
            ):
                base['room_consent_modal'] = {
                    'store': None,
                    'label': '',
                    'show': False,
                    'creating': True,
                }
    except DatabaseError:
        pass
    return base
