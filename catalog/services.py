
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accounts.mixins import has_role
from catalog.models import Category, SellerProfile, StockMovement
from core.audit import write_audit
from core.models import Product, Store
from core.notifications import notify, notify_admins
from core.persian import format_rials, normalize_digits, parse_whole_number


class ServiceError(Exception):
    pass


def _clean_optional_text(value, max_length, label):
    text = (value or '').strip()
    if len(text) > max_length:
        raise ServiceError(f'{label} حداکثر {max_length} نویسه است.')
    return text


def _clean_public_room_label(value):
    return (normalize_digits(value or '')).strip()[:30] if len(
        (normalize_digits(value or '')).strip()
    ) <= 30 else None


def _actor_id(actor):
    return getattr(actor, 'id', actor)


def _clean_reason(reason):
    if reason is None:
        return None
    cleaned = str(reason).strip()
    return cleaned or None


def apply_for_seller(user, *, store_name, description, activity_category, dorm_building, terms_accepted, ip=None):
    uid = _actor_id(user)
    store_name = (store_name or '').strip()
    description = (description or '').strip() if description is not None else ''
    dorm_building = (dorm_building or '').strip()
    if not store_name:
        raise ServiceError('نام فروشگاه الزامی است.')
    if not activity_category:
        raise ServiceError('دسته‌بندی فعالیت الزامی است.')
    if not dorm_building:
        raise ServiceError('خوابگاه/ساختمان الزامی است.')
    if len(dorm_building) > 100:
        raise ServiceError('خوابگاه/ساختمان بیش از حد طولانی است.')
    if not terms_accepted:
        raise ServiceError('پذیرش شرایط الزامی است.')

    # activity_category must be an active admin-managed category name (text stored)
    cat = Category.objects.filter(name=activity_category, is_active=True).first()
    if cat is None:
        raise ServiceError('دسته‌بندی فعالیت نامعتبر است.')

    now = timezone.now()
    with transaction.atomic():
        existing = SellerProfile.objects.select_for_update().filter(user_id=uid).first()
        if existing is None:
            profile = SellerProfile.objects.create(
                user_id=uid,
                store_name=store_name,
                description=description,
                activity_category=cat.name,
                dorm_building=dorm_building,
                review_status='pending_review',
                reviewed_by=None,
                reviewed_at=None,
                review_reason=None,
                terms_accepted_at=now,
            )
            write_audit(uid, 'seller_application.submitted', target_type='seller_profile', target_id=uid,
                        after_state={'review_status': 'pending_review', 'store_name': store_name}, ip=ip)
            notify_admins(
                'admin_seller_application_submitted',
                f'seller_application:{uid}:submitted:{int(now.timestamp() * 1_000_000)}',
                ref_type='seller_profile', ref_id=uid,
            )
            return profile
        if existing.review_status == 'pending_review':
            raise ServiceError('درخواست شما در حال بررسی است.')
        if existing.review_status == 'approved':
            raise ServiceError('شما از قبل تأیید شده‌اید.')
        # reapply after rejection: update same row
        before = {'review_status': existing.review_status, 'review_reason': existing.review_reason}
        existing.store_name = store_name
        existing.description = description
        existing.activity_category = cat.name
        existing.dorm_building = dorm_building
        existing.review_status = 'pending_review'
        existing.reviewed_by = None
        existing.reviewed_at = None
        existing.review_reason = None
        existing.terms_accepted_at = now
        existing.save()
        write_audit(uid, 'seller_application.reapplied', target_type='seller_profile', target_id=uid,
                    before_state=before, after_state={'review_status': 'pending_review', 'store_name': store_name}, ip=ip)
        notify_admins(
            'admin_seller_application_submitted',
            f'seller_application:{uid}:reapplied:{int(now.timestamp() * 1_000_000)}',
            ref_type='seller_profile', ref_id=uid,
        )
        return existing


