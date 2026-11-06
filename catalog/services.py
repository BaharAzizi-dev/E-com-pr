from dataclasses import dataclass

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accounts.mixins import get_user_roles, has_role
from catalog.models import Category, SellerProfile, StockMovement
from catalog.search import escape_like, normalize_search_text
from core.audit import write_audit
from core.models import Product, Store, User


class ServiceError(Exception):
    pass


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
                        after_state={'review_status': 'approved'}, reason=reason_clean, ip=ip)
        else:
            profile.review_status = 'rejected'
            profile.reviewed_by_id = _actor_id(admin_user)
            profile.reviewed_at = now
            profile.review_reason = reason_clean
            profile.save()
            write_audit(_actor_id(admin_user), 'seller_application.rejected', target_type='seller_profile',
                        target_id=target_user_id, before_state=before,
                        after_state={'review_status': 'rejected'}, reason=reason_clean, ip=ip)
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


def create_store(user, *, name, description, category_id, delivery_instructions, delivery_contact, ip=None):
    require_approved_seller(user)
    uid = _actor_id(user)
    name = (name or '').strip()
    description = (description or '').strip() if description is not None else ''
    delivery_instructions = (delivery_instructions or '').strip() if delivery_instructions is not None else ''
    delivery_contact = (delivery_contact or '').strip() or None
    if not name:
        raise ServiceError('نام فروشگاه الزامی است.')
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
            )
            write_audit(uid, 'store.created', target_type='store', target_id=store.id,
                        after_state={'name': name, 'category_id': cat.id}, ip=ip)
            return store
    except IntegrityError:
        raise ServiceError('هر فروشنده فقط یک فروشگاه می‌تواند داشته باشد.')


def validate_price_rials(value):
    raw = str(value).strip() if value is not None else ''
    if raw == '':
        raise ServiceError('قیمت الزامی است.')
    # reject decimals/text/negatives
    if not raw.isdigit():
        raise ServiceError('قیمت باید عدد صحیح ریال و بزرگ‌تر از صفر باشد.')
    price = int(raw)
    if price <= 0:
        raise ServiceError('قیمت باید بزرگ‌تر از صفر باشد.')
    return price


def create_product(user, store, *, name, category_id, description, price, stock_on_hand, is_active, ip=None):
    uid = _actor_id(user)
    if str(getattr(store, 'seller_id', None)) != str(uid):
        raise ServiceError('دسترسی غیرمجاز.')
    name = (name or '').strip()
    if not name:
        raise ServiceError('نام محصول الزامی است.')
    price_val = validate_price_rials(price)
    try:
        stock_val = int(str(stock_on_hand).strip())
    except Exception:
        raise ServiceError('موجودی نامعتبر است.')
    if stock_val < 0:
        raise ServiceError('موجودی نمی‌تواند منفی باشد.')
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
                    after_state={'name': name, 'price': price_val, 'stock_on_hand': stock_val, 'is_active': bool(is_active)}, ip=ip)
        return product


def update_product(user, product, *, name, category_id, description, price, stock_on_hand, is_active, ip=None):
    uid = _actor_id(user)
    if str(getattr(product.store, 'seller_id', None)) != str(uid):
        raise ServiceError('دسترسی غیرمجاز.')
    name = (name or '').strip()
    if not name:
        raise ServiceError('نام محصول الزامی است.')
    price_val = validate_price_rials(price)
    try:
        new_stock = int(str(stock_on_hand).strip())
    except Exception:
        raise ServiceError('موجودی نامعتبر است.')
    cat = Category.objects.filter(id=category_id, is_active=True).first()
    if cat is None:
        raise ServiceError('دسته‌بندی نامعتبر است.')
    with transaction.atomic():
        # lock row for stock floor (AC-03)
        locked = Product.objects.select_for_update().get(id=product.id)
        if new_stock < locked.stock_reserved:
            raise ServiceError('موجودی فیزیکی نمی‌تواند کمتر از موجودی رزروشده باشد.')
        before = {'price': locked.price, 'stock_on_hand': locked.stock_on_hand, 'stock_reserved': locked.stock_reserved, 'is_active': locked.is_active}
        delta = new_stock - locked.stock_on_hand
        locked.name = name
        locked.category_id = cat.id
        locked.description = (description or '').strip()
        locked.price = price_val
        locked.stock_on_hand = new_stock
        locked.is_active = bool(is_active)
        try:
            locked.save()
        except Exception:
            raise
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
