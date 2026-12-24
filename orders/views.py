"""Checkout pages (F-08, PRD 618): price breakdown, rules summary (BR-41),
delivery note and a pay button that locks after the first click.

The page never computes money: every number comes from ``cart.services`` on
GET and from ``orders.checkout`` on POST (BR-17). The form carries an
idempotency key plus exactly the amounts it displayed — the latter only so
the server can notice a price change (PRD 5.7), never to derive money from.
"""
import uuid

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect

from accounts.mixins import get_client_ip
from accounts.permissions import role_required
from cart.services import cart_summary
from core.alerts import list_security_alerts
from core.models import Store, User
from core.settings_reader import get_system_setting
from orders.checkout import (
    CALLBACK_PATH,
    CheckoutError,
    checkout,
    retry_payment,
)
from orders.models import Order, Payment
from orders.services import (
    OrderTransitionError,
    admin_can_cancel,
    buyer_can_cancel,
    transition_order,
)
from refunds.models import STATUS_FAILED, Refund


def _start_refund_if_pending(request, order, *, actor_user_id=None):
    """Finish a paid cancellation through the refund service when possible.

    A refund is never assumed: the service records only the adapter's answer.
    If the adapter cannot be reached, the order stays at ``refund_pending`` and
    ``poll_refunds`` retries, so no money state is invented here.
    """
    if order.payment_status != 'refund_pending':
        return
    from refunds.services import RefundError, request_refund
    try:
        request_refund(
            order, reason=order.cancel_reason or 'order_cancelled',
            actor_user_id=actor_user_id,
        )
    except RefundError as exc:
        messages.warning(request, f'بازپرداخت در صف بررسی است: {exc}')


def _context(summary, *, idempotency_key, delivery_note='', price_warning=False):
    context = dict(summary)
    context['min_order_amount'] = int(get_system_setting('min_order_amount', 100000) or 0)
    context['idempotency_key'] = idempotency_key
    context['delivery_note'] = delivery_note
    context['price_warning'] = price_warning
    return context


def _redirect_to_session(request, result):
    """Send the buyer to the payment session, or explain why there is none.

    Shared by checkout and retry: both end with "the session already exists"
    when a replay found one but no usable pay URL.
    """
    if result.pay_url:
        return redirect(result.pay_url)
    messages.info(
        request,
        'پرداخت این سفارش قبلاً آغاز شده است؛ اگر به صفحه پرداخت نرسیدید، '
        'دوباره از سبد خرید اقدام کنید.',
    )
    return redirect('checkout')


@role_required('buyer', 'seller')
def checkout_page(request):
    """GET: the checkout form with the current server-side breakdown."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    summary = cart_summary(request.user.id)
    return render(
        request,
        'orders/checkout.html',
        _context(summary, idempotency_key=uuid.uuid4().hex),
    )


@role_required('buyer', 'seller')
@csrf_protect
def checkout_start(request):
    """POST: create the order and start the payment session (PRD 5.3.1)."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    note = request.POST.get('delivery_note', '')
    try:
        result = checkout(
            request.user.id,
            idempotency_key=request.POST.get('idempotency_key', ''),
            callback_url=request.build_absolute_uri(CALLBACK_PATH),
            delivery_note=note,
            displayed_subtotal=request.POST.get('displayed_subtotal'),
            displayed_amount=request.POST.get('displayed_amount'),
        )
    except CheckoutError as exc:
        if exc.code == 'price_changed':
            # Show the fresh breakdown plus the warning; the buyer confirms
            # again with the new numbers (PRD 5.7).
            summary = cart_summary(request.user.id)
            return render(
                request,
                'orders/checkout.html',
                _context(
                    summary,
                    idempotency_key=uuid.uuid4().hex,
                    delivery_note=note,
                    price_warning=True,
                ),
            )
        messages.error(request, str(exc))
        return redirect('checkout')
    return _redirect_to_session(request, result)