def admin_review_seller(admin_user, target_user_id, action, *, reason, ip=None):
    if not has_role(_actor_id(admin_user), 'admin'):
        raise ServiceError('دسترسی غیرمجاز.')
    reason_clean = _clean_reason(reason)
    if action not in ('approve', 'reject'):
        raise ServiceError('عمل نامعتبر.')
    if reason_clean is None:
        raise ServiceError('ثبت دلیل الزامی است.')
    now = timezone.now()
    with transaction.atomic():
        profile = SellerProfile.objects.select_for_update().filter(user_id=target_user_id).first()
        if profile is None:
            raise ServiceError('درخواست یافت نشد.')
        if profile.review_status != 'pending_review':
            raise ServiceError('فقط درخواست‌های در انتظار بررسی قابل اقدام هستند.')
        before = {'review_status': profile.review_status}
        if action == 'approve':
            profile.review_status = 'approved'
            profile.reviewed_by_id = _actor_id(admin_user)
            profile.reviewed_at = now
            profile.review_reason = reason_clean
            profile.save()
            with connection.cursor() as cur:
                cur.execute(
                    "INSERT INTO user_role (user_id, role, status, created_at) VALUES (%s, 'seller', 'active', %s) "
                    "ON CONFLICT (user_id, role) DO UPDATE SET status='active'",
                    [target_user_id, now],
                )
            write_audit(_actor_id(admin_user), 'seller_application.approved', target_type='seller_profile',
                        target_id=target_user_id, before_state=before,
                        after_state={'review_status': 'approved'}, reason=reason_clean, ip=ip,
                        requires_reason=True)
            notify(
                target_user_id, 'application_approved',
                f'seller_application:{target_user_id}:approved:{int(now.timestamp())}',
                ref_type='seller_profile', ref_id=target_user_id,
                link='/sell/apply/',
            )
        else:
            profile.review_status = 'rejected'
            profile.reviewed_by_id = _actor_id(admin_user)
            profile.reviewed_at = now
            profile.review_reason = reason_clean
            profile.save()
            write_audit(_actor_id(admin_user), 'seller_application.rejected', target_type='seller_profile',
                        target_id=target_user_id, before_state=before,
                        after_state={'review_status': 'rejected'}, reason=reason_clean, ip=ip,
                        requires_reason=True)
            notify(
                target_user_id, 'application_rejected',
                f'seller_application:{target_user_id}:rejected:{int(now.timestamp())}',
                ref_type='seller_profile', ref_id=target_user_id,
                link='/sell/apply/',
            )
        return profile


def require_approved_seller(user):
    uid = _actor_id(user)
    if not has_role(uid, 'seller'):
        raise ServiceError('نقش فروشندهٔ فعال ندارید.')
    profile = SellerProfile.objects.filter(user_id=uid).first()
    if profile is None or profile.review_status != 'approved':
        raise ServiceError('فروشندهٔ تأییدشده نیستید.')
    return profile


def get_or_none_store(user):
    uid = _actor_id(user)
    return Store.objects.filter(seller_id=uid).first()


def create_store(user, *, name, description, category_id, delivery_instructions, delivery_contact,
                 public_room_label='', show_public_room=False, room_consent_prompted=False, ip=None):
    require_approved_seller(user)
    uid = _actor_id(user)
    name = _clean_store_name(name)
    description = (description or '').strip() if description is not None else ''
    delivery_instructions = (delivery_instructions or '').strip() if delivery_instructions is not None else ''
    delivery_contact = (delivery_contact or '').strip() or None
    raw_label = normalize_digits(public_room_label or '').strip()
    if len(raw_label) > 30:
        raise ServiceError('برچسب مکان عمومی حداکثر ۳۰ نویسه است.')
    show_room = bool(show_public_room)
    if show_room and not raw_label:
        raise ServiceError('برای نمایش عمومی، یک برچسب کوتاه مثل «اتاق ۲۰۵» بنویس.')
    if Store.objects.filter(seller_id=uid).exists():
        raise ServiceError('هر فروشنده فقط یک فروشگاه می‌تواند داشته باشد.')
    cat = Category.objects.filter(id=category_id, is_active=True).first()
    if cat is None:
        raise ServiceError('دسته‌بندی نامعتبر است.')
    try:
        with transaction.atomic():
            store = Store.objects.create(
                seller_id=uid,
                category_id=cat.id,
                name=name,
                description=description,
                status='active',
                delivery_instructions=delivery_instructions,
                delivery_contact=delivery_contact,
                public_room_label=raw_label,
                show_public_room=show_room,
                room_consent_prompted=bool(room_consent_prompted),
            )
            write_audit(uid, 'store.created', target_type='store', target_id=store.id,
                        after_state={
                            'name': name, 'category_id': cat.id,
                            'show_public_room': show_room,
                        }, ip=ip)
            if show_room or raw_label or room_consent_prompted:
                write_audit(
                    uid, 'store.room_consent_updated', target_type='store',
                    target_id=store.id,
                    before_state={'show_public_room': False, 'public_room_label': ''},
                    after_state={
                        'show_public_room': show_room,
                        'public_room_label': raw_label,
                    },
                    ip=ip,
                )
            return store
    except IntegrityError:
        raise ServiceError('هر فروشنده فقط یک فروشگاه می‌تواند داشته باشد.')


