import mimetypes
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.db import connection, transaction
from django.db.models import F
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from accounts.mixins import get_client_ip, has_role
from accounts.permissions import role_required
from catalog.demo_images import DEMO_IMAGE_DIR, is_demo_image_filename
from catalog.discovery import (
    active_categories_with_products,
    badge_display,
    best_sellers_this_week,
    completed_order_counts,
    decorate_product_list,
    decorate_store,
    live_orders_feed,
    stock_label,
)
from catalog.forms import (
    AdminCategoryForm,
    ProductForm,
    SellerApplicationForm,
    StoreForm,
)
from catalog.images import (
    ImageValidationError,
    save_private_image,
    validate_and_reencode,
)
from catalog.models import Category, ProductImage, SellerProfile
from catalog.search import escape_like, normalize_search_text
from catalog.services import (
    ServiceError,
    admin_review_seller,
    apply_for_seller,
    create_product,
    create_store,
    delete_store,
    require_approved_seller,
    set_store_status,
    store_delete_blockers,
    update_product,
    update_store,
    update_store_room_consent,
)
from core import form_tokens
from core.audit import write_audit
from core.models import Product, Store, User
from core.persian import format_toman, normalize_digits

MAX_PRODUCT_IMAGES = 5


def _forbidden():
    from django.core.exceptions import PermissionDenied
    raise PermissionDenied


def seller_apply(request):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())
    existing = SellerProfile.objects.filter(user_id=request.user.id).first()
    if request.method == 'POST':
        form = SellerApplicationForm(request.POST)
        if form.is_valid():
            dorm = normalize_digits(form.cleaned_data['dorm_building']).strip()
            if len(dorm) > 100:
                form.add_error('dorm_building', 'حداکثر ۱۰۰ نویسه.')
            else:
                try:
                    apply_for_seller(
                        request.user,
                        store_name=form.cleaned_data['store_name'],
                        description=form.cleaned_data.get('description', ''),
                        activity_category=form.cleaned_data['activity_category'],
                        dorm_building=dorm,
                        terms_accepted=form.cleaned_data['terms_accepted'],
                        ip=get_client_ip(request),
                    )
                    return redirect('seller_application_status')
                except ServiceError as e:
                    form.add_error(None, str(e))
    else:
        # PRV-01: never prefill/show dorm_building back to seller
        initial = {}
        if existing and existing.review_status == 'rejected':
            initial = {'store_name': existing.store_name, 'description': existing.description, 'activity_category': existing.activity_category}
        form = SellerApplicationForm(initial=initial)
    return render(request, 'catalog/seller_apply.html', {'form': form, 'existing': existing})


def seller_application_status(request):
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())
    profile = SellerProfile.objects.filter(user_id=request.user.id).first()
    # PRV-01: template must not render dorm_building
    return render(request, 'catalog/seller_application_status.html', {'profile': profile})


@role_required('seller')
def seller_panel(request):
    """Seller's home panel with the five main tiles and counts."""
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    from orders.models import Order
    from wallet.services import get_wallet

    store = Store.objects.filter(seller_id=request.user.id).first()
    products_qs = Product.objects.filter(store_id=store.id) if store else Product.objects.none()
    new_orders = Order.objects.filter(
        seller_id=request.user.id,
        payment_status='paid',
        order_status='awaiting_seller',
    ).count()
    wallet = get_wallet(request.user.id) if store is not None else None
    return render(request, 'catalog/seller_panel.html', {
        'store': store,
        'product_count': products_qs.count(),
        'new_orders_count': new_orders,
        'wallet': wallet,
    })


def can_create_store(user):
    if not user or not getattr(user, 'id', None):
        return False
    try:
        require_approved_seller(user)
    except ServiceError:
        return False
    return not Store.objects.filter(seller_id=user.id).exists()


@role_required('admin')
@csrf_protect
def admin_seller_applications(request):
    apps = SellerProfile.objects.all().order_by('-created_at', 'user_id')
    return render(request, 'catalog/admin_seller_applications.html', {'apps': apps})


@role_required('admin')
@csrf_protect
@require_POST
def admin_seller_application_review(request, user_id):
    action = request.POST.get('action')
    reason = request.POST.get('reason', '')
    try:
        admin_review_seller(request.user, user_id, action, reason=reason, ip=get_client_ip(request))
    except ServiceError as e:
        apps = SellerProfile.objects.all().order_by('-created_at', 'user_id')
        return render(request, 'catalog/admin_seller_applications.html', {'apps': apps, 'error': str(e), 'error_target': int(user_id)})
    return redirect('admin_seller_applications')


