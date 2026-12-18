"""Mock-only pages: Dev Inbox and Demo Controls (PRD 12.3/12.5, AC-12)."""
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from accounts.mixins import get_user_roles
from core import demo_controls, demo_reset
from core.audit import write_audit


def dev_inbox(request):
    if getattr(settings, 'PAYMENT_MODE', 'mock') != 'mock':
        raise Http404()
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute('SELECT id, phone, code, created_at FROM demo.dev_inbox ORDER BY id DESC LIMIT 20')
        rows = cur.fetchall()
    return render(request, 'dev/inbox.html', {'rows': rows})


def _is_mock():
    return str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock'


def demo_admin_required(view_func):
    """404 unless mock mode AND an authenticated user with the admin role.

    Demo Controls must look non-existent to every non-admin (including
    anonymous) and in live mode; no query parameter, cookie or header can
    change the payment mode.
    """
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not _is_mock():
            raise Http404()
        if not request.user.is_authenticated:
            raise Http404()
        if 'admin' not in get_user_roles(request.user.id):
            write_audit(request.user.id, 'security.role_mismatch')
            raise Http404()
        return view_func(request, *args, **kwargs)
    return _wrapped


def _client_ip(request):
    return request.META.get('REMOTE_ADDR') or None


@demo_admin_required
@require_http_methods(['GET'])
def demo_controls_view(request):
    return render(request, 'demo/controls.html', {
        'state': demo_controls.controls_state(),
        'scenarios': demo_controls.SCENARIO_CHOICES,
        'refund_modes': demo_controls.REFUND_MODE_CHOICES,
        'timer_fields': demo_controls.TIMER_FIELDS,
    })


@demo_admin_required
@require_http_methods(['POST'])
def set_scenario_view(request):
    try:
        old, new = demo_controls.set_default_scenario(
            request.user.id, request.POST.get('scenario', ''), ip=_client_ip(request)
        )
    except ValueError as exc:
        messages.error(request, f'سناریوی پیش‌فرض نامعتبر است: {exc}')
    else:
        if old == new:
            messages.info(request, f'سناریوی پیش‌فرض بدون تغییر است ({new}).')
        else:
            messages.success(request, f'سناریوی پیش‌فرض از {old} به {new} تغییر کرد.')
    return redirect('demo_controls')


@demo_admin_required
@require_http_methods(['POST'])
def set_refund_mode_view(request):
    try:
        old, new = demo_controls.set_refund_mode(
            request.user.id, request.POST.get('mode', ''), ip=_client_ip(request)
        )
    except ValueError as exc:
        messages.error(request, f'حالت بازپرداخت نامعتبر است: {exc}')
    else:
        if old == new:
            messages.info(request, f'حالت بازپرداخت بدون تغییر است ({new}).')
        else:
            messages.success(request, f'حالت بازپرداخت از {old} به {new} تغییر کرد.')
    return redirect('demo_controls')


@demo_admin_required
@require_http_methods(['POST'])
def set_timers_view(request):
    values = {
        form_key: request.POST.get(form_key, '')
        for form_key, _demo_key, _env_name, _label in demo_controls.TIMER_FIELDS
    }
    try:
        old, new = demo_controls.set_timer_overrides(
            request.user.id, values, ip=_client_ip(request)
        )
    except ValueError as exc:
        messages.error(request, f'مقدار تایمر نامعتبر است: {exc}')
    else:
        if old == new:
            messages.info(request, 'تایمرها بدون تغییر ماندند.')
        else:
            messages.success(request, 'تایمرهای نمایش ذخیره شدند.')
    return redirect('demo_controls')


@demo_admin_required
@require_http_methods(['POST'])
def run_jobs_view(request):
    results = demo_controls.run_jobs_now(request.user.id, ip=_client_ip(request))
    for result in results:
        line = demo_controls.format_job_result(result)
        if result.get('ok'):
            messages.success(request, line)
        else:
            messages.error(request, line)
    return redirect('demo_controls')


@demo_admin_required
@require_http_methods(['POST'])
def forged_callback_view(request):
    result = demo_controls.send_forged_callback(
        request.user.id, host=request.get_host(), ip=_client_ip(request)
    )
    if result['rejected'] and result['security_event_written']:
        messages.success(
            request,
            f"کالبک جعلی ارسال شد و فروشگاه آن را رد کرد (کد {result['status_code']}). "
            'رویداد امنیتی security.forged_callback ثبت شد.',
        )
    else:
        messages.error(
            request,
            'کالبک جعلی به‌درستی رد یا ثبت نشد؛ وضعیت را در تاریخچهٔ حسابرسی بررسی کنید.',
        )
    return redirect('demo_controls')


@demo_admin_required
@require_http_methods(['POST'])
def reset_demo_view(request):
    actor_phone = request.user.phone
    try:
        summary = demo_reset.reset_demo_data(
            request.user,
            confirmation=request.POST.get('confirmation', ''),
            reason=request.POST.get('reason', ''),
            ip=_client_ip(request),
        )
    except demo_reset.ResetRefused as exc:
        messages.error(request, f'بازنشانی انجام نشد: {exc}')
        return redirect('demo_controls')

    # The reset recreated every account, so the current session's old user id
    # no longer exists. Re-authenticate this same admin phone against the newly
    # seeded account; if it is not one of the seeded admins, clear the session.
    from core.models import User

    seeded_actor = (
        User.objects.filter(phone=actor_phone).first()
        if actor_phone else None
    )
    if seeded_actor is not None:
        login(request, seeded_actor, backend='accounts.backends.PhoneBackend')
    else:
        logout(request)
    messages.success(
        request,
        'داده‌های نمایشی بازنشانی و دوباره seed شدند. '
        f"تعداد کاربران: {summary['after_counts'].get('app_user', 0)}",
    )
    return redirect('demo_controls')