def update_store_room_consent(user, store, *, show_public_room, public_room_label='', prompted=True, ip=None):
    """Update the opt-in public room label and audit every actual change."""
    uid = _actor_id(user)
    if str(store.seller_id) != str(uid):
        raise ServiceError('دسترسی غیرمجاز.')
    if store.status == 'deleted':
        raise ServiceError('این فروشگاه حذف شده و فقط خواندنی است.')
    label = normalize_digits(public_room_label or '').strip()
    if len(label) > 30:
        raise ServiceError('برچسب مکان عمومی حداکثر ۳۰ نویسه است.')
    show = bool(show_public_room)
    if show and not label:
        raise ServiceError('برای نمایش عمومی، یک برچسب کوتاه مثل «اتاق ۲۰۵» بنویس.')
    before = {
        'public_room_label': store.public_room_label,
        'show_public_room': store.show_public_room,
        'room_consent_prompted': store.room_consent_prompted,
    }
    after = {
        'public_room_label': label,
        'show_public_room': show,
        'room_consent_prompted': bool(prompted) or store.room_consent_prompted,
    }
    if before == after:
        return store
    with transaction.atomic():
        store.public_room_label = after['public_room_label']
        store.show_public_room = after['show_public_room']
        store.room_consent_prompted = after['room_consent_prompted']
        store.save(update_fields=[
            'public_room_label', 'show_public_room', 'room_consent_prompted',
        ])
        write_audit(
            uid, 'store.room_consent_updated', target_type='store',
            target_id=store.id, before_state=before, after_state=after, ip=ip,
        )
    from catalog.discovery import invalidate_live_feed_cache
    invalidate_live_feed_cache()
    return store


def _clean_store_name(name):
    cleaned = (name or '').strip()
    if not cleaned:
        raise ServiceError('نام فروشگاه الزامی است.')
    if len(cleaned) > 200:
        raise ServiceError('نام فروشگاه حداکثر ۲۰۰ نویسه است.')
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ServiceError('نام فروشگاه نویسهٔ نامعتبر دارد.')
    return cleaned


def _store_audit_state(store):
    return {
        'name': store.name,
        'description': store.description,
        'category_id': store.category_id,
        'delivery_instructions': store.delivery_instructions,
        'delivery_contact': store.delivery_contact or '',
    }


def _require_owned_store(user, store):
    uid = _actor_id(user)
    if store is None or str(store.seller_id) != str(uid):
        raise ServiceError('دسترسی غیرمجاز.')
    return uid