# --- categories admin ---

@role_required('admin')
@csrf_protect
def admin_categories(request):
    cats = Category.objects.all().order_by('sort_order', 'id')
    return render(request, 'catalog/admin_categories.html', {
        'cats': cats, 'form': AdminCategoryForm(),
        'once_token': form_tokens.new_token(),
    })


@role_required('admin')
@csrf_protect
@require_POST
def admin_category_create(request):
    once_token = request.POST.get('once_token', '')
    if form_tokens.is_replayed(request, once_token):
        return redirect('admin_categories')
    form = AdminCategoryForm(request.POST)
    if form.is_valid():
        name = form.cleaned_data['name'].strip()
        if Category.objects.filter(name=name).exists():
            form.add_error('name', 'دسته‌بندی با این نام از قبل وجود دارد.')
        else:
            Category.objects.create(
                name=name, is_active=form.cleaned_data['is_active'],
                sort_order=form.cleaned_data['sort_order'],
            )
            form_tokens.remember(request, once_token)
            return redirect('admin_categories')
    cats = Category.objects.all().order_by('sort_order', 'id')
    return render(request, 'catalog/admin_categories.html', {
        'cats': cats, 'form': form,
        'once_token': once_token or form_tokens.new_token(),
    })


@role_required('admin')
@csrf_protect
def admin_category_edit(request, cat_id):
    cat = get_object_or_404(Category, id=cat_id)
    if request.method == 'POST':
        form = AdminCategoryForm(request.POST)
        if form.is_valid():
            new_name = form.cleaned_data['name'].strip()
            if Category.objects.filter(name=new_name).exclude(id=cat.id).exists():
                form.add_error('name', 'دسته‌بندی با این نام از قبل وجود دارد.')
            else:
                cat.name = new_name
                cat.is_active = form.cleaned_data['is_active']
                cat.sort_order = form.cleaned_data['sort_order']
                cat.save()
                return redirect('admin_categories')
    else:
        form = AdminCategoryForm(initial={'name': cat.name, 'is_active': cat.is_active, 'sort_order': cat.sort_order})
    return render(request, 'catalog/admin_category_edit.html', {'cat': cat, 'form': form})


