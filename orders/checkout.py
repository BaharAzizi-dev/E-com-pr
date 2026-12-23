"""Checkout service (F-08, PRD 5.3.1 steps 1-4, AC-04, BR-07/10/11/17/26).

One call creates exactly one order:

1. revalidate every cart line server-side (store/product active, stock,
   BR-10 buyer != seller) — the cart display is only a hint;
2. detect a price change between display and submission (PRD 5.7) and the
   minimum order amount from settings (BR-11);
3. snapshot ``P b B A r C S`` through the shared :mod:`core.money` math and
   cross-check it against the buyer-facing breakdown (BR-26, AC-04);
4. create the order, its lines, the stock reservation and the payment
   attempt in ONE transaction, then call the gateway through the
   :class:`payments.gateway.PaymentGateway` interface only (BR-24);
5. store the returned ``authority`` and move the attempt to ``initiated``.

The client may send back the amounts it displayed, but they are used for one
thing only — noticing that a price changed — never to compute money: every
stored number comes from ``core.money`` (BR-17). Omitting them is rejected, so
the check cannot be skipped by leaving the fields out.

The gateway call happens after the order transaction commits, the way a real
provider is called. If it is unavailable, the compensating path fails the
attempt, releases the reservations and cancels the order in one transaction
(PRD 5.3.3 "Gateway unavailable at checkout"); the buyer keeps their cart and
can simply retry.

The callback route itself (``CALLBACK_PATH``) is registered by
``payments/urls.py`` (Phase 4 step 6) as ``payment_callback``; checkout only
builds the absolute URL so no adapter ever hardcodes one. Step 6 also added
:func:`retry_payment`, the "``failed``; retry allowed until TTL" half of
PRD 5.3.3: a declined order gets a fresh payment session of its own while
the original reservation stays untouched.
"""
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from cart.models import Cart, CartItem
from cart.services import cart_summary
from core.alerts import notify_security_alerts
from core.money import breakdown, invariant_holds
from core.settings_reader import get_system_setting
from inventory.models import StockReservation
from inventory.services import (
    ReservationError,
    release_reservation,
    reserve_order_lines,
)
from orders.models import Order, OrderItem, Payment
from orders.services import transition_order
from payments.events import write_payment_event
from payments.gateway import GatewayError, get_gateway

# Registered in config/urls.py by Phase 4 step 6 as ``payment_callback``.
CALLBACK_PATH = '/payment/callback/'

# One fixed, honest message for every "the gateway cannot take a payment"
# situation (PRD 5.3.3): the buyer is never shown a success or a failure
# that the server does not know.
GATEWAY_UNAVAILABLE_MESSAGE = (
    'پرداخت موقتاً در دسترس نیست؛ لطفاً کمی بعد دوباره تلاش کنید.'
)


class CheckoutError(Exception):
    """A checkout the buyer must fix; ``code`` names the branch for tests/UI."""

    def __init__(self, message, *, code='checkout_failed'):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CheckoutResult:
    """What the view needs: the order, its attempt and where to send the buyer."""

    order: Order
    payment: Payment | None
    pay_url: str | None
    replayed: bool = False


def _validate_key(idempotency_key):
    key = str(idempotency_key or '').strip()
    if not key:
        raise CheckoutError('کلید یکتای پرداخت ارسال نشده است.', code='missing_key')
    if len(key) > 128:
        raise CheckoutError('کلید یکتای پرداخت نامعتبر است.', code='invalid_key')
    return key


def _normalise_note(delivery_note):
    note = (delivery_note or '').strip()
    if not note:
        return None
    if len(note) > 2000:
        raise CheckoutError('یادداشت تحویل بیش از حد طولانی است.', code='note_too_long')
    return note


def _validate_lines(summary, user_id):
    """Re-check every line at checkout (PRD 5.3.1 step 1, BR-10)."""
    items = summary['items']
    if summary['cart'] is None or not items:
        raise CheckoutError('سبد خرید شما خالی است.', code='empty_cart')
    for item in items:
        product = item.product
        if not product.is_active or product.store.status != 'active':
            raise CheckoutError(
                'یکی از اقلام دیگر در دسترس نیست؛ سبد را بررسی کنید.',
                code='line_unavailable',
            )
        if str(product.store.seller_id) == str(user_id):
            # BR-10, enforced again here even though add_to_cart refuses it:
            # an order must never be built from the buyer's own store.
            raise CheckoutError(
                'نمی‌توانید از فروشگاه خودتان خرید کنید.', code='own_store'
            )
        if product.stock_on_hand - product.stock_reserved < item.quantity:
            raise CheckoutError(
                'موجودی یکی از اقلام کافی نیست؛ سبد را بررسی کنید.',
                code='insufficient_stock',
            )