def update_store(user, store, *, name, description, category_id, delivery_instructions,
                 delivery_contact, ip=None):
    """Edit the seller's own store information and audit the before/after state."""
    require_approved_seller(user)
    uid = _require_owned_store(user, store)
    name = _clean_store_name(name)
    description = (description or '').strip() if description is not None else ''
    delivery_instructions = (
        (delivery_instructions or '').strip() if delivery_instructions is not None else ''
    )
    delivery_contact = (delivery_contact or '').strip() or None
    try:
        category_id = int(category_id)
    except (TypeError, ValueError):
        raise ServiceError('دسته‌بندی نامعتبر است.')
    cat = Category.objects.filter(id=category_id, is_active=True).first()
    if cat is None:
        raise ServiceError('دسته‌بندی نامعتبر است.')
    with transaction.atomic():
        locked = Store.objects.select_for_update().filter(id=store.id).first()
        if locked is None or str(locked.seller_id) != str(uid):
            raise ServiceError('دسترسی غیرمجاز.')
        if locked.status == 'deleted':
            raise ServiceError('این فروشگاه حذف شده و فقط خواندنی است.')
        before = _store_audit_state(locked)
        after = {
            'name': name,
            'description': description,
            'category_id': cat.id,
            'delivery_instructions': delivery_instructions,
            'delivery_contact': delivery_contact or '',
        }
        if before == after:
            return locked
        locked.name = name
        locked.description = description
        locked.category_id = cat.id
        locked.delivery_instructions = delivery_instructions
        locked.delivery_contact = delivery_contact
        locked.updated_at = timezone.now()
        locked.save(update_fields=[
            'name', 'description', 'category_id', 'delivery_instructions',
            'delivery_contact', 'updated_at',
        ])
        write_audit(
            uid, 'store.updated', target_type='store', target_id=locked.id,
            before_state=before, after_state=after, ip=ip,
        )
    return locked


def set_store_status(user, store, target_status, *, confirmed=False, ip=None):
    """Deactivate or reactivate an owned store; never changes a deleted store."""
    if target_status not in ('active', 'inactive'):
        raise ServiceError('وضعیت فروشگاه نامعتبر است.')
    if not confirmed:
        raise ServiceError('برای تغییر وضعیت فروشگاه باید تأیید کنی.')
    require_approved_seller(user)
    uid = _require_owned_store(user, store)
    with transaction.atomic():
        locked = Store.objects.select_for_update().filter(id=store.id).first()
        if locked is None or str(locked.seller_id) != str(uid):
            raise ServiceError('دسترسی غیرمجاز.')
        if locked.status == 'deleted':
            raise ServiceError('این فروشگاه حذف شده و قابل فعال‌سازی دوباره نیست.')
        if locked.status == target_status:
            return locked
        before = {'status': locked.status}
        locked.status = target_status
        locked.updated_at = timezone.now()
        locked.save(update_fields=['status', 'updated_at'])
        action = 'store.activated' if target_status == 'active' else 'store.deactivated'
        write_audit(
            uid, action, target_type='store', target_id=locked.id,
            before_state=before, after_state={'status': target_status}, ip=ip,
        )
    from catalog.discovery import invalidate_live_feed_cache

    invalidate_live_feed_cache()
    return locked


def store_delete_blockers(store):
    """Plain-Persian reasons that currently prevent permanently deleting a store."""
    from inventory.models import StockReservation
    from orders.models import Order
    from refunds.models import Refund
    from wallet.models import PayoutRequest
    from wallet.services import get_wallet

    reasons = []
    product_ids = list(
        Product.objects.filter(store_id=store.id).values_list('id', flat=True)
    )
    open_orders = (
        Order.objects.filter(store_id=store.id)
        .exclude(order_status__in=('completed', 'cancelled', 'rejected'))
        .count()
    )
    if open_orders:
        reasons.append(
            f'{format_rials(open_orders)} سفارش در حال انجام داری. تا همهٔ سفارش‌ها '
            'تکمیل یا لغو نشوند، فروشگاه حذف نمی‌شود.'
        )
    unresolved_refunds = Refund.objects.filter(
        order__store_id=store.id, status__in=('pending', 'failed')
    ).count()
    if unresolved_refunds:
        reasons.append(
            f'{format_rials(unresolved_refunds)} بازپرداخت هنوز کامل نشده است. '
            'اول باید وضعیت بازپرداخت خریدار روشن شود.'
        )
    open_payouts = PayoutRequest.objects.filter(
        seller_id=store.seller_id, status='requested'
    ).count()
    if open_payouts:
        reasons.append(
            f'{format_rials(open_payouts)} درخواست پرداخت باز داری. تا نتیجهٔ آن '
            'مشخص نشود، فروشگاه حذف نمی‌شود.'
        )
    wallet = get_wallet(store.seller_id)
    money = sum(int(wallet.get(key, 0) or 0) for key in ('pending', 'available', 'payout_hold'))
    if money > 0:
        reasons.append(
            f'در کیف پولت {format_rials(money)} ریال مانده است. برای حذف فروشگاه، '
            'اول موجودی کیف پول باید صفر شود.'
        )
    active_reservations = StockReservation.objects.filter(
        product_id__in=product_ids, status='active'
    ).count()
    if active_reservations:
        reasons.append(
            f'{format_rials(active_reservations)} رزرو موجودی فعال روی محصولات این '
            'فروشگاه است. تا رزرو آزاد یا تکمیل نشود، فروشگاه حذف نمی‌شود.'
        )
    return reasons