@role_required('admin')
def admin_panel(request):
    """Admin's home panel: status tiles and the «کارهای امروز» todo block."""
    from core.settings_reader import get_system_setting
    from orders.models import Order, Payment
    from refunds.models import STATUS_FAILED, Refund
    from wallet.models import PayoutRequest

    pending_apps = SellerProfile.objects.filter(review_status='pending_review').count()
    pending_details = SellerProfile.objects.filter(
        payout_details_status='pending'
    ).count()
    open_payouts = PayoutRequest.objects.filter(status='requested').count()
    failed_refunds = Refund.objects.filter(status=STATUS_FAILED).count()
    unknown_payments = Payment.objects.filter(status='unknown').count()
    awaiting_orders = Order.objects.filter(
        payment_status='paid', order_status='awaiting_seller'
    ).count()
    user_count = User.objects.count()
    category_count = Category.objects.count()
    min_payout = int(get_system_setting('min_payout_amount', 500000) or 0)
    tasks = [
        {
            'label': 'درخواست‌های فروشندگی در انتظار بررسی',
            'count': pending_apps,
            'url_name': 'admin_seller_applications',
            'hint': 'تأیید یا رد درخواست‌ها با ثبت دلیل.',
        },
        {
            'label': 'اطلاعات پرداخت در انتظار تأیید',
            'count': pending_details,
            'url_name': 'admin_payouts',
            'hint': 'نام، شماره ملی و شبا را بررسی کنید.',
        },
        {
            'label': 'درخواست‌های پرداخت باز',
            'count': open_payouts,
            'url_name': 'admin_payouts',
            'hint': 'پس از پرداخت واقعی/نمایشی، وضعیت را ثبت کنید.',
        },
        {
            'label': 'بازپرداخت‌های ناموفق',
            'count': failed_refunds,
            'url_name': 'admin_refund_failed',
            'hint': 'تلاش دوباره برای بازگرداندن وجه خریدار.',
        },
        {
            'label': 'پرداخت‌های نامشخص',
            'count': unknown_payments,
            'url_name': 'admin_orders',
            'hint': 'وضعیت پرداخت را از درگاه استعلام کنید.',
            'anchor': 'unknown-payments',
        },
        {
            'label': 'سفارش‌های در انتظار پذیرش فروشنده',
            'count': awaiting_orders,
            'url_name': 'admin_orders',
            'hint': 'در صورت گذشتن مهلت، وضعیت را پیگیری کنید.',
        },
    ]
    tiles = [
        {
            'title': 'درخواست‌های فروشندگی',
            'desc': f'{pending_apps} درخواست در انتظار بررسی',
            'url_name': 'admin_seller_applications',
        },
        {
            'title': 'صف پرداخت‌ها',
            'desc': f'{open_payouts} درخواست باز، {pending_details} اطلاعات در انتظار تأیید',
            'url_name': 'admin_payouts',
        },
        {
            'title': 'سفارش‌ها و پرداخت‌ها',
            'desc': f'{awaiting_orders} سفارش در انتظار پذیرش، {unknown_payments} پرداخت نامشخص',
            'url_name': 'admin_orders',
        },
        {
            'title': 'بازپرداخت‌ها',
            'desc': f'{failed_refunds} بازپرداخت ناموفق',
            'url_name': 'admin_refund_failed',
        },
        {
            'title': 'کاربران',
            'desc': f'{user_count} کاربر ثبت‌شده',
            'url_name': 'admin_sessions',
        },
        {
            'title': 'دسته‌بندی‌ها',
            'desc': f'{category_count} دسته‌بندی',
            'url_name': 'admin_categories',
        },
        {
            'title': 'داشبورد مالی',
            'desc': 'گزارش درآمد، کمیسیون و تسویه',
            'url_name': 'admin_reports',
        },
        {
            'title': 'تاریخچهٔ حسابرسی',
            'desc': 'جست‌وجو در رویدادهای حساس',
            'url_name': 'admin_audit_log',
        },
    ]
    if str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock':
        tiles.append({
            'title': 'کنترل‌های نمایش',
            'desc': 'سناریوهای درگاه نمایشی و وضعیت دادهٔ نمونه',
            'url_name': 'demo_controls',
        })
    return render(request, 'catalog/admin_panel.html', {
        'tasks': tasks,
        'tiles': tiles,
        'pending_task_count': sum(1 for t in tasks if t['count']),
        'min_payout': min_payout,
    })


# --- browsing ---

def _active_categories_with_products():
    return active_categories_with_products()


HOME_PAGE_SIZE = 4


def _home_queryset():
    cat_ids = list(active_categories_with_products().values_list('id', flat=True))
    if not cat_ids:
        return Product.objects.none()
    return (
        Product.objects.select_related('store')
        .filter(
            is_active=True,
            stock_on_hand__gt=F('stock_reserved'),
            store__status='active',
            category_id__in=cat_ids,
            store__category_id__in=cat_ids,
        )
        .order_by('-created_at', '-id')
    )


def _page_number(request):
    try:
        page = int(request.GET.get('page', '1'))
    except (TypeError, ValueError):
        page = 1
    return max(1, page)


def home(request):
    categories = list(active_categories_with_products())
    qs = _home_queryset()
    total = qs.count()
    page = _page_number(request)
    newest = decorate_product_list(qs[:page * HOME_PAGE_SIZE])
    has_more = total > len(newest)
    next_page = page + 1 if has_more else 0
    return render(request, 'catalog/home.html', {
        'categories': categories,
        'newest': newest,
        'page': page,
        'has_more': has_more,
        'next_page': next_page,
        'best_sellers': best_sellers_this_week(),
        'live_feed': live_orders_feed(),
    })


def home_more(request):
    """Small HTML fragment endpoint for the no-reload 'show more' row."""
    qs = _home_queryset()
    total = qs.count()
    page = _page_number(request)
    start = (page - 1) * HOME_PAGE_SIZE
    products = decorate_product_list(qs[start:start + HOME_PAGE_SIZE])
    shown = min(start + len(products), total)
    has_more = total > shown
    response = render(request, 'catalog/_product_cards_fragment.html', {
        'newest': products,
        'has_more': has_more,
        'next_page': page + 1 if has_more else 0,
    })
    response['X-Has-More'] = '1' if has_more else '0'
    response['X-Next-Page'] = str(page + 1) if has_more else ''
    return response


