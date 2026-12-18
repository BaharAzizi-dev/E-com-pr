"""Seller wallet and admin payout pages (F-15, PRD 5.5, T-21/T-22/T-28).

Every seller page derives the seller id from ``request.user.id``; the service
layer also refuses any query without an explicit ``seller_id`` (SEC-12). Admin
pages are gated by ``role_required('admin')``, which returns 404 for other
roles like the rest of the project.
"""
from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse, HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_protect

from accounts.mixins import get_client_ip
from accounts.permissions import role_required
from catalog.models import SellerProfile
from core.settings_reader import get_system_setting
from wallet.crypto import encryption_key_status
from wallet.services import (
    DETAILS_PENDING,
    DETAILS_STATUS_LABELS,
    PAYOUT_STATUS_LABELS,
    WalletError,
    admin_approve_payout_details,
    get_payout_details_masked,
    get_wallet,
    list_payouts_for_admin,
    mark_payout_failed,
    mark_payout_paid,
    open_payout_request,
    pending_details_for_admin,
    reject_payout,
    request_payout,
    seller_orders,
    seller_payout_requests,
    seller_wallet_transactions,
    submit_payout_details,
)

ORDER_STATUS_LABELS = {
    'pending_payment': 'در انتظار پرداخت',
    'awaiting_seller': 'در انتظار پذیرش فروشنده',
    'accepted': 'پذیرفته‌شده',
    'ready_for_handover': 'آماده تحویل',
    'completed': 'تکمیل‌شده',
    'cancelled': 'لغوشده',
    'rejected': 'ردشده',
    'disputed': 'در حال بررسی اختلاف',
}
PAYMENT_STATUS_LABELS = {
    'none': 'بدون پرداخت',
    'initiated': 'آغازشده',
    'verifying': 'در حال تأیید',
    'paid': 'پرداخت‌شده',
    'failed': 'ناموفق',
    'unknown': 'در حال بررسی',
    'refund_pending': 'در انتظار بازگشت وجه',
    'refunded': 'بازگشت وجه انجام شد',
    'refund_failed': 'بازگشت وجه ناموفق',
}


def _plain_error(message):
    return HttpResponse(
        message, status=400, content_type='text/plain; charset=utf-8'
    )


def _seller_wallet_context(user_id):
    wallet = get_wallet(user_id)
    details = get_payout_details_masked(user_id)
    details['status_label'] = DETAILS_STATUS_LABELS.get(
        details['status'], details['status']
    )
    orders = list(seller_orders(user_id))
    for order in orders:
        # PRV-04: seller reports carry only the buyer's public display name,
        # never their phone, room or delivery contact.
        order.buyer_display_name = order.buyer.display_name or '—'
        order.order_status_label = ORDER_STATUS_LABELS.get(
            order.order_status, order.order_status
        )
        order.payment_status_label = PAYMENT_STATUS_LABELS.get(
            order.payment_status, order.payment_status
        )
    payouts = list(seller_payout_requests(user_id))
    for payout in payouts:
        payout.status_label = PAYOUT_STATUS_LABELS.get(
            payout.status, payout.status
        )
    transactions = list(seller_wallet_transactions(user_id))
    open_payout = open_payout_request(user_id)
    if open_payout is not None:
        open_payout.status_label = PAYOUT_STATUS_LABELS.get(
            open_payout.status, open_payout.status
        )
    return {
        'wallet': wallet,
        'details': details,
        'orders': orders,
        'payouts': payouts,
        'transactions': transactions,
        'minimum_payout': int(
            get_system_setting('min_payout_amount', 500000) or 0
        ),
        'open_payout': open_payout,
        'payout_key_problem': encryption_key_status() != 'ok',
    }


@role_required('seller')
def seller_wallet(request):
    """Seller wallet page: balances, per-order commission/net, payouts, entries."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    return render(
        request,
        'wallet/seller_wallet.html',
        _seller_wallet_context(request.user.id),
    )


@role_required('seller')
@csrf_protect
def wallet_payout_details(request):
    """Submit or change the encrypted identity/IBAN payout details."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    try:
        submit_payout_details(
            request.user,
            legal_name=request.POST.get('legal_name', ''),
            national_id=request.POST.get('national_id', ''),
            iban=request.POST.get('iban', ''),
            ip=get_client_ip(request),
        )
    except WalletError as exc:
        messages.error(request, str(exc))
        return redirect('seller_wallet')
    messages.success(
        request,
        'اطلاعات پرداخت ثبت شد و پس از تأیید مدیر برای درخواست پرداخت فعال می‌شود.',
    )
    return redirect('seller_wallet')