@role_required('buyer', 'seller')
@csrf_protect
def payment_retry(request, order_id):
    """POST: start a fresh payment session for a declined order.

    PRD 5.3.3 "``failed``; retry allowed until TTL" and US-B05: the result
    page's retry button lands here. The service re-validates everything
    (buyer owns the order, still pending, payment failed, inside the TTL);
    any refusal becomes one clear message on the checkout page.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    try:
        result = retry_payment(
            request.user.id,
            order_id=order_id,
            callback_url=request.build_absolute_uri(CALLBACK_PATH),
        )
    except CheckoutError as exc:
        messages.error(request, str(exc))
        return redirect('checkout')
    return _redirect_to_session(request, result)


# ---------------------------------------------------------------------------
# Fulfilment and timeline (F-11, F-12, PRD 5.2/5.7, AC-06, BR-13/BR-44)
# ---------------------------------------------------------------------------

ORDER_STATUS_LABELS = {
    'pending_payment': 'در انتظار پرداخت',
    'awaiting_seller': 'در انتظار فروشنده',
    'accepted': 'پذیرفته‌شده',
    'ready_for_handover': 'آمادهٔ تحویل',
    'completed': 'تکمیل‌شده',
    'cancelled': 'لغوشده',
    'rejected': 'ردشده',
    'disputed': 'در حال بررسی اختلاف',
}
PAYMENT_STATUS_LABELS = {
    'none': 'بدون پرداخت',
    'initiated': 'آغازشده',
    'verifying': 'در حال تایید',
    'paid': 'پرداخت‌شده',
    'failed': 'ناموفق',
    'unknown': 'در حال بررسی',
    'refund_pending': 'در انتظار بازپرداخت',
    'refunded': 'بازپرداخت‌شده',
    'refund_failed': 'بازپرداخت ناموفق',
}
SETTLEMENT_STATUS_LABELS = {
    'not_applicable': '—',
    'held': 'نگه‌داشته‌شده برای فروشنده',
    'credited': 'واریز به کیف پول فروشنده',
    'withheld': 'نگه‌داشته‌شده (بررسی)',
}
ACTOR_LABELS = {
    'buyer': 'خریدار',
    'seller': 'فروشنده',
    'admin': 'مدیر',
    'system': 'سیستم',
}


ORDER_PROGRESS_STEPS = (
    ('paid', 'پرداخت'),
    ('awaiting_seller', 'در انتظار فروشنده'),
    ('accepted', 'پذیرفته‌شده'),
    ('ready_for_handover', 'آمادهٔ تحویل'),
    ('completed', 'تکمیل‌شده'),
)
ORDER_PROGRESS_INDEX = {
    'pending_payment': 0,
    'awaiting_seller': 1,
    'accepted': 2,
    'ready_for_handover': 3,
    'completed': 4,
}
ORDER_GUIDANCE = {
    ('pending_payment', 'buyer'): (
        'هنوز پرداختی انجام نشده است. اگر مهلت پرداخت تمام نشده، از سبد خرید '
        'دوباره تلاش کنید؛ با پایان مهلت، سفارش خودکار لغو می‌شود.'
    ),
    ('pending_payment', 'seller'): (
        'این سفارش هنوز پرداخت نشده است و برای شما قابل اقدام نیست.'
    ),
    ('awaiting_seller', 'buyer'): (
        'مبلغ پرداخت شده و سفارش در انتظار پذیرش فروشنده است. فروشنده تا پایان '
        'مهلت پذیرش فرصت دارد؛ اگر سفارش را رد کند یا مهلت تمام شود، بازپرداخت '
        'کامل انجام می‌شود و می‌توانید تا قبل از آن سفارش را لغو کنید.'
    ),
    ('awaiting_seller', 'seller'): (
        'این سفارش پرداخت شده و منتظر پذیرش شماست. تا پایان مهلت آن را بپذیرید '
        'یا با ثبت دلیل رد کنید؛ در صورت رد یا پایان مهلت، سفارش لغو و مبلغ به '
        'خریدار بازپرداخت می‌شود.'
    ),
    ('accepted', 'buyer'): (
        'فروشنده سفارش را پذیرفته است. اطلاعات تحویل پایین‌تر آمده؛ برای هماهنگی '
        'با فروشنده تماس بگیرید. لغو مستقیم از این مرحله ممکن نیست.'
    ),
    ('accepted', 'seller'): (
        'سفارش را پذیرفته‌اید. وقتی کالا آمادهٔ تحویل شد، دکمهٔ «آمادهٔ تحویل شد» '
        'را بزنید؛ لغو در این مرحله فقط با ثبت دلیل و بازپرداخت کامل خریدار ممکن است.'
    ),
    ('ready_for_handover', 'buyer'): (
        'سفارش آمادهٔ تحویل است. طبق اطلاعات تحویل کالا را دریافت کنید و بعد از '
        'دریافت، دکمهٔ «سفارش را دریافت کردم» را بزنید.'
    ),
    ('ready_for_handover', 'seller'): (
        'سفارش آمادهٔ تحویل است. کالا را طبق اطلاعات تحویل به خریدار برسانید؛ '
        'خریدار پس از دریافت، تکمیل سفارش را تأیید می‌کند.'
    ),
    ('completed', 'buyer'): (
        'این سفارش تکمیل شده است و نیازی به اقدام دیگری نیست. مبلغ به کیف پول '
        'فروشنده واریز شده است.'
    ),
    ('completed', 'seller'): (
        'این سفارش تکمیل شده و سهم خالص شما به کیف پولتان واریز شده است؛ نیازی '
        'به اقدام دیگری نیست.'
    ),
    ('cancelled', 'buyer'): (
        'این سفارش لغو شده است. اگر مبلغی پرداخت شده بود، بازپرداخت کامل مطابق '
        'وضعیت بازپرداخت پایین انجام می‌شود.'
    ),
    ('rejected', 'buyer'): (
        'فروشنده این سفارش را رد کرده است. مبلغ پرداخت‌شده به‌طور کامل بازپرداخت '
        'می‌شود؛ وضعیت بازپرداخت را پایین‌تر ببینید.'
    ),
    ('disputed', 'buyer'): (
        'این سفارش در حال بررسی مدیر است؛ تا اعلام نتیجه، اقدام دیگری لازم نیست.'
    ),
    ('disputed', 'seller'): (
        'این سفارش در حال بررسی مدیر است؛ تا اعلام نتیجه، اقدام دیگری لازم نیست.'
    ),
}


def _order_progress(order):
    """Return the five buyer-facing fulfilment steps for one order."""
    current = ORDER_PROGRESS_INDEX.get(order.order_status)
    if current is None:
        return []
    steps = []
    for index, (key, label) in enumerate(ORDER_PROGRESS_STEPS):
        if index < current:
            state = 'done'
        elif index == current:
            state = 'current'
        else:
            state = 'upcoming'
        steps.append({'key': key, 'label': label, 'state': state})
    return steps


def _order_guidance(order, viewer):
    return ORDER_GUIDANCE.get(
        (order.order_status, viewer),
        'وضعیت این سفارش را از جدول پایین و تاریخچهٔ وضعیت پیگیری کنید.',
    )


def _order_status_alert(order):
    """Clear wording for cancelled/rejected/refund states (no state changes)."""
    if order.order_status == 'cancelled':
        if order.payment_status == 'refunded':
            return 'این سفارش لغو شد و مبلغ به‌طور کامل بازپرداخت شد.'
        if order.payment_status == 'refund_failed':
            return 'این سفارش لغو شد، اما بازپرداخت ناموفق بود و برای بررسی به مدیر ارجاع شده است.'
        if order.payment_status in ('refund_pending', 'paid'):
            return 'این سفارش لغو شد و بازپرداخت کامل در صف پردازش است.'
        return 'این سفارش لغو شد؛ پرداختی انجام نشده است.'
    if order.order_status == 'rejected':
        if order.payment_status == 'refunded':
            return 'فروشنده سفارش را رد کرد و مبلغ به‌طور کامل بازپرداخت شد.'
        if order.payment_status == 'refund_failed':
            return 'فروشنده سفارش را رد کرد، اما بازپرداخت ناموفق بود و برای بررسی به مدیر ارجاع شده است.'
        if order.payment_status in ('refund_pending', 'paid'):
            return 'فروشنده سفارش را رد کرد و بازپرداخت کامل در صف پردازش است.'
        return 'فروشنده سفارش را رد کرد؛ پرداختی انجام نشده است.'
    if order.order_status == 'disputed':
        return 'این سفارش در حال بررسی مدیر است.'
    if order.payment_status == 'refund_pending':
        return 'بازپرداخت کامل در حال پردازش است و پس از تأیید درگاه ثبت می‌شود.'
    if order.payment_status == 'refund_failed':
        return 'بازپرداخت انجام نشد و برای بررسی به مدیر ارجاع شد؛ وجه هنوز بازنگشته است.'
    if order.payment_status == 'refunded':
        return 'بازپرداخت کامل انجام شد.'
    return ''


def _decorate_order(order, *, now=None):
    """Attach display labels and the SLA/payment countdown to one order."""
    now = now or timezone.now()
    order.order_status_label = ORDER_STATUS_LABELS.get(
        order.order_status, order.order_status
    )
    order.payment_status_label = PAYMENT_STATUS_LABELS.get(
        order.payment_status, order.payment_status
    )
    order.settlement_status_label = SETTLEMENT_STATUS_LABELS.get(
        order.settlement_status, order.settlement_status
    )
    order.sla_remaining_seconds = None
    order.sla_remaining_minutes = None
    if order.order_status == 'awaiting_seller' and order.sla_deadline_at:
        seconds = int((order.sla_deadline_at - now).total_seconds())
        order.sla_remaining_seconds = max(0, seconds)
        order.sla_remaining_minutes = max(0, seconds // 60)
    order.payment_remaining_seconds = None
    order.payment_remaining_minutes = None
    if order.order_status == 'pending_payment' and order.expires_at:
        seconds = int((order.expires_at - now).total_seconds())
        order.payment_remaining_seconds = max(0, seconds)
        order.payment_remaining_minutes = max(0, seconds // 60)
    order.status_alert = _order_status_alert(order)
    return order


def _decorate_history(rows):
    for row in rows:
        row.from_label = ORDER_STATUS_LABELS.get(row.from_status, row.from_status or '—')
        row.to_label = ORDER_STATUS_LABELS.get(row.to_status, row.to_status)
        row.actor_label = ACTOR_LABELS.get(row.actor_type, row.actor_type)
    return rows


def _seller_order_or_404(user_id, order_id):
    order = (
        Order.objects.select_related('store', 'buyer')
        .filter(pk=order_id, seller_id=user_id)
        .first()
    )
    if order is None:
        raise Http404()
    return order


def _buyer_order_or_404(user_id, order_id):
    order = (
        Order.objects.select_related('store', 'buyer')
        .filter(pk=order_id, buyer_id=user_id)
        .first()
    )
    if order is None:
        raise Http404()
    return order


def _conflict(message):
    """BR-12: an illegal transition is a 409 and changes nothing."""
    return HttpResponse(message, status=409, content_type='text/plain; charset=utf-8')


@role_required('seller')
def seller_orders(request):
    """BR-13: only paid orders of this seller's store, with the SLA countdown."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    now = timezone.now()
    orders = list(
        Order.objects.select_related('store', 'buyer')
        .filter(seller_id=request.user.id, payment_status='paid')
        .order_by('-created_at', '-id')
    )
    for order in orders:
        _decorate_order(order, now=now)
        order.progress_steps = _order_progress(order)
        order.guidance = _order_guidance(order, 'seller')
        order.history_rows = _decorate_history(
            list(order.status_history.all())
        )
    return render(request, 'orders/seller_orders.html', {'orders': orders})