def _stock_label(available):
    return stock_label(available)


def category_detail(request, cat_id):
    cat = get_object_or_404(Category, id=cat_id, is_active=True)
    stores = list(
        Store.objects.filter(
            status='active', category_id=cat.id,
            product__is_active=True,
            product__stock_on_hand__gt=F('product__stock_reserved'),
            product__category_id=cat.id,
        ).distinct().order_by('name')
    )
    counts = completed_order_counts([s.id for s in stores])
    for store in stores:
        decorate_store(store, counts.get(store.id, 0))
    return render(request, 'catalog/category_detail.html', {'category': cat, 'stores': stores})


def search(request):
    q = (request.GET.get('q') or '').strip()
    results = []
    if q:
        nq = normalize_search_text(q)
        escaped = escape_like(nq)
        pattern = f'%{escaped}%'
        frm = "يكىة۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩"
        to = "یکیه01234567890123456789"
        norm_expr = "lower(translate({col}, %s, %s))"
        sql = (
            "SELECT DISTINCT p.id FROM product p JOIN store s ON s.id=p.store_id "
            "WHERE p.is_active AND s.status='active' AND p.stock_on_hand > p.stock_reserved "
            f"AND ({norm_expr.format(col='p.name')} LIKE %s ESCAPE '\\' "
            f"OR {norm_expr.format(col='s.name')} LIKE %s ESCAPE '\\')"
        )
        with connection.cursor() as cur:
            cur.execute(sql, [frm, to, pattern, frm, to, pattern])
            pids = [r[0] for r in cur.fetchall()]
        if pids:
            results = decorate_product_list(
                Product.objects.select_related('store')
                .filter(id__in=pids).order_by('-created_at', '-id')
            )
    return render(request, 'catalog/search.html', {'q': q, 'results': results})


def product_detail(request, product_id):
    product = get_object_or_404(Product.objects.select_related('store'), id=product_id)
    if not product.is_active or product.store.status != 'active':
        if not request.user.is_authenticated:
            raise Http404()
        uid = request.user.id
        if not (has_role(uid, 'admin') or str(product.store.seller_id) == str(uid)):
            raise Http404()
    images = list(ProductImage.objects.filter(product_id=product.id).order_by('sort_order', 'id'))
    decorate_product_list([product])
    decorate_store(product.store)
    available = product.stock_on_hand - product.stock_reserved
    return render(request, 'catalog/product_detail.html', {
        'product': product,
        'images': images,
        'price_toman': format_toman(product.price),
        'stock_label': _stock_label(available),
        'badge_display': badge_display(product, available),
        'available': available,
        'once_token': form_tokens.new_token(),
    })


# --- store & products (seller) ---

