import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.db import connection, transaction
from django.db.models import Q
from django.http import Http404, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from accounts.forms import (
    ChangePasswordForm,
    DisplayNameForm,
    LoginForm,
    OtpForm,
    PhoneForm,
    SetPasswordForm,
    SignupForm,
    TelegramIdForm,
)
from accounts.mixins import (
    get_client_ip,
    get_user_roles,
    revoke_other_sessions,
    revoke_user_sessions,
)
from accounts.otp import _rate_key_ip, _rate_key_phone, create_otp, verify_otp_code
from accounts.password_reset import (
    consume_reset_token,
    find_valid_reset,
    issue_reset_token,
)
from accounts.permissions import role_required
from core.audit import write_audit
from core.models import User
from core.ratelimit import rate_limit_hit

logger = logging.getLogger(__name__)

MSG_INVALID_LOGIN = 'شماره موبایل یا رمز عبور نادرست است.'
MSG_SIGNUP_NEUTRAL = (
    'اگر این شماره قبلاً ثبت نشده باشد، حساب خریدار ساخته شد. '
    'اکنون می‌توانید وارد شوید.'
)
MSG_RATE_LIMITED = 'تعداد تلاش‌ها بیش از حد مجاز است؛ کمی بعد دوباره امتحان کنید.'


def _is_mock_mode():
    return str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock'


def _safe_next(request, next_url):
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return '/'


class RequestOtpView(View):
    """Optional mock-mode phone verification for a signed-in account."""

    @method_decorator(csrf_protect)
    def post(self, request):
        if not _is_mock_mode():
            raise Http404()
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse('login'))
        form = PhoneForm(request.POST)
        if form.is_valid():
            phone = form.cleaned_data['phone']
            if phone != request.user.phone:
                form.add_error('phone', 'فقط شماره موبایل حساب خودتان را می‌توانید تأیید کنید.')
            else:
                try:
                    create_otp(phone, ip=get_client_ip(request))
                except ValueError as exc:
                    if str(exc) == 'rate_limited':
                        form.add_error(None, MSG_RATE_LIMITED)
                    else:
                        form.add_error(None, 'لطفاً یک دقیقه صبر کنید و دوباره تلاش کنید.')
                except Exception as exc:  # noqa: BLE001
                    logger.info(
                        'otp_request_not_created phone=%s error_type=%s',
                        phone[-4:],
                        type(exc).__name__,
                    )
                    form.add_error(None, 'ارسال کد در این لحظه ممکن نشد؛ دوباره تلاش کنید.')
                else:
                    return render(
                        request,
                        'accounts/request_otp.html',
                        {'form': form, 'sent': True, 'mock_mode': True, 'phone': phone},
                        status=200,
                    )
        return render(
            request,
            'accounts/request_otp.html',
            {'form': form, 'mock_mode': True},
            status=200,
        )

    def get(self, request):
        if not _is_mock_mode():
            raise Http404()
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse('login'))
        form = PhoneForm(initial={'phone': request.user.phone})
        return render(
            request,
            'accounts/request_otp.html',
            {'form': form, 'mock_mode': True},
        )


class VerifyOtpView(View):
    """Verify a mock-mode OTP for the signed-in user's own phone number."""

    @method_decorator(csrf_protect)
    def post(self, request):
        if not _is_mock_mode():
            raise Http404()
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse('login'))
        form = OtpForm(request.POST)
        phone = (request.POST.get('phone') or '').strip()
        if not form.is_valid():
            return render(
                request,
                'accounts/verify_otp.html',
                {'form': form, 'phone': phone, 'error': 'کد نامعتبر است'},
                status=200,
            )
        normalized = form.cleaned_data['phone']
        if normalized != request.user.phone:
            return render(
                request,
                'accounts/verify_otp.html',
                {'form': form, 'phone': phone, 'error': 'کد نامعتبر است'},
                status=200,
            )
        ok = verify_otp_code(normalized, form.cleaned_data['code'], ip=get_client_ip(request))
        if not ok:
            return render(
                request,
                'accounts/verify_otp.html',
                {'form': form, 'phone': phone, 'error': 'کد نامعتبر است'},
                status=200,
            )
        write_audit(
            request.user.id,
            'phone_verified',
            target_type='user',
            target_id=request.user.id,
            ip=get_client_ip(request),
        )
        messages.success(request, 'شماره موبایل شما تأیید شد.')
        return redirect('account_profile')

    def get(self, request):
        if not _is_mock_mode():
            raise Http404()
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse('login'))
        phone = request.user.phone
        return render(
            request,
            'accounts/verify_otp.html',
            {'phone': phone, 'mock_mode': True, 'form': OtpForm()},
        )