@role_required('seller')
def seller_sales_history(request):
    """Seller's own sales history with date/products/amounts/commission/net."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    from wallet.services import seller_orders as wallet_seller_orders

    status = (request.GET.get('status') or '').strip()
    if status not in ORDER_STATUS_LABELS:
        status = ''
    orders_qs = (
        wallet_seller_orders(request.user.id)
        .prefetch_related('items')
        .order_by('-created_at', '-id')
    )
    if status:
        orders_qs = orders_qs.filter(order_status=status)
    paginator = Paginator(orders_qs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))
    for order in page_obj.object_list:
        _decorate_order(order)
        order.buyer_display_name = order.buyer.display_name or '—'
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'orders/seller_sales_history.html', {
        'page_obj': page_obj,
        'paginator': paginator,
        'orders': page_obj.object_list,
        'status_filter': status,
        'status_options': list(ORDER_STATUS_LABELS.items()),
        'querystring': params.urlencode(),
    })


@role_required('seller')
@csrf_protect
def seller_order_action(request, order_id, action):
    """POST-only seller actions: accept, reject (reason mandatory), ready."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    order = _seller_order_or_404(request.user.id, order_id)
    reason = (request.POST.get('reason') or '').strip()
    if action == 'accept':
        to_status, reason = 'accepted', None
    elif action == 'reject':
        if not reason:
            return HttpResponse(
                'برای رد سفارش نوشتن دلیل الزامی است.',
                status=400, content_type='text/plain; charset=utf-8',
            )
        to_status = 'rejected'
    elif action == 'ready':
        to_status, reason = 'ready_for_handover', None
    elif action == 'cancel':
        if not reason:
            return HttpResponse(
                'برای لغو سفارش نوشتن دلیل الزامی است.',
                status=400, content_type='text/plain; charset=utf-8',
            )
        to_status = 'cancelled'
    else:
        raise Http404()
    try:
        order = transition_order(
            order, to_status,
            actor_type='seller', actor_user_id=request.user.id, reason=reason,
        )
    except OrderTransitionError as exc:
        return _conflict(str(exc))
    if action == 'cancel':
        # PRD 7.5: seller cancels after accepting -> full refund. Rejection is
        # picked up by poll_refunds (T-13/T-14) so the Phase 6 contract that a
        # rejected order stops at refund_pending until the refund job runs holds.
        _start_refund_if_pending(request, order, actor_user_id=request.user.id)
    messages.success(request, 'وضعیت سفارش به‌روزرسانی شد.')
    return redirect('seller_orders')