@role_required('seller')
@csrf_protect
def seller_store(request):
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = Store.objects.filter(seller_id=request.user.id).first()
    edit_form = None
    create_form = None
    if request.method == 'POST':
        if store is None:
            create_form = StoreForm(request.POST)
            if create_form.is_valid():
                try:
                    pending = request.session.pop('room_consent_pending', None) or {}
                    create_store(
                        request.user,
                        name=create_form.cleaned_data['name'],
                        description=create_form.cleaned_data.get('description', ''),
                        category_id=int(create_form.cleaned_data['category']),
                        delivery_instructions=create_form.cleaned_data.get('delivery_instructions', ''),
                        delivery_contact=create_form.cleaned_data.get('delivery_contact', ''),
                        public_room_label=pending.get('label', ''),
                        show_public_room=bool(pending.get('show')),
                        room_consent_prompted=bool(pending),
                        ip=get_client_ip(request),
                    )
                    if pending:
                        messages.success(request, 'نظرت دربارهٔ نمایش مکان عمومی ذخیره شد.')
                    return redirect('seller_store')
                except ServiceError as e:
                    create_form.add_error(None, str(e))
        elif store.status == 'deleted':
            messages.error(
                request,
                'این فروشگاه حذف شده و فقط خواندنی است؛ امکان ویرایش، تغییر وضعیت یا حذف دوباره نیست.',
            )
            return redirect('seller_store')
        else:
            action = request.POST.get('action', '')
            if action == 'update':
                edit_form = StoreForm(request.POST)
                if edit_form.is_valid():
                    try:
                        update_store(
                            request.user, store,
                            name=edit_form.cleaned_data['name'],
                            description=edit_form.cleaned_data.get('description', ''),
                            category_id=int(edit_form.cleaned_data['category']),
                            delivery_instructions=edit_form.cleaned_data.get(
                                'delivery_instructions', ''
                            ),
                            delivery_contact=edit_form.cleaned_data.get(
                                'delivery_contact', ''
                            ),
                            ip=get_client_ip(request),
                        )
                        messages.success(request, 'اطلاعات فروشگاه ذخیره شد.')
                        return redirect('seller_store')
                    except ServiceError as e:
                        edit_form.add_error(None, str(e))
            elif action in ('deactivate', 'activate'):
                target = 'active' if action == 'activate' else 'inactive'
                try:
                    set_store_status(
                        request.user, store, target,
                        confirmed=request.POST.get('confirm') in ('1', 'yes', 'on', 'true'),
                        ip=get_client_ip(request),
                    )
                except ServiceError as e:
                    messages.error(request, str(e))
                else:
                    if target == 'active':
                        messages.success(request, 'فروشگاه دوباره فعال شد و برای خریداران نمایش داده می‌شود.')
                    else:
                        messages.success(
                            request,
                            'فروشگاه غیرفعال شد؛ محصولاتش دیگر برای خریداران نمایش داده نمی‌شوند '
                            'و سفارش‌های پرداخت‌شدهٔ قبلی همچنان قابل انجام‌اند.',
                        )
                return redirect('seller_store')
            elif action == 'delete':
                try:
                    delete_store(
                        request.user, store,
                        typed_name=request.POST.get('typed_name', ''),
                        confirmed=request.POST.get('confirm') in ('1', 'yes', 'on', 'true'),
                        ip=get_client_ip(request),
                    )
                except ServiceError as e:
                    messages.error(request, str(e))
                else:
                    messages.success(
                        request,
                        'فروشگاه به‌صورت دائمی حذف شد. اطلاعات و تاریخچهٔ آن برای تو باقی می‌ماند '
                        'اما دیگر قابل بازگشت نیست.',
                    )
                return redirect('seller_store')
            else:
                return redirect('seller_store')
    elif store is None:
        # First visit (after the room-consent pop-up): show the empty
        # create-store form, not just a bare submit button.
        create_form = StoreForm()
    elif store is not None and store.status != 'deleted':
        edit_form = StoreForm(initial={
            'name': store.name,
            'description': store.description,
            'category': str(store.category_id),
            'delivery_instructions': store.delivery_instructions,
            'delivery_contact': store.delivery_contact or '',
        })
    if store is not None:
        decorate_store(store)
    blockers = []
    if store is not None and store.status != 'deleted':
        blockers = store_delete_blockers(store)
    return render(request, 'catalog/seller_store.html', {
        'store': store,
        'form': create_form if store is None else None,
        'edit_form': edit_form if store is not None and store.status != 'deleted' else None,
        'can_create': store is None,
        'can_manage': store is not None and store.status != 'deleted',
        'delete_blockers': blockers,
        'room_consent_action': reverse_room_consent(),
    })


def reverse_room_consent():
    from django.urls import reverse
    return reverse('seller_room_consent')


@role_required('seller')
@csrf_protect
@require_POST
def seller_room_consent(request):
    """Save the opt-in public room label/consent (modal or store page form)."""
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = Store.objects.filter(seller_id=request.user.id).first()
    action = request.POST.get('action', 'save')
    label = request.POST.get('public_room_label', '')
    if action == 'show':
        show = True
    elif action in ('anonymous', 'dismiss'):
        # Closing the modal, choosing "stay anonymous" or "don't show again"
        # all persist an explicit anonymous choice so the modal never returns.
        show = False
    else:
        show = request.POST.get('show_public_room') in ('1', 'on', 'true', 'True')
    if store is not None:
        try:
            update_store_room_consent(
                request.user, store,
                show_public_room=show,
                public_room_label=label,
                prompted=True,
                ip=get_client_ip(request),
            )
        except ServiceError as e:
            messages.error(request, str(e))
        else:
            if action == 'dismiss':
                messages.success(request, 'باشه؛ این پیشنهاد دیگر نمایش داده نمی‌شود.')
            else:
                messages.success(request, 'تنظیم نمایش مکان عمومی ذخیره شد.')
        return redirect(_safe_next(request, 'seller_store'))
    # No store yet (the create-store pop-up): keep the choice for creation.
    label_clean = normalize_digits(label or '').strip()
    if len(label_clean) > 30:
        messages.error(request, 'برچسب مکان عمومی حداکثر ۳۰ نویسه است.')
        return redirect(_safe_next(request, 'seller_store'))
    if show and not label_clean:
        messages.error(request, 'برای نمایش عمومی، یک برچسب کوتاه مثل «اتاق ۲۰۵» بنویس.')
        return redirect(_safe_next(request, 'seller_store'))
    request.session['room_consent_pending'] = {
        'show': bool(show), 'label': label_clean,
    }
    write_audit(
        request.user.id, 'store.room_consent_pending', target_type='user',
        target_id=request.user.id,
        after_state={'show_public_room': bool(show), 'public_room_label': label_clean},
        ip=get_client_ip(request),
    )
    if action == 'dismiss':
        messages.success(request, 'باشه؛ این پیشنهاد دیگر نمایش داده نمی‌شود.')
    return redirect(_safe_next(request, 'seller_store'))