@csrf_protect
def signup_view(request):
    if request.method == 'POST':
        form = SignupForm(request.POST)
        if form.is_valid():
            phone = form.cleaned_data['phone']
            password = form.cleaned_data['password']
            ip = get_client_ip(request)
            if (
                not rate_limit_hit(_rate_key_ip(ip, 'signup'), max_hits=20, window_minutes=60)
                or not rate_limit_hit(_rate_key_phone(phone, 'signup'), max_hits=5, window_minutes=60)
            ):
                form.add_error(None, MSG_RATE_LIMITED)
                return render(request, 'accounts/signup.html', {'form': form}, status=429)
            # Least-revealing duplicate behaviour: an existing account is never
            # modified and the response is identical to a brand-new sign-up.
            if not User.objects.filter(phone=phone).exists():
                with transaction.atomic():
                    user = User(phone=phone, display_name='', status='active')
                    user.set_password(password)
                    user.save()
                    now = timezone.now()
                    with connection.cursor() as cur:
                        cur.execute(
                            "INSERT INTO user_role (user_id, role, status, created_at) "
                            "VALUES (%s, 'buyer', 'active', %s) "
                            "ON CONFLICT (user_id, role) DO NOTHING",
                            [user.id, now],
                        )
                    write_audit(
                        user.id,
                        'account.signup',
                        target_type='user',
                        target_id=user.id,
                        ip=ip,
                    )
            messages.success(request, MSG_SIGNUP_NEUTRAL)
            return redirect('login')
    else:
        form = SignupForm()
    return render(request, 'accounts/signup.html', {'form': form})


@csrf_protect
def login_view(request):
    next_url = request.POST.get('next') or request.GET.get('next') or ''
    if request.method == 'POST':
        form = LoginForm(request.POST)
        if form.is_valid():
            phone = form.cleaned_data['phone']
            password = form.cleaned_data['password']
            user = authenticate(request, phone=phone, password=password)
            if user is None:
                # Identical error for an unknown phone and a wrong password.
                form.add_error(None, MSG_INVALID_LOGIN)
            else:
                login(request, user)
                return redirect(_safe_next(request, next_url))
    else:
        form = LoginForm()
    return render(
        request,
        'accounts/login.html',
        {'form': form, 'next': next_url, 'demo_mode': _is_mock_mode()},
    )


@login_required
@csrf_protect
def change_password_view(request):
    if request.method == 'POST':
        form = ChangePasswordForm(request.POST, user=request.user)
        if form.is_valid():
            request.user.set_password(form.cleaned_data['new_password'])
            request.user.save(update_fields=['password'])
            # Any outstanding admin-issued reset link stops working too.
            consume_reset_token(None, request.user.id)
            count = revoke_other_sessions(
                request.user.id, keep_session_key=request.session.session_key
            )
            write_audit(
                request.user.id,
                'password_changed',
                target_type='user',
                target_id=request.user.id,
                after_state={'other_sessions_revoked': count},
                ip=get_client_ip(request),
            )
            update_session_auth_hash(request, request.user)
            messages.success(
                request,
                f'رمز عبور تغییر کرد و نشست‌های دیگر بسته شد ({count} نشست).',
            )
            return redirect('account_profile')
    else:
        form = ChangePasswordForm(user=request.user)
    return render(request, 'accounts/change_password.html', {'form': form})


def _seller_profile_context(user):
    from catalog.models import Category, SellerProfile
    from core.models import Product, Store
    from wallet.services import get_payout_details_masked

    profile = SellerProfile.objects.filter(user_id=user.id).first()
    store = Store.objects.filter(seller_id=user.id).first()
    category = None
    if store is not None:
        category = Category.objects.filter(id=store.category_id).first()
    product_count = Product.objects.filter(store_id=store.id).count() if store else 0
    details = get_payout_details_masked(user.id) if profile else {
        'status': 'none',
        'legal_name': '',
        'iban_masked': '',
        'national_id_masked': '',
        'approved_at': None,
    }
    return {
        'seller_profile': profile,
        'store': store,
        'store_category': category,
        'product_count': product_count,
        'payout_details': details,
    }