@role_required('buyer', 'seller')
def buyer_orders(request):
    """The buyer's own order list (F-12)."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    now = timezone.now()
    orders = list(
        Order.objects.select_related('store')
        .filter(buyer_id=request.user.id)
        .order_by('-created_at', '-id')
    )
    for order in orders:
        _decorate_order(order, now=now)
    return render(request, 'orders/buyer_orders.html', {'orders': orders})


@role_required('buyer', 'seller')
def buyer_order_detail(request, order_id):
    """One buyer-owned order with its timeline and, from accepted, delivery info."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    order = _buyer_order_or_404(request.user.id, order_id)
    _decorate_order(order)
    history = _decorate_history(list(order.status_history.all()))
    payment = order.payments.order_by('-id').first()
    # PRD 5.7 / BR-44: delivery instructions appear to this order's buyer only
    # from the moment the seller accepts.
    show_delivery = order.order_status in (
        'accepted', 'ready_for_handover', 'completed',
    )
    context = {
        'order': order,
        'items': order.items.select_related('product'),
        'history': history,
        'payment': payment,
        'progress_steps': _order_progress(order),
        'guidance': _order_guidance(order, 'buyer'),
        'payment_status_label': PAYMENT_STATUS_LABELS.get(
            order.payment_status, order.payment_status
        ),
        'settlement_status_label': SETTLEMENT_STATUS_LABELS.get(
            order.settlement_status, order.settlement_status
        ),
        'show_delivery': show_delivery,
        'can_receive': order.order_status == 'ready_for_handover',
        'can_cancel': buyer_can_cancel(order),
        'must_ask_seller': order.order_status == 'accepted',
        'handover_locked': order.order_status == 'ready_for_handover',
        'refund': order.refunds.order_by('-id').first(),
    }
    return render(request, 'orders/buyer_order_detail.html', context)