def delete_store(user, store, *, typed_name, confirmed=False, ip=None):
    """Permanent soft delete of an owned store; blocked until nothing is open.

    Products are deactivated in the same transaction so a concurrent checkout
    cannot create a reservation on a deleted store and strand reserved stock.
    Rows, orders, history, stock numbers and audit trail are kept.
    """
    require_approved_seller(user)
    uid = _require_owned_store(user, store)
    if not confirmed:
        raise ServiceError('برای حذف فروشگاه باید تأیید کنی.')
    with transaction.atomic():
        locked = Store.objects.select_for_update().filter(id=store.id).first()
        if locked is None or str(locked.seller_id) != str(uid):
            raise ServiceError('دسترسی غیرمجاز.')
        if locked.status == 'deleted':
            raise ServiceError('این فروشگاه قبلاً حذف شده است.')
        if (typed_name or '').strip() != locked.name.strip():
            raise ServiceError('نام واردشده با نام فروشگاه یکسان نیست.')
        product_ids = list(
            Product.objects.select_for_update()
            .filter(store_id=locked.id)
            .order_by('id')
            .values_list('id', flat=True)
        )
        blockers = store_delete_blockers(locked)
        if blockers:
            raise ServiceError('حذف فروشگاه ممکن نیست: ' + ' '.join(blockers))
        now = timezone.now()
        deactivated = 0
        if product_ids:
            deactivated = Product.objects.filter(
                id__in=product_ids, is_active=True
            ).update(is_active=False, updated_at=now)
        before = {'status': locked.status, 'name': locked.name}
        locked.status = 'deleted'
        locked.deleted_at = now
        locked.updated_at = now
        locked.save(update_fields=['status', 'deleted_at', 'updated_at'])
        write_audit(
            uid, 'store.deleted', target_type='store', target_id=locked.id,
            before_state=before,
            after_state={
                'status': 'deleted',
                'deleted_at': now.isoformat(),
                'products_deactivated': deactivated,
            },
            ip=ip,
        )
    from catalog.discovery import invalidate_live_feed_cache

    invalidate_live_feed_cache()
    return locked


STOCK_INVALID_MESSAGE = (
    'موجودی فیزیکی باید یک عدد صحیح غیرمنفی باشد؛ متن، اعشار یا علامت منفی '
    'مجاز نیست. واحد را در فیلد «واحد» بنویس.'
)
PRICE_INVALID_MESSAGE = (
    'قیمت باید یک عدد صحیح مثبت (بدون متن، اعشار یا علامت منفی) باشد.'
)


def parse_stock_on_hand(value):
    """Strict non-negative whole number for physical stock (Persian digits ok)."""
    raw = str(value).strip() if value is not None else ''
    if raw == '':
        raise ServiceError('موجودی فیزیکی الزامی است؛ فقط عدد صحیح غیرمنفی بنویس.')
    normalized = normalize_digits(raw).strip()
    if normalized.startswith('-'):
        raise ServiceError('موجودی فیزیکی نمی‌تواند منفی باشد.')
    try:
        return parse_whole_number(raw)
    except ValueError:
        raise ServiceError(STOCK_INVALID_MESSAGE)


def validate_price_rials(value):
    raw = str(value).strip() if value is not None else ''
    if raw == '':
        raise ServiceError('قیمت الزامی است.')
    try:
        price = parse_whole_number(raw)
    except ValueError:
        raise ServiceError(PRICE_INVALID_MESSAGE)
    if price <= 0:
        raise ServiceError('قیمت باید بزرگ‌تر از صفر باشد.')
    return price