@login_required
def account_profile(request):
    """The signed-in user's own account page. Never accepts a user id."""
    user = request.user
    form = DisplayNameForm(
        request.POST if request.method == 'POST' and request.POST.get('form_type') != 'telegram' else None,
        initial={'display_name': user.display_name} if request.method != 'POST' or request.POST.get('form_type') == 'telegram' else None,
    )
    telegram_form = TelegramIdForm(
        request.POST if request.method == 'POST' and request.POST.get('form_type') == 'telegram' else None,
        initial={'telegram_id': user.telegram_id} if request.method != 'POST' or request.POST.get('form_type') == 'display_name' else None,
    )
    if request.method == 'POST':
        if request.POST.get('form_type') == 'telegram':
            if telegram_form.is_valid():
                new_value = telegram_form.cleaned_data.get('telegram_id') or ''
                changed = new_value != (user.telegram_id or '')
                if changed:
                    user.telegram_id = new_value
                    user.save(update_fields=['telegram_id'])
                    write_audit(
                        user.id,
                        'profile.telegram_id_updated',
                        target_type='user',
                        target_id=user.id,
                        after_state={'changed': True, 'cleared': new_value == ''},
                        ip=get_client_ip(request),
                    )
                messages.success(
                    request,
                    'شناسهٔ تلگرام ذخیره شد.' if new_value else 'شناسهٔ تلگرام پاک شد.',
                )
                return redirect('account_profile')
        elif form.is_valid():
            user.display_name = (form.cleaned_data.get('display_name') or '').strip()
            user.save(update_fields=['display_name'])
            write_audit(
                user.id,
                'profile.display_name_updated',
                target_type='user',
                target_id=user.id,
                ip=get_client_ip(request),
            )
            messages.success(request, 'نام نمایشی ذخیره شد.')
            return redirect('account_profile')
    else:
        form = DisplayNameForm(initial={'display_name': user.display_name})
        telegram_form = TelegramIdForm(initial={'telegram_id': user.telegram_id})

    from orders.models import Order

    own_orders = list(
        Order.objects.filter(buyer_id=user.id)
        .select_related('store')
        .order_by('-created_at', '-id')[:10]
    )
    roles = get_user_roles(user.id)
    seller_context = _seller_profile_context(user)
    context = {
        'profile_user': user,
        'roles': roles,
        'form': form,
        'telegram_form': telegram_form,
        'own_orders': own_orders,
        'is_seller': 'seller' in roles,
        'show_seller_section': 'seller' in roles or seller_context['seller_profile'] is not None,
        'demo_mode': _is_mock_mode(),
    }
    context.update(seller_context)
    return render(request, 'accounts/profile.html', context)


@login_required
def account_profile_by_id(request, user_id):
    """There is deliberately no way to open another user's profile."""
    if int(user_id) != int(request.user.id):
        raise Http404()
    return redirect('account_profile')


@role_required('admin')
@csrf_protect
def admin_user_detail(request, user_id):
    """Admin-only contact and account detail page; every open is audited."""
    from catalog.models import SellerProfile
    from core.models import Store
    from orders.models import Order

    target = get_object_or_404(User, id=user_id)
    roles = get_user_roles(target.id)
    application = SellerProfile.objects.filter(user_id=target.id).first()
    store = Store.objects.filter(seller_id=target.id).first()
    recent_orders = list(
        Order.objects.filter(Q(buyer_id=target.id) | Q(seller_id=target.id))
        .select_related('store')
        .order_by('-created_at', '-id')[:10]
    )
    write_audit(
        request.user.id,
        'admin.user_contact_viewed',
        target_type='user',
        target_id=target.id,
        after_state={'sections': ['phone', 'telegram_id', 'store_contact']},
        ip=get_client_ip(request),
    )
    return render(request, 'accounts/admin_user_detail.html', {
        'target': target,
        'roles': roles,
        'application': application,
        'store': store,
        'recent_orders': recent_orders,
    })