def _deleted_store_redirect(request, store):
    if store.status == 'deleted':
        messages.error(
            request,
            'این فروشگاه حذف شده و فقط خواندنی است؛ امکان افزودن یا ویرایش محصول نیست.',
        )
        return redirect('seller_products')
    return None


def _safe_next(request, default_name):
    from django.urls import reverse
    from django.utils.http import url_has_allowed_host_and_scheme

    next_url = (request.POST.get('next') or '').strip()
    if (
        next_url.startswith('/')
        and not next_url.startswith('//')
        and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()})
    ):
        return next_url
    return reverse(default_name)


@role_required('seller')
@csrf_protect
def seller_products(request):
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = get_object_or_404(Store, seller_id=request.user.id)
    products = list(
        Product.objects.filter(store_id=store.id).select_related('store').order_by('-id')
    )
    products = decorate_product_list(products)
    return render(request, 'catalog/seller_products.html', {'store': store, 'products': products})


@role_required('seller')
@csrf_protect
def seller_product_create(request):
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = get_object_or_404(Store, seller_id=request.user.id)
    blocked = _deleted_store_redirect(request, store)
    if blocked is not None:
        return blocked
    once_token = form_tokens.new_token()
    if request.method == 'POST':
        once_token = request.POST.get('once_token', '')
        if form_tokens.is_replayed(request, once_token):
            return redirect('seller_products')
        form = ProductForm(request.POST)
        if form.is_valid():
            prepared = []
            uploads = request.FILES.getlist('image')
            if uploads:
                try:
                    prepared = _prepare_product_images(uploads, MAX_PRODUCT_IMAGES)
                except ImageValidationError as e:
                    form.add_error(None, str(e))
            if form.is_valid():
                try:
                    product = create_product(
                        request.user, store,
                        name=form.cleaned_data['name'],
                        category_id=int(form.cleaned_data['category']),
                        description=form.cleaned_data.get('description', ''),
                        price=form.cleaned_data['price'],
                        unit=form.cleaned_data.get('unit', ''),
                        badge=form.cleaned_data.get('badge', ''),
                        stock_on_hand=form.cleaned_data['stock_on_hand'],
                        is_active=form.cleaned_data.get('is_active', False),
                        ip=get_client_ip(request),
                    )
                except ServiceError as e:
                    form.add_error(None, str(e))
                else:
                    for slot, (payload, fname) in enumerate(prepared, start=1):
                        saved = save_private_image(payload, fname)
                        ProductImage.objects.create(
                            product_id=product.id, file_path=saved, sort_order=slot
                        )
                        write_audit(
                            request.user.id, 'product_image.uploaded',
                            target_type='product', target_id=product.id,
                            after_state={'slot': slot}, ip=get_client_ip(request),
                        )
                    form_tokens.remember(request, once_token)
                    messages.success(request, 'محصول ذخیره شد.')
                    return redirect('seller_products')
    else:
        form = ProductForm()
    return render(request, 'catalog/seller_product_form.html', {
        'form': form, 'store': store, 'mode': 'create',
        'once_token': once_token or form_tokens.new_token(),
        'max_images': MAX_PRODUCT_IMAGES,
    })