def _check_price_change(summary, displayed_subtotal, displayed_amount):
    """PRD 5.7: "a price change is shown to the buyer before continuing".

    The page sends back exactly what it displayed; if the server now computes
    different numbers, nothing is created and the buyer re-reviews the fresh
    breakdown. The displayed values are NEVER used to compute money (BR-17) —
    only to notice the change — and leaving them out is rejected, so the check
    cannot be bypassed by omitting the fields.
    """
    if displayed_subtotal is None or displayed_amount is None:
        raise CheckoutError(
            'قیمت‌های نمایش‌داده‌شده ارسال نشده‌اند؛ صفحه را دوباره باز کنید.',
            code='display_missing',
        )
    try:
        shown_p = int(str(displayed_subtotal).strip())
        shown_a = int(str(displayed_amount).strip())
    except (TypeError, ValueError) as exc:
        raise CheckoutError(
            'قیمت ارسال‌شده نامعتبر است؛ صفحه را دوباره باز کنید.',
            code='display_invalid',
        ) from exc
    if shown_p != summary['subtotal_p'] or shown_a != summary['amount_a']:
        raise CheckoutError(
            'قیمت اقلام از زمان نمایش صفحه تغییر کرده است؛ '
            'مبلغ جدید را بررسی و دوباره تایید کنید.',
            code='price_changed',
        )


def _check_minimum(subtotal_p):
    """BR-11: minimum order amount, read from ``system_setting``.

    Applied to the items subtotal ``P`` — the order's own amount — so a buyer
    fee can never push a too-small order over the line.
    """
    minimum = int(get_system_setting('min_order_amount', 100000) or 0)
    if subtotal_p < minimum:
        raise CheckoutError(
            f'حداقل مبلغ سفارش {minimum} ریال است؛ مبلغ سبد خرید کمتر است.',
            code='below_minimum',
        )


def _snapshot(summary):
    """Snapshot ``P b B A r C S`` through the shared money module (BR-26).

    The cross-check against the buyer-facing numbers proves the displayed and
    stored amounts are the same math (AC-04) before anything is written.
    """
    commission_bps = int(get_system_setting('commission_bps', 0) or 0)
    commission_min = int(get_system_setting('commission_min', 0) or 0)
    snapshot = breakdown(
        summary['subtotal_p'],
        summary['buyer_fee_bps'],
        commission_bps,
        c_min=commission_min,
    )
    bad_math = not invariant_holds(
        snapshot['amount_a'],
        snapshot['seller_net_s'],
        snapshot['commission_c'],
        snapshot['buyer_fee_b'],
    )
    if bad_math or snapshot['buyer_fee_b'] != summary['buyer_fee_b']:
        raise CheckoutError(
            'محاسبه مبلغ سفارش نامعتبر است؛ دوباره تلاش کنید.', code='bad_math'
        )
    return snapshot


def _next_order_number():
    with connection.cursor() as cur:
        cur.execute("SELECT 'D-' || nextval('order_number_seq')")
        return cur.fetchone()[0]


def _provider():
    """Map ``PAYMENT_MODE`` onto the ``payment.provider`` CHECK.

    ``get_gateway()`` has already refused an unknown mode, so only the two
    modes this repository knows can reach this point.
    """
    return 'mock' if getattr(settings, 'PAYMENT_MODE', 'mock') == 'mock' else 'live'