def create_product(user, store, *, name, category_id, description, price, stock_on_hand, is_active,
                   unit='', badge='', ip=None):
    uid = _actor_id(user)
    if str(getattr(store, 'seller_id', None)) != str(uid):
        raise ServiceError('دسترسی غیرمجاز.')
    name = (name or '').strip()
    if not name:
        raise ServiceError('نام محصول الزامی است.')
    unit_val = _clean_optional_text(unit, 15, 'واحد محصول')
    badge_val = _clean_optional_text(badge, 20, 'برچسب محصول')
    price_val = validate_price_rials(price)
    stock_val = parse_stock_on_hand(stock_on_hand)
    cat = Category.objects.filter(id=category_id, is_active=True).first()
    if cat is None:
        raise ServiceError('دسته‌بندی نامعتبر است.')
    with transaction.atomic():
        product = Product.objects.create(
            store_id=store.id,
            category_id=cat.id,
            name=name,
            description=(description or '').strip(),
            price=price_val,
            unit=unit_val,
            badge=badge_val,
            stock_on_hand=stock_val,
            stock_reserved=0,
            is_active=bool(is_active),
        )
        if stock_val != 0:
            StockMovement.objects.create(
                product_id=product.id,
                movement_type='seller_edit',
                delta_on_hand=stock_val,
                delta_reserved=0,
                reason='initial_stock',
                ref_type='product',
                ref_id=product.id,
                actor_user_id=uid,
            )
        write_audit(uid, 'product.created', target_type='product', target_id=product.id,
                    after_state={'name': name, 'price': price_val, 'unit': unit_val, 'badge': badge_val,
                                 'stock_on_hand': stock_val, 'is_active': bool(is_active)}, ip=ip)
        return product


def update_product(user, product, *, name, category_id, description, price, stock_on_hand, is_active,
                   unit='', badge='', ip=None):
    uid = _actor_id(user)
    if str(getattr(product.store, 'seller_id', None)) != str(uid):
        raise ServiceError('دسترسی غیرمجاز.')
    name = (name or '').strip()
    if not name:
        raise ServiceError('نام محصول الزامی است.')
    unit_val = _clean_optional_text(unit, 15, 'واحد محصول')
    badge_val = _clean_optional_text(badge, 20, 'برچسب محصول')
    price_val = validate_price_rials(price)
    new_stock = parse_stock_on_hand(stock_on_hand)
    cat = Category.objects.filter(id=category_id, is_active=True).first()
    if cat is None:
        raise ServiceError('دسته‌بندی نامعتبر است.')
    with transaction.atomic():
        # lock row for stock floor (AC-03)
        locked = Product.objects.select_for_update().get(id=product.id)
        if new_stock < locked.stock_reserved:
            reserved_display = format_rials(locked.stock_reserved)
            raise ServiceError(
                f'موجودی فیزیکی نمی‌تواند کمتر از {reserved_display} باشد؛ '
                f'{reserved_display} عدد در سفارش‌های در حال انجام است، پس موجودی '
                f'نمی‌تواند کمتر از {reserved_display} باشد.'
            )
        before = {'price': locked.price, 'stock_on_hand': locked.stock_on_hand, 'stock_reserved': locked.stock_reserved, 'is_active': locked.is_active}
        delta = new_stock - locked.stock_on_hand
        locked.name = name
        locked.category_id = cat.id
        locked.description = (description or '').strip()
        locked.price = price_val
        locked.unit = unit_val
        locked.badge = badge_val
        locked.stock_on_hand = new_stock
        locked.is_active = bool(is_active)
        locked.save()
        if delta != 0:
            StockMovement.objects.create(
                product_id=locked.id,
                movement_type='seller_edit',
                delta_on_hand=delta,
                delta_reserved=0,
                reason='seller_stock_edit',
                ref_type='product',
                ref_id=locked.id,
                actor_user_id=uid,
            )
        write_audit(uid, 'product.updated', target_type='product', target_id=locked.id, before_state=before,
                    after_state={'price': price_val, 'stock_on_hand': new_stock, 'stock_reserved': locked.stock_reserved, 'is_active': bool(is_active)}, ip=ip)
        return locked