@role_required('buyer', 'seller')
@csrf_protect
def buyer_order_cancel(request, order_id):
    """PRD 7.5 / T-15: buyer cancels free before payment and in awaiting_seller.

    After ``accepted`` the page only points at the seller's delivery contact;
    the state machine refuses any other stage with 409, so nothing changes and
    the refused attempt is audited.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    order = _buyer_order_or_404(request.user.id, order_id)
    reason = (request.POST.get('reason') or '').strip() or None
    try:
        order = transition_order(
            order, 'cancelled',
            actor_type='buyer', actor_user_id=request.user.id, reason=reason,
        )
    except OrderTransitionError as exc:
        return _conflict(str(exc))
    _start_refund_if_pending(request, order, actor_user_id=request.user.id)
    messages.success(request, 'سفارش لغو شد.')
    return redirect('buyer_order_detail', order_id=order.id)


@role_required('buyer', 'seller')
@csrf_protect
def buyer_order_received(request, order_id):
    """PRD 5.2: the buyer taps Received; only ``ready_for_handover`` may move."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    order = _buyer_order_or_404(request.user.id, order_id)
    try:
        order = transition_order(
            order, 'completed',
            actor_type='buyer', actor_user_id=request.user.id,
            reason='buyer_received',
        )
    except OrderTransitionError as exc:
        return _conflict(str(exc))
    messages.success(request, 'دریافت سفارش تایید شد.')
    return redirect('buyer_order_detail', order_id=order.id)