def _create_attempt(user_id, *, key, delivery_note, displayed_subtotal, displayed_amount):
    """Validate, then create order + lines + reservation + attempt atomically.

    A crash inside this block can never leave an order without its
    reservation or a reservation without its order (PRD 5.3.1 step 1). The
    gateway is deliberately called AFTER this block commits — see
    :func:`checkout`.
    """
    note = _normalise_note(delivery_note)
    now = timezone.now()
    ttl_minutes = int(get_system_setting('reservation_ttl_min', 15) or 15)
    expires_at = now + timedelta(minutes=ttl_minutes)

    summary = cart_summary(user_id)
    _validate_lines(summary, user_id)
    _check_price_change(summary, displayed_subtotal, displayed_amount)
    _check_minimum(summary['subtotal_p'])
    snapshot = _snapshot(summary)

    with transaction.atomic():
        order = Order.objects.create(
            order_number=_next_order_number(),
            buyer_id=user_id,
            store_id=summary['cart'].store_id,
            seller_id=summary['cart'].store.seller_id,
            subtotal_p=snapshot['subtotal_p'],
            buyer_fee_bps=snapshot['buyer_fee_bps'],
            buyer_fee_b=snapshot['buyer_fee_b'],
            amount_a=snapshot['amount_a'],
            commission_bps=snapshot['commission_bps'],
            commission_c=snapshot['commission_c'],
            seller_net_s=snapshot['seller_net_s'],
            buyer_note=note,
            idempotency_key=key,
            expires_at=expires_at,
        )
        lines = []
        for item in summary['items']:
            created = OrderItem.objects.create(
                order_id=order.id,
                product_id=item.product_id,
                product_name=item.product.name,
                unit_price=item.product.price,
                quantity=item.quantity,
                line_total=item.line_total,
            )
            lines.append({
                'order_item_id': created.id,
                'product_id': item.product_id,
                'quantity': item.quantity,
            })
        # BR-02/BR-01: the conditional UPDATE inside is the only stock check.
        # A ReservationError here rolls the whole block back — no order
        # without its reservation.
        reserve_order_lines(lines, expires_at=expires_at, actor_user_id=user_id)
        # PRD 5.3.1 step 2: the attempt exists with its unique key BEFORE the
        # gateway is called; the amount is the server-computed A.
        payment = Payment.objects.create(
            order_id=order.id,
            provider=_provider(),
            amount=snapshot['amount_a'],
            status='created',
            idempotency_key=key,
        )
        from core.notifications import notify_order

        notify_order(order, 'order_created', 'created')
    return order, payment


def _persist_success(order, payment, created):
    """Store the authority and move attempt + order axis to ``initiated``.

    Both rows are updated under lock in one transaction so the three order
    axes stay consistent (PRD 5.3.1 step 3). The cart is consumed only now:
    while no payment session exists the buyer keeps their cart and can retry.
    """
    with transaction.atomic():
        locked_payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if locked_payment.status != 'created':
            raise CheckoutError(
                'پرداخت این سفارش قبلاً آغاز شده است.', code='already_initiated'
            )
        locked_payment.authority = created.authority
        locked_payment.status = 'initiated'
        # PRD 12.2 allows the gateway's own response in raw_response; it holds
        # the redirect URL only — never card data (BR-23).
        locked_payment.raw_response = {'pay_url': created.pay_url}
        locked_payment.save(
            update_fields=['authority', 'status', 'raw_response', 'updated_at']
        )
        # PRD 12.7 PaymentEvent: one row per started session, written in the
        # same transaction that stores the authority.
        write_payment_event(locked_payment.id, 'request', {
            'amount': locked_payment.amount,
            'authority': locked_payment.authority,
        })

        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        if locked_order.order_status != 'pending_payment':
            raise CheckoutError(
                'این سفارش دیگر پرداخت نمی‌پذیرد.', code='order_changed'
            )
        locked_order.payment_status = 'initiated'
        locked_order.save(update_fields=['payment_status'])

        cart = Cart.objects.filter(user_id=locked_order.buyer_id).first()
        if cart is not None:
            CartItem.objects.filter(cart_id=cart.id).delete()
            cart.delete()
    return locked_order, locked_payment