def logout_view(request):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    user_id = getattr(request.user, 'id', None)
    ip = get_client_ip(request)
    logout(request)
    request.session.flush()
    if user_id is not None:
        try:
            write_audit(user_id, 'logout', target_type='user', target_id=user_id, ip=ip)
        except Exception as exc:  # noqa: BLE001
            logger.error('audit_write_failed action=logout error=%s', exc)
    return redirect('/')


@login_required
@csrf_protect
@require_POST
def logout_all_devices(request):
    """Log the current user out of every device (server-side revocation)."""
    reason = (request.POST.get('reason') or '').strip() or 'user requested logout all devices'
    count = revoke_user_sessions(
        request.user.id,
        reason=reason,
        actor_user_id=request.user.id,
        ip=get_client_ip(request),
    )
    logout(request)
    request.session.flush()
    messages.success(request, f'همهٔ نشست‌ها بسته شد ({count} نشست).')
    return redirect('/')


@role_required('admin')
@csrf_protect
def admin_sessions(request):
    users = User.objects.all().order_by('id')
    return render(request, 'catalog/admin_sessions.html', {'users': users})


@role_required('admin')
@csrf_protect
@require_POST
def admin_issue_password_reset(request, user_id):
    """Issue a one-time, expiring reset link for one user (no SMS needed)."""
    target = get_object_or_404(User, id=user_id)
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        messages.error(request, 'ثبت دلیل برای صدور لینک بازیابی رمز الزامی است.')
        return redirect('admin_sessions')
    token = issue_reset_token(
        target.id, request.user.id, now=timezone.now()
    )
    write_audit(
        request.user.id,
        'password_reset.issued',
        target_type='user',
        target_id=target.id,
        reason=reason,
        ip=get_client_ip(request),
        requires_reason=True,
    )
    reset_path = reverse('password_reset_complete', args=[token])
    reset_url = request.build_absolute_uri(reset_path)
    return render(
        request,
        'accounts/admin_password_reset_issued.html',
        {'target': target, 'reset_url': reset_url},
        status=200,
    )


@csrf_protect
def password_reset_complete(request, token):
    """Set a new password from an admin-issued one-time reset link."""
    found = find_valid_reset(token)
    if found is None:
        return render(
            request,
            'accounts/password_reset_complete.html',
            {'invalid': True, 'error': 'لینک بازیابی نامعتبر یا منقضی شده است.'},
            status=200,
        )
    token_id, user_id = found
    user = User.objects.filter(id=user_id).first()
    if user is None:
        return render(
            request,
            'accounts/password_reset_complete.html',
            {'invalid': True, 'error': 'لینک بازیابی نامعتبر یا منقضی شده است.'},
            status=200,
        )
    if request.method == 'POST':
        form = SetPasswordForm(request.POST, user=user)
        if form.is_valid():
            with transaction.atomic():
                user.set_password(form.cleaned_data['new_password'])
                user.save(update_fields=['password'])
                consume_reset_token(token_id, user.id, now=timezone.now())
                revoke_user_sessions(
                    user.id,
                    reason='password reset completed',
                    actor_user_id=user.id,
                    ip=get_client_ip(request),
                )
                write_audit(
                    user.id,
                    'password_reset.completed',
                    target_type='user',
                    target_id=user.id,
                    ip=get_client_ip(request),
                )
            messages.success(request, 'رمز عبور شما تغییر کرد. اکنون وارد شوید.')
            return redirect('login')
    else:
        form = SetPasswordForm(user=user)
    return render(
        request,
        'accounts/password_reset_complete.html',
        {'form': form, 'invalid': False},
    )


@role_required('admin')
@csrf_protect
@require_POST
def admin_revoke_sessions(request, user_id):
    target = get_object_or_404(User, id=user_id)
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        messages.error(request, 'ثبت دلیل برای خروج اجباری الزامی است.')
        return redirect('admin_sessions')
    count = revoke_user_sessions(
        target.id,
        reason=reason,
        actor_user_id=request.user.id,
        ip=get_client_ip(request),
    )
    messages.success(request, f'{count} نشست کاربر {target.phone} بسته شد.')
    return redirect('admin_sessions')