@role_required('seller')
@csrf_protect
def seller_product_edit(request, product_id):
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = get_object_or_404(Store, seller_id=request.user.id)
    blocked = _deleted_store_redirect(request, store)
    if blocked is not None:
        return blocked
    product = get_object_or_404(Product.objects.select_related('store'), id=product_id, store_id=store.id)
    images = list(ProductImage.objects.filter(product_id=product.id).order_by('sort_order'))
    once_token = form_tokens.new_token()
    if request.method == 'POST':
        once_token = request.POST.get('once_token', '')
        if form_tokens.is_replayed(request, once_token):
            return redirect('seller_products')
        form = ProductForm(request.POST)
        if form.is_valid():
            try:
                update_product(
                    request.user, product,
                    name=form.cleaned_data['name'],
                    category_id=int(form.cleaned_data['category']),
                    description=form.cleaned_data.get('description', ''),
                    price=form.cleaned_data['price'],
                    unit=form.cleaned_data.get('unit', ''),
                    badge=form.cleaned_data.get('badge', ''),
                    stock_on_hand=form.cleaned_data['stock_on_hand'],
                    is_active=form.cleaned_data.get('is_active', False),
                    ip=get_client_ip(request),
                )
                form_tokens.remember(request, once_token)
                return redirect('seller_products')
            except ServiceError as e:
                form.add_error(None, str(e))
    else:
        form = ProductForm(initial={
            'name': product.name, 'category': str(product.category_id), 'description': product.description,
            'price': str(product.price), 'unit': product.unit, 'badge': product.badge,
            'stock_on_hand': str(product.stock_on_hand), 'is_active': product.is_active,
        })
    return render(request, 'catalog/seller_product_form.html', {
        'form': form, 'store': store, 'product': product, 'images': images, 'mode': 'edit',
        'once_token': once_token or form_tokens.new_token(),
        'image_once_token': form_tokens.new_token(),
        'max_images': MAX_PRODUCT_IMAGES,
    })


def _prepare_product_images(uploads, remaining):
    """Validate every image first so a bad file saves none of the batch."""
    if remaining <= 0 or len(uploads) > remaining:
        raise ImageValidationError(f'حداکثر {MAX_PRODUCT_IMAGES} تصویر مجاز است.')
    prepared = []
    for upload in uploads:
        payload, fname = validate_and_reencode(upload)
        prepared.append((payload, fname))
    return prepared


@role_required('seller')
@csrf_protect
@require_POST
def seller_product_image_upload(request, product_id):
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = get_object_or_404(Store, seller_id=request.user.id)
    blocked = _deleted_store_redirect(request, store)
    if blocked is not None:
        return blocked
    product = get_object_or_404(Product, id=product_id, store_id=store.id)
    image_once_token = request.POST.get('image_once_token', '')
    if form_tokens.is_replayed(request, image_once_token):
        return redirect('seller_product_edit', product_id=product.id)
    existing_images = list(ProductImage.objects.filter(product_id=product.id).order_by('sort_order'))
    edit_context = {
        'form': ProductForm(initial={'name': product.name, 'category': str(product.category_id), 'description': product.description, 'price': str(product.price), 'unit': product.unit, 'badge': product.badge, 'stock_on_hand': str(product.stock_on_hand), 'is_active': product.is_active}),
        'store': store, 'product': product, 'images': existing_images,
        'mode': 'edit', 'once_token': form_tokens.new_token(),
        'image_once_token': image_once_token or form_tokens.new_token(),
        'max_images': MAX_PRODUCT_IMAGES,
    }
    remaining = MAX_PRODUCT_IMAGES - len(existing_images)
    uploads = request.FILES.getlist('image')
    if remaining <= 0:
        edit_context['image_error'] = f'حداکثر {MAX_PRODUCT_IMAGES} تصویر مجاز است.'
        return render(request, 'catalog/seller_product_form.html', edit_context)
    if not uploads:
        edit_context['image_error'] = 'تصویری انتخاب نشده است.'
        return render(request, 'catalog/seller_product_form.html', edit_context)
    try:
        prepared = _prepare_product_images(uploads, remaining)
    except ImageValidationError as e:
        edit_context['image_error'] = str(e)
        return render(request, 'catalog/seller_product_form.html', edit_context)
    used = {img.sort_order for img in existing_images}
    free_slots = [i for i in range(1, MAX_PRODUCT_IMAGES + 1) if i not in used]
    for (payload, fname), slot in zip(prepared, free_slots, strict=False):
        saved = save_private_image(payload, fname)
        ProductImage.objects.create(product_id=product.id, file_path=saved, sort_order=slot)
        write_audit(request.user.id, 'product_image.uploaded', target_type='product', target_id=product.id, after_state={'slot': slot}, ip=get_client_ip(request))
    form_tokens.remember(request, image_once_token)
    return redirect('seller_product_edit', product_id=product.id)


