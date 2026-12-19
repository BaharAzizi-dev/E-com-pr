import mimetypes
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.db.models import F
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from accounts.mixins import get_client_ip, has_role
from accounts.permissions import role_required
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
    require_approved_seller,
    update_product,
)
from core import form_tokens
from core.audit import write_audit
from core.models import Product, Store
from core.persian import format_toman, normalize_digits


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


# --- browsing ---

def _active_categories_with_products():
    # active categories that have at least one store with an active in-stock product
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT c.id
            FROM category c
            JOIN product p ON p.category_id = c.id
            JOIN store s ON s.id = p.store_id
            WHERE c.is_active = TRUE
              AND p.is_active = TRUE AND s.status = 'active'
              AND p.stock_on_hand > p.stock_reserved
            """
        )
        ids = [r[0] for r in cur.fetchall()]
    if not ids:
        return Category.objects.none()
    return Category.objects.filter(id__in=ids).order_by('sort_order', 'name')


def home(request):
    categories = _active_categories_with_products()
    newest = Product.objects.select_related('store').filter(
        is_active=True, stock_on_hand__gt=F('stock_reserved'), store__status='active',
    ).order_by('-created_at')[:12]
    # filter by active category ids
    active_cat_ids = set(Category.objects.filter(is_active=True).values_list('id', flat=True))
    newest = [p for p in newest if p.store.category_id in active_cat_ids and p.category_id in active_cat_ids]
    for p in newest:
        p.price_toman = format_toman(p.price)
        avail = p.stock_on_hand - p.stock_reserved
        p.stock_label = _stock_label(avail)
    return render(request, 'catalog/home.html', {'categories': categories, 'newest': newest})


def _stock_label(available):
    if available <= 0:
        return 'ناموجود'
    if available < 5:
        return 'محدود'
    return 'موجود'


def category_detail(request, cat_id):
    cat = get_object_or_404(Category, id=cat_id, is_active=True)
    # stores with at least one active in-stock product in this category
    stores = Store.objects.filter(
        status='active', category_id=cat.id,
        product__is_active=True,
        product__stock_on_hand__gt=F('product__stock_reserved'),
        product__category_id=cat.id,
    ).distinct().order_by('name')
    # if category has no such stores, it's effectively empty/hidden in listing; but direct link: show no results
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
            results = list(Product.objects.select_related('store').filter(id__in=pids).order_by('-created_at'))
            for p in results:
                p.price_toman = format_toman(p.price)
                p.stock_label = _stock_label(p.stock_on_hand - p.stock_reserved)
    return render(request, 'catalog/search.html', {'q': q, 'results': results})


def product_detail(request, product_id):
    product = get_object_or_404(Product.objects.select_related('store'), id=product_id)
    # only active products in active stores visible publicly? spec: "active items only" for search/browse; detail: show info; but inactive product shouldn't be public.
    if not product.is_active or product.store.status != 'active':
        # owner/admin can view? treat as not found for others
        if not request.user.is_authenticated:
            raise Http404()
        uid = request.user.id
        if not (has_role(uid, 'admin') or str(product.store.seller_id) == str(uid)):
            raise Http404()
    images = list(ProductImage.objects.filter(product_id=product.id).order_by('sort_order', 'id')[:3])
    available = product.stock_on_hand - product.stock_reserved
    return render(request, 'catalog/product_detail.html', {
        'product': product,
        'images': images,
        'price_toman': format_toman(product.price),
        'stock_label': _stock_label(available),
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
    if request.method == 'POST':
        if store is not None:
            # A double-clicked stale create form must not become a 403: the
            # store already exists, so the second click is a plain redirect.
            return redirect('seller_store')
        form = StoreForm(request.POST)
        if form.is_valid():
            try:
                create_store(
                    request.user,
                    name=form.cleaned_data['name'],
                    description=form.cleaned_data.get('description', ''),
                    category_id=int(form.cleaned_data['category']),
                    delivery_instructions=form.cleaned_data.get('delivery_instructions', ''),
                    delivery_contact=form.cleaned_data.get('delivery_contact', ''),
                    ip=get_client_ip(request),
                )
                return redirect('seller_store')
            except ServiceError as e:
                form.add_error(None, str(e))
    else:
        form = StoreForm()
    return render(request, 'catalog/seller_store.html', {'store': store, 'form': form if store is None else None, 'can_create': store is None})


@role_required('seller')
@csrf_protect
def seller_products(request):
    try:
        require_approved_seller(request.user)
    except ServiceError:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    store = get_object_or_404(Store, seller_id=request.user.id)
    products = Product.objects.filter(store_id=store.id).order_by('-id')
    for p in products:
        p.price_toman = format_toman(p.price)
        p.available = p.stock_on_hand - p.stock_reserved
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
    once_token = form_tokens.new_token()
    if request.method == 'POST':
        once_token = request.POST.get('once_token', '')
        if form_tokens.is_replayed(request, once_token):
            return redirect('seller_products')
        form = ProductForm(request.POST)
        if form.is_valid():
            try:
                create_product(
                    request.user, store,
                    name=form.cleaned_data['name'],
                    category_id=int(form.cleaned_data['category']),
                    description=form.cleaned_data.get('description', ''),
                    price=form.cleaned_data['price'],
                    stock_on_hand=form.cleaned_data['stock_on_hand'],
                    is_active=form.cleaned_data.get('is_active', False),
                    ip=get_client_ip(request),
                )
                form_tokens.remember(request, once_token)
                return redirect('seller_products')
            except ServiceError as e:
                form.add_error(None, str(e))
    else:
        form = ProductForm()
    return render(request, 'catalog/seller_product_form.html', {
        'form': form, 'store': store, 'mode': 'create',
        'once_token': once_token or form_tokens.new_token(),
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
            'price': str(product.price), 'stock_on_hand': str(product.stock_on_hand), 'is_active': product.is_active,
        })
    return render(request, 'catalog/seller_product_form.html', {
        'form': form, 'store': store, 'product': product, 'images': images, 'mode': 'edit',
        'once_token': once_token or form_tokens.new_token(),
        'image_once_token': form_tokens.new_token(),
    })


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
    product = get_object_or_404(Product, id=product_id, store_id=store.id)
    image_once_token = request.POST.get('image_once_token', '')
    if form_tokens.is_replayed(request, image_once_token):
        return redirect('seller_product_edit', product_id=product.id)
    edit_context = {
        'form': ProductForm(initial={'name': product.name, 'category': str(product.category_id), 'description': product.description, 'price': str(product.price), 'stock_on_hand': str(product.stock_on_hand), 'is_active': product.is_active}),
        'store': store, 'product': product, 'images': list(ProductImage.objects.filter(product_id=product.id).order_by('sort_order')),
        'mode': 'edit', 'once_token': form_tokens.new_token(),
        'image_once_token': image_once_token or form_tokens.new_token(),
    }
    if ProductImage.objects.filter(product_id=product.id).count() >= 3:
        edit_context['image_error'] = 'حداکثر ۳ تصویر مجاز است.'
        return render(request, 'catalog/seller_product_form.html', edit_context)
    upload = request.FILES.get('image')
    try:
        payload, fname = validate_and_reencode(upload)
        saved = save_private_image(payload, fname)
    except ImageValidationError as e:
        edit_context['image_error'] = str(e)
        return render(request, 'catalog/seller_product_form.html', edit_context)
    # next sort order
    used = set(ProductImage.objects.filter(product_id=product.id).values_list('sort_order', flat=True))
    slot = next((i for i in range(1, 4) if i not in used), None)
    if slot is None:
        # shouldn't happen due to count check
        return redirect('seller_product_edit', product_id=product.id)
    ProductImage.objects.create(product_id=product.id, file_path=saved, sort_order=slot)
    write_audit(request.user.id, 'product_image.uploaded', target_type='product', target_id=product.id, after_state={'slot': slot}, ip=get_client_ip(request))
    form_tokens.remember(request, image_once_token)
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
        raise Http404()
    ctype, _ = mimetypes.guess_type(str(full))
    return FileResponse(open(full, 'rb'), content_type=ctype or 'application/octet-stream')