# ---------------------------------------------------------------------------
# Admin orders and refund_failed queue (PRD 7.5, T-16)
# ---------------------------------------------------------------------------

ADMIN_ORDERS_PER_PAGE = 20
UNKNOWN_PAYMENT_REASON_LABELS = {
    'gateway_error': 'خطای ارتباط با درگاه هنگام تأیید',
    'verify_error': 'پاسخ نامشخص درگاه هنگام تأیید',
    'amount_mismatch': 'عدم تطابق مبلغ پرداخت با سفارش',
    'order_not_accepting': 'پرداخت پس از پایان مهلت سفارش',
}
ADMIN_STATUS_FILTER_LABELS = {
    **ORDER_STATUS_LABELS,
    **{
        key: value
        for key, value in PAYMENT_STATUS_LABELS.items()
        if key not in ORDER_STATUS_LABELS
    },
    **{
        key: value
        for key, value in SETTLEMENT_STATUS_LABELS.items()
        if key not in ORDER_STATUS_LABELS
        and key not in PAYMENT_STATUS_LABELS
        and key != 'not_applicable'
    },
}


def _order_payment_events(order_id):
    """Read-only payment events for one order (raw SQL over payment_event)."""
    with connection.cursor() as cur:
        cur.execute(
            'SELECT pe.id, pe.payment_id, pe.event_type, pe.summary, pe.created_at '
            'FROM payment_event pe JOIN payment p ON p.id = pe.payment_id '
            'WHERE p.order_id = %s ORDER BY pe.created_at, pe.id',
            [order_id],
        )
        rows = cur.fetchall()
    return [
        {
            'id': row[0],
            'payment_id': row[1],
            'event_type': row[2],
            'summary': row[3] or {},
            'created_at': row[4],
        }
        for row in rows
    ]