@role_required('seller')
@csrf_protect
@require_POST
def seller_product_image_delete(request, product_id, image_id):
    """Delete one of the seller's product images and close the slot gap."""
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = get_object_or_404(Store, seller_id=request.user.id)
    blocked = _deleted_store_redirect(request, store)
    if blocked is not None:
        return blocked
    product = get_object_or_404(Product, id=product_id, store_id=store.id)
    image = get_object_or_404(ProductImage, id=image_id, product_id=product.id)
    old_order = image.sort_order
    with transaction.atomic():
        image.delete()
        remaining = list(
            ProductImage.objects.filter(product_id=product.id).order_by('sort_order', 'id')
        )
        for new_order, img in enumerate(remaining, start=1):
            if img.sort_order != new_order:
                img.sort_order = new_order
                img.save(update_fields=['sort_order'])
    write_audit(
        request.user.id, 'product_image.deleted', target_type='product',
        target_id=product.id, before_state={'sort_order': old_order},
        ip=get_client_ip(request),
    )
    messages.success(request, 'تصویر حذف شد.')
    return redirect('seller_product_edit', product_id=product.id)


@role_required('seller')
@csrf_protect
@require_POST
def seller_product_image_move(request, product_id, image_id, direction):
    """Move an image one step earlier/later; the first image is the cover."""
    if direction not in ('up', 'down'):
        raise Http404()
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = get_object_or_404(Store, seller_id=request.user.id)
    blocked = _deleted_store_redirect(request, store)
    if blocked is not None:
        return blocked
    product = get_object_or_404(Product, id=product_id, store_id=store.id)
    image = get_object_or_404(ProductImage, id=image_id, product_id=product.id)
    with transaction.atomic():
        images = list(
            ProductImage.objects.select_for_update()
            .filter(product_id=product.id).order_by('sort_order', 'id')
        )
        index = next((i for i, img in enumerate(images) if img.id == image.id), None)
        if index is None:
            raise Http404()
        target = index - 1 if direction == 'up' else index + 1
        if not (0 <= target < len(images)):
            return redirect('seller_product_edit', product_id=product.id)
        paths = [img.file_path for img in images]
        paths[index], paths[target] = paths[target], paths[index]
        # Swap via delete + recreate inside one transaction: this keeps IDs
        # stable-enough while respecting the immediate UNIQUE(product, sort).
        ProductImage.objects.filter(product_id=product.id).delete()
        for order, path in enumerate(paths, start=1):
            ProductImage.objects.create(
                product_id=product.id, file_path=path, sort_order=order
            )
    write_audit(
        request.user.id, 'product_image.reordered', target_type='product',
        target_id=product.id, after_state={'direction': direction},
        ip=get_client_ip(request),
    )
    messages.success(request, 'ترتیب تصاویر به‌روزرسانی شد.')
    return redirect('seller_product_edit', product_id=product.id)


def serve_product_image(request, image_id):
    img = get_object_or_404(ProductImage.objects.select_related('product', 'product__store'), id=image_id)
    product = img.product
    store = product.store
    public_ok = product.is_active and store.status == 'active'
    if not public_ok:
        if not request.user.is_authenticated:
            raise Http404()
        uid = request.user.id
        if not (has_role(uid, 'admin') or str(store.seller_id) == str(uid)):
            raise Http404()
    root = Path(settings.PRIVATE_UPLOADS_ROOT)
    # file_path stored as basename
    safe = Path(img.file_path).name
    full = root / safe
    if not full.exists():
        # Demo-seeded products use committed static cards instead of uploads.
        if is_demo_image_filename(safe):
            full = Path(settings.BASE_DIR) / 'static' / DEMO_IMAGE_DIR / safe
        if not full.exists():
            raise Http404()
    ctype, _ = mimetypes.guess_type(str(full))
    return FileResponse(open(full, 'rb'), content_type=ctype or 'application/octet-stream')