def _compensate(order, payment, *, reason='gateway_unavailable'):
    """PRD 5.3.3: fail the attempt, release the stock, cancel the order.

    Everything happens in ONE transaction, so the order can never end up
    cancelled while its reservation is still active.
    """
    with transaction.atomic():
        locked_payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if locked_payment.status == 'created':
            locked_payment.status = 'failed'
            locked_payment.failure_reason = reason
            locked_payment.save(
                update_fields=['status', 'failure_reason', 'updated_at']
            )

        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        if locked_order.order_status != 'pending_payment':
            return
        # Move the payment axis first: a cancelled order may only carry
        # 'none' or 'failed' (CANCELABLE_PAYMENT_STATUSES, axes CHECK).
        locked_order.payment_status = 'failed'
        locked_order.save(update_fields=['payment_status'])

        item_ids = list(locked_order.items.values_list('id', flat=True))
        active = StockReservation.objects.filter(
            order_item_id__in=item_ids, status='active'
        ).values_list('id', flat=True)
        for reservation_id in active:
            release_reservation(reservation_id, reason=reason)

        transition_order(
            locked_order, 'cancelled', actor_type='system', reason=reason
        )
    notify_security_alerts()


def _replay(order):
    """Answer a repeated submit of one idempotency key with the SAME order.

    No second order, no second reservation (AC-04): the buyer is sent back to
    the payment session that was already started.
    """
    if order.order_status == 'cancelled':
        raise CheckoutError(
            'این پرداخت لغو شده است؛ لطفاً سبد خرید را دوباره بررسی و تایید کنید.',
            code='order_cancelled',
        )
    if order.order_status != 'pending_payment':
        raise CheckoutError(
            'این سفارش قبلاً نهایی شده است.', code='order_not_pending'
        )
    payment = order.payments.order_by('-id').first()
    pay_url = None
    if payment is not None and payment.status == 'initiated':
        pay_url = (payment.raw_response or {}).get('pay_url')
    return CheckoutResult(order=order, payment=payment, pay_url=pay_url, replayed=True)


def checkout(
    user_id,
    *,
    idempotency_key,
    callback_url,
    delivery_note='',
    displayed_subtotal=None,
    displayed_amount=None,
):
    """Create one order + reservation + payment attempt for the user's cart.

    Returns a :class:`CheckoutResult`. Raises :class:`CheckoutError` for
    anything the buyer must fix — no state is left behind in that case
    (the only exception is a lost idempotency race, which answers with the
    winner's order instead).
    """
    key = _validate_key(idempotency_key)
    if not (callback_url or '').strip():
        raise CheckoutError(
            'آدرس بازگشت پرداخت ارسال نشده است.', code='callback_missing'
        )
    try:
        gateway = get_gateway()
    except GatewayError as exc:
        # An unusable mode is refused before any row exists: nothing to
        # compensate, nothing half-made.
        raise CheckoutError(
            GATEWAY_UNAVAILABLE_MESSAGE, code='gateway_unavailable'
        ) from exc

    existing = Order.objects.filter(idempotency_key=key).first()
    if existing is not None:
        return _replay(existing)

    try:
        order, payment = _create_attempt(
            user_id,
            key=key,
            delivery_note=delivery_note,
            displayed_subtotal=displayed_subtotal,
            displayed_amount=displayed_amount,
        )
    except ReservationError as exc:
        raise CheckoutError(
            'موجودی کافی برای یکی از اقلام باقی نمانده است؛ سبد را بررسی کنید.',
            code='insufficient_stock',
        ) from exc
    except IntegrityError:
        # Lost the race on the unique idempotency key: the other request won,
        # so answer with its order (AC-04: one key => one order, one
        # reservation). Anything else propagates.
        raced = Order.objects.filter(idempotency_key=key).first()
        if raced is None:
            raise
        return _replay(raced)

    try:
        created = gateway.create_payment(
            amount=order.amount_a,
            callback_url=callback_url,
            order_id=order.id,
            description=f'سفارش {order.order_number}',
        )
    except GatewayError as exc:
        _compensate(order, payment)
        raise CheckoutError(
            GATEWAY_UNAVAILABLE_MESSAGE, code='gateway_unavailable'
        ) from exc

    order, payment = _persist_success(order, payment, created)
    return CheckoutResult(
        order=order, payment=payment, pay_url=created.pay_url, replayed=False
    )