@role_required('admin')
def admin_orders(request):
    """Admin orders/payments page: three axes, event history, filters, queue."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    now = timezone.now()
    orders_qs = (
        Order.objects.select_related('store', 'buyer')
        .order_by('-created_at', '-id')
    )
    status = (request.GET.get('status') or '').strip()
    if status not in ADMIN_STATUS_FILTER_LABELS:
        status = ''
    if status:
        orders_qs = orders_qs.filter(
            Q(order_status=status)
            | Q(payment_status=status)
            | Q(settlement_status=status)
        )
    seller = (request.GET.get('seller') or '').strip()
    if seller:
        if seller.isdigit():
            orders_qs = orders_qs.filter(seller_id=int(seller))
        else:
            orders_qs = orders_qs.filter(store__name__icontains=seller)

    paginator = Paginator(orders_qs, ADMIN_ORDERS_PER_PAGE)
    page_obj = paginator.get_page(request.GET.get('page'))
    for order in page_obj.object_list:
        _decorate_order(order, now=now)
        order.can_cancel = admin_can_cancel(order)
        order.latest_refund = order.refunds.order_by('-id').first()
        order.history_rows = _decorate_history(
            list(order.status_history.all())
        )
        payment_rows = list(order.payments.order_by('id'))
        for payment in payment_rows:
            payment.status_label = PAYMENT_STATUS_LABELS.get(
                payment.status, payment.status
            )
            payment.last_inquiry_label = PAYMENT_STATUS_LABELS.get(
                payment.last_inquiry_result, payment.last_inquiry_result
            )
        order.payment_rows = payment_rows
        order.payment_events = _order_payment_events(order.id)

    unknown_payments = list(
        Payment.objects.filter(status='unknown')
        .select_related('order', 'order__store', 'order__buyer')
        .order_by('created_at', 'id')
    )
    for payment in unknown_payments:
        payment.status_label = PAYMENT_STATUS_LABELS.get(
            payment.status, payment.status
        )
        payment.order_payment_label = PAYMENT_STATUS_LABELS.get(
            payment.order.payment_status, payment.order.payment_status
        )
        payment.failure_label = UNKNOWN_PAYMENT_REASON_LABELS.get(
            payment.failure_reason, payment.failure_reason or '—'
        )

    store_names = {}
    for seller_id, store_name in (
        Store.objects.order_by('seller_id', 'id').values_list('seller_id', 'name')
    ):
        store_names.setdefault(seller_id, store_name)
    seller_names = dict(
        User.objects.filter(pk__in=store_names.keys())
        .values_list('id', 'display_name')
    )
    seller_options = [
        {
            'id': seller_id,
            'label': f'{seller_names.get(seller_id) or store_name or ("#" + str(seller_id))} — {store_name}',
            'selected': str(seller_id) == seller,
        }
        for seller_id, store_name in store_names.items()
    ]

    params = request.GET.copy()
    params.pop('page', None)
    failed_count = Refund.objects.filter(status=STATUS_FAILED).count()
    return render(
        request,
        'orders/admin_orders.html',
        {
            'orders': page_obj.object_list,
            'page_obj': page_obj,
            'paginator': paginator,
            'querystring': params.urlencode(),
            'status_filter': status,
            'seller_filter': seller,
            'status_options': sorted(ADMIN_STATUS_FILTER_LABELS.items()),
            'seller_options': seller_options,
            'unknown_payments': unknown_payments,
            'failed_count': failed_count,
            'security_alerts': list_security_alerts(),
        },
    )


@role_required('admin')
@csrf_protect
def admin_payment_reconcile(request, payment_id):
    """US-A03: ask the real gateway about one unknown payment (no override)."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    payment = Payment.objects.filter(pk=payment_id).first()
    if payment is None:
        raise Http404()
    before_status = payment.status
    from payments.reconciliation import reconcile_payment

    after = reconcile_payment(
        payment_id,
        actor_user_id=request.user.id,
        ip=get_client_ip(request),
    )
    if after is None:
        raise Http404()
    if before_status not in ('unknown', 'initiated', 'verifying'):
        messages.info(
            request, 'این پرداخت دیگر در صف بررسی نیست و هیچ تغییری اعمال نشد.'
        )
    elif after.status == 'paid':
        messages.success(
            request, 'پرداخت با استعلام از درگاه تأیید و برای سفارش ثبت شد.'
        )
    elif after.status == 'failed':
        messages.warning(
            request,
            'درگاه پرداخت را ناموفق اعلام کرد؛ سفارش تا پایان مهلت قابل '
            'تلاش دوباره است.',
        )
    elif after.last_inquiry_result == 'error':
        messages.warning(request, 'استعلام از درگاه در این لحظه ممکن نشد.')
    elif after.status == 'unknown':
        messages.info(
            request, 'نتیجهٔ استعلام هنوز مشخص نیست؛ پرداخت در صف بررسی ماند.'
        )
    else:
        messages.info(request, 'وضعیت پرداخت پس از استعلام به‌روزرسانی شد.')
    return redirect(reverse('admin_orders') + '#unknown-payments')