@role_required('seller')
@csrf_protect
def wallet_request_payout(request):
    """Create a payout request; X moves available -> payout hold atomically."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    try:
        request_payout(
            request.user,
            amount=request.POST.get('amount', ''),
            ip=get_client_ip(request),
        )
    except WalletError as exc:
        messages.error(request, str(exc))
        return redirect('seller_wallet')
    messages.success(request, 'درخواست پرداخت ثبت شد و مبلغ به حساب امانی پرداخت منتقل شد.')
    return redirect('seller_wallet')


def _admin_payout_context(user_id):
    payouts = list_payouts_for_admin(user_id)
    profiles = {
        profile.user_id: profile
        for profile in SellerProfile.objects.select_related('user').all()
    }
    for payout in payouts:
        profile = profiles.get(payout.seller_id)
        payout.seller = profile.user if profile else None
        payout.store_name = profile.store_name if profile else ''
        payout.approval_status = (
            profile.payout_details_status if profile else 'none'
        )
        payout.approval_label = DETAILS_STATUS_LABELS.get(
            payout.approval_status, payout.approval_status
        )
        payout.status_label = PAYOUT_STATUS_LABELS.get(
            payout.status, payout.status
        )
        payout.wallet = get_wallet(payout.seller_id)
        payout.details = get_payout_details_masked(payout.seller_id)
    detail_profiles = pending_details_for_admin(user_id)
    for profile in detail_profiles:
        profile.details = get_payout_details_masked(profile.user_id)
        profile.status_label = DETAILS_STATUS_LABELS.get(
            profile.payout_details_status, profile.payout_details_status
        )
    return {
        'payouts': payouts,
        'detail_profiles': detail_profiles,
        'pending_details': [
            p for p in detail_profiles
            if p.payout_details_status == DETAILS_PENDING
        ],
        'is_mock': str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock',
        'minimum_payout': int(
            get_system_setting('min_payout_amount', 500000) or 0
        ),
        'payout_key_problem': encryption_key_status() != 'ok',
    }


@role_required('admin')
def admin_payouts(request):
    """Payout queue with seller, amount, approval state and wallet totals."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    return render(
        request,
        'wallet/admin_payouts.html',
        _admin_payout_context(request.user.id),
    )


@role_required('admin')
@csrf_protect
def admin_payout_details_approve(request, seller_id):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        return _plain_error('وارد کردن دلیل تأیید اطلاعات پرداخت الزامی است.')
    try:
        admin_approve_payout_details(
            request.user,
            seller_id,
            reason=reason,
            ip=get_client_ip(request),
        )
    except WalletError as exc:
        messages.error(request, str(exc))
        return redirect('admin_payouts')
    messages.success(request, 'اطلاعات هویتی و شماره شبای فروشنده تأیید شد.')
    return redirect('admin_payouts')


@role_required('admin')
@csrf_protect
def admin_payout_mark_paid(request, payout_id):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    try:
        mark_payout_paid(
            request.user,
            payout_id,
            bank_reference=request.POST.get('bank_reference', ''),
            reason=request.POST.get('reason', ''),
            ip=get_client_ip(request),
        )
    except WalletError as exc:
        messages.error(request, str(exc))
        return redirect('admin_payouts')
    messages.success(request, 'پرداخت با موفقیت به‌عنوان پرداخت‌شده ثبت شد.')
    return redirect('admin_payouts')


@role_required('admin')
@csrf_protect
def admin_payout_reject(request, payout_id):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        return _plain_error('وارد کردن دلیل رد درخواست پرداخت الزامی است.')
    try:
        reject_payout(
            request.user,
            payout_id,
            reason=reason,
            ip=get_client_ip(request),
        )
    except WalletError as exc:
        messages.error(request, str(exc))
        return redirect('admin_payouts')
    messages.success(request, 'درخواست پرداخت رد شد و مبلغ به موجودی قابل برداشت برگشت.')
    return redirect('admin_payouts')


@role_required('admin')
@csrf_protect
def admin_payout_mark_failed(request, payout_id):
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        return _plain_error('وارد کردن دلیل برگشت پرداخت از بانک الزامی است.')
    try:
        mark_payout_failed(
            request.user,
            payout_id,
            reason=reason,
            ip=get_client_ip(request),
        )
    except WalletError as exc:
        messages.error(request, str(exc))
        return redirect('admin_payouts')
    messages.success(request, 'برگشت پرداخت از بانک ثبت شد و مبلغ به موجودی قابل برداشت برگشت.')
    return redirect('admin_payouts')
