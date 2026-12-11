"""Checkout pages (F-08, PRD 618): price breakdown, rules summary (BR-41),
delivery note and a pay button that locks after the first click.

The page never computes money: every number comes from ``cart.services`` on
GET and from ``orders.checkout`` on POST (BR-17). The form carries an
idempotency key plus exactly the amounts it displayed — the latter only so
the server can notice a price change (PRD 5.7), never to derive money from.
"""
import uuid

from django.contrib import messages
from django.http import HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_protect

from accounts.permissions import role_required
from cart.services import cart_summary
from core.settings_reader import get_system_setting
from orders.checkout import (
    CALLBACK_PATH,
    CheckoutError,
    checkout,
    retry_payment,
)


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