@role_required('admin')
@csrf_protect
def admin_order_cancel(request, order_id):
    """PRD 7.5: admin cancels any non-terminal order with a mandatory reason."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    order = Order.objects.select_related('store', 'buyer').filter(pk=order_id).first()
    if order is None:
        raise Http404()
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        return HttpResponse(
            'برای لغو سفارش توسط مدیر نوشتن دلیل الزامی است.',
            status=400, content_type='text/plain; charset=utf-8',
        )
    try:
        order = transition_order(
            order, 'cancelled',
            actor_type='admin', actor_user_id=request.user.id, reason=reason,
        )
    except OrderTransitionError as exc:
        return _conflict(str(exc))
    _start_refund_if_pending(request, order, actor_user_id=request.user.id)
    messages.success(request, 'سفارش توسط مدیر لغو شد.')
    return redirect('admin_orders')


@role_required('admin')
def admin_refund_failed(request):
    """T-16: the queue of failed refunds that never reached ``refunded``."""
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    refunds = list(
        Refund.objects.filter(status=STATUS_FAILED)
        .select_related('order', 'order__buyer', 'order__store')
        .order_by('-updated_at', '-id')
    )
    for refund in refunds:
        refund.payment_status_label = PAYMENT_STATUS_LABELS.get(
            refund.order.payment_status, refund.order.payment_status
        )
    return render(
        request, 'orders/admin_refund_failed.html', {'refunds': refunds}
    )


@role_required('admin')
@csrf_protect
def admin_refund_retry(request, refund_id):
    """Retry one failed refund through the adapter with a mandatory reason.

    Still never assumes success: whatever the adapter answers is applied by the
    refund service, so a repeated failure stays in the queue.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    refund = Refund.objects.select_related('order').filter(pk=refund_id).first()
    if refund is None:
        raise Http404()
    reason = (request.POST.get('reason') or '').strip()
    if not reason:
        return HttpResponse(
            'برای تلاش دوبارهٔ بازپرداخت نوشتن دلیل الزامی است.',
            status=400, content_type='text/plain; charset=utf-8',
        )
    from refunds.services import RefundError, request_refund
    try:
        request_refund(
            refund.order, reason=reason, actor_user_id=request.user.id
        )
    except RefundError as exc:
        return _conflict(str(exc))
    messages.success(request, 'نتیجهٔ تلاش دوبارهٔ بازپرداخت ثبت شد.')
    return redirect('admin_refund_failed')