def _fail_attempt(payment, order):
    """Fail a just-created attempt without touching the order's life cycle.

    Used by :func:`retry_payment`: a gateway outage during a retry fails the
    new attempt and puts the payment axis back to ``failed`` so the buyer may
    try again — a retry never cancels the order; only the TTL does
    (PRD 5.3.3).
    """
    with transaction.atomic():
        locked_payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if locked_payment.status == 'created':
            locked_payment.status = 'failed'
            locked_payment.failure_reason = 'gateway_unavailable'
            locked_payment.save(
                update_fields=['status', 'failure_reason', 'updated_at']
            )
        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        if locked_order.payment_status == 'initiated':
            locked_order.payment_status = 'failed'
            locked_order.save(update_fields=['payment_status'])
    notify_security_alerts()


def retry_payment(user_id, *, order_id, callback_url):
    """Start a fresh payment session for a declined order (PRD 5.3.3, US-B05).

    "``failed``; retry allowed until TTL": every retry is a NEW payment
    attempt with its own row and idempotency key, so the decline evidence
    stays and ``one_paid_payment_per_order`` (BR-18) still holds when the
    retry is verified. The order's reservation is never touched here — one
    reservation runs from checkout to paid (T-04).

    Refuses anything else with a clear message: not the buyer's order, not
    ``pending_payment``, no ``failed`` payment to retry, or past the TTL
    (releasing and cancelling an expired order is the Phase 5 job,
    BLOCKED BY). An attempt row left ``created`` by a crash is failed after
    a 2-minute grace window so it can never lock the buyer out.
    """
    if not (callback_url or '').strip():
        raise CheckoutError(
            'آدرس بازگشت پرداخت ارسال نشده است.', code='callback_missing'
        )
    try:
        gateway = get_gateway()
    except GatewayError as exc:
        # Refuse before any row exists — same fail-fast rule as checkout.
        raise CheckoutError(
            GATEWAY_UNAVAILABLE_MESSAGE, code='gateway_unavailable'
        ) from exc

    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None or str(order.buyer_id) != str(user_id):
            # Identical message for "no such order" and "not yours": the
            # endpoint must not disclose which orders exist.
            raise CheckoutError('سفارش یافت نشد.', code='order_not_found')
        if order.order_status != 'pending_payment':
            raise CheckoutError(
                'این سفارش دیگر پرداخت نمی‌پذیرد.', code='order_not_pending'
            )
        if timezone.now() >= order.expires_at:
            raise CheckoutError(
                'مهلت پرداخت این سفارش تمام شده است.', code='order_expired'
            )
        latest = order.payments.order_by('-id').first()
        if (
            order.payment_status == 'initiated'
            and latest is not None
            and latest.status == 'initiated'
            and (latest.idempotency_key or '').startswith(f'retry:{order.id}:')
        ):
            # A double-clicked retry already started this retry session:
            # answer with the same payment instead of an error message.
            return CheckoutResult(
                order=order,
                payment=latest,
                pay_url=(latest.raw_response or {}).get('pay_url'),
                replayed=True,
            )
        if order.payment_status != 'failed':
            raise CheckoutError(
                'پرداخت این سفارش قابل تلاش مجدد نیست.', code='not_retryable'
            )
        if latest is not None and latest.status == 'created':
            if timezone.now() - latest.created_at < timedelta(seconds=120):
                raise CheckoutError(
                    'پرداخت در حال آماده‌سازی است؛ چند لحظه بعد دوباره تلاش کنید.',
                    code='retry_in_progress',
                )
            # A crashed attempt must not lock the buyer out forever.
            latest.status = 'failed'
            latest.failure_reason = 'attempt_interrupted'
            latest.save(
                update_fields=['status', 'failure_reason', 'updated_at']
            )
        payment = Payment.objects.create(
            order_id=order.id,
            provider=_provider(),
            amount=order.amount_a,
            status='created',
            idempotency_key=f'retry:{order.id}:{uuid.uuid4().hex}',
        )
        order.payment_status = 'initiated'
        order.save(update_fields=['payment_status'])

    try:
        created = gateway.create_payment(
            amount=order.amount_a,
            callback_url=callback_url,
            order_id=order.id,
            description=f'سفارش {order.order_number}',
        )
    except GatewayError as exc:
        _fail_attempt(payment, order)
        raise CheckoutError(
            GATEWAY_UNAVAILABLE_MESSAGE, code='gateway_unavailable'
        ) from exc

    order, payment = _persist_success(order, payment, created)
    return CheckoutResult(
        order=order, payment=payment, pay_url=created.pay_url, replayed=False
    )
