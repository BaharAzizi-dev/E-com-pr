"""Inventory reservation service (F-06, PRD 5.1, BR-01..BR-09).

Reserving stock is deliberately one atomic conditional UPDATE per line. There is
no read-then-write stock check anywhere in this module: if the UPDATE affects
zero rows, the reservation fails and the whole transaction rolls back.

Reservations are tied to an ``order_item`` by the database schema. Checkout
(Phase 4) owns creating orders and order items; this service receives their ids
so Phase 3 can be built and tested without building checkout.
"""
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from catalog.models import StockMovement
from core.settings_reader import get_system_setting
from inventory.models import StockReservation


class ReservationError(Exception):
    """Raised when stock cannot be reserved or a reservation cannot change."""


def _normalise_lines(lines):
    normalised = []
    seen_items = set()
    for line in lines:
        try:
            order_item_id = int(line['order_item_id'])
            product_id = int(line['product_id'])
            quantity = int(line['quantity'])
        except (KeyError, TypeError, ValueError) as exc:
            raise ReservationError('هر رزرو باید order_item_id، product_id و quantity داشته باشد.') from exc
        if order_item_id in seen_items:
            raise ReservationError('یک قلم سفارش نمی‌تواند دو بار رزرو شود.')
        if quantity <= 0:
            raise ReservationError('تعداد رزرو باید بزرگ‌تر از صفر باشد.')
        seen_items.add(order_item_id)
        normalised.append({
            'order_item_id': order_item_id,
            'product_id': product_id,
            'quantity': quantity,
        })
    if not normalised:
        raise ReservationError('هیچ قلمی برای رزرو داده نشده است.')
    # Fixed order avoids deadlocks when two checkouts touch the same products.
    normalised.sort(key=lambda line: (line['product_id'], line['order_item_id']))
    return normalised


def _default_expiry(now):
    ttl_minutes = get_system_setting('reservation_ttl_min', 15)
    return now + timedelta(minutes=int(ttl_minutes))


def reserve_order_lines(lines, *, expires_at=None, actor_user_id=None):
    """Reserve every line in one transaction, all-or-nothing.

    ``lines`` is an iterable of mappings with ``order_item_id``, ``product_id``
    and ``quantity``. Returns the created StockReservation rows in product-id
    order.
    """
    normalised = _normalise_lines(lines)
    now = timezone.now()
    expiry = expires_at or _default_expiry(now)

    created = []
    with transaction.atomic():
        for line in normalised:
            product_id = line['product_id']
            quantity = line['quantity']
            # BR-01: the only stock check is this conditional UPDATE.
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE product SET stock_reserved = stock_reserved + %s "
                    "WHERE id = %s AND is_active "
                    "AND stock_on_hand - stock_reserved >= %s",
                    [quantity, product_id, quantity],
                )
                if cur.rowcount != 1:
                    raise ReservationError('موجودی کافی برای این محصول وجود ندارد.')

            StockMovement.objects.create(
                product_id=product_id,
                movement_type='reserve',
                delta_on_hand=0,
                delta_reserved=quantity,
                reason='order_reserved',
                ref_type='order_item',
                ref_id=line['order_item_id'],
                actor_user_id=actor_user_id,
            )
            reservation = StockReservation.objects.create(
                order_item_id=line['order_item_id'],
                product_id=product_id,
                quantity=quantity,
                status='active',
                expires_at=expiry,
            )
            created.append(reservation)
    return created


def _release_locked(reservation, *, status, reason, now, actor_user_id=None):
    """Release a row that the caller has already locked."""
    if reservation.status != 'active':
        return False
    product_id = reservation.product_id
    quantity = reservation.quantity
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE product SET stock_reserved = stock_reserved - %s "
            "WHERE id = %s AND stock_reserved >= %s",
            [quantity, product_id, quantity],
        )
        if cur.rowcount != 1:
            raise ReservationError('موجودی رزروشده با رزرو هم‌خوانی ندارد.')

    reservation.status = status
    reservation.resolved_at = now
    reservation.save(update_fields=['status', 'resolved_at'])
    StockMovement.objects.create(
        product_id=product_id,
        movement_type='expire' if status == 'expired' else 'release',
        delta_on_hand=0,
        delta_reserved=-quantity,
        reason=reason,
        ref_type='order_item',
        ref_id=reservation.order_item_id,
        actor_user_id=actor_user_id,
    )
    return True


def release_reservation(reservation_id, *, reason='reservation_released', actor_user_id=None):
    """Release one active reservation exactly once.

    Returns True only for the call that changed the row. A repeat call returns
    False and writes no movement or stock change (BR-05).
    """
    now = timezone.now()
    with transaction.atomic():
        reservation = StockReservation.objects.select_for_update().filter(id=reservation_id).first()
        if reservation is None:
            raise ReservationError('رزرو یافت نشد.')
        return _release_locked(
            reservation,
            status='released',
            reason=reason,
            now=now,
            actor_user_id=actor_user_id,
        )


def commit_reservation(reservation_id, *, actor_user_id=None):
    """Commit an active reservation: on-hand and reserved both decrease (BR-04).

    Phase 4 will call this only after a verified ``paid`` payment. A repeat call
    is a no-op and returns False.
    """
    now = timezone.now()
    with transaction.atomic():
        reservation = StockReservation.objects.select_for_update().filter(id=reservation_id).first()
        if reservation is None:
            raise ReservationError('رزرو یافت نشد.')
        if reservation.status != 'active':
            return False
        product_id = reservation.product_id
        quantity = reservation.quantity
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE product SET stock_on_hand = stock_on_hand - %s, "
                "stock_reserved = stock_reserved - %s "
                "WHERE id = %s AND stock_on_hand >= %s AND stock_reserved >= %s",
                [quantity, quantity, product_id, quantity, quantity],
            )
            if cur.rowcount != 1:
                raise ReservationError('امکان نهایی‌کردن رزرو وجود ندارد.')

        reservation.status = 'committed'
        reservation.resolved_at = now
        reservation.save(update_fields=['status', 'resolved_at'])
        StockMovement.objects.create(
            product_id=product_id,
            movement_type='commit',
            delta_on_hand=-quantity,
            delta_reserved=-quantity,
            reason='payment_paid',
            ref_type='order_item',
            ref_id=reservation.order_item_id,
            actor_user_id=actor_user_id,
        )
        return True


def return_committed_reservation(reservation_id, *, reason='order_cancelled', actor_user_id=None):
    """Return a committed reservation's stock exactly once (BR-06).

    A paid order that is rejected/cancelled before handover already committed
    its reservation, so ``on_hand`` was decreased. Returning it increases
    ``on_hand`` and marks the reservation ``released``; a second call is a
    no-op, just like :func:`release_reservation`.
    """
    now = timezone.now()
    with transaction.atomic():
        reservation = (
            StockReservation.objects.select_for_update()
            .filter(id=reservation_id)
            .first()
        )
        if reservation is None:
            raise ReservationError('رزرو یافت نشد.')
        if reservation.status != 'committed':
            return False
        product_id = reservation.product_id
        quantity = reservation.quantity
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE product SET stock_on_hand = stock_on_hand + %s "
                "WHERE id = %s",
                [quantity, product_id],
            )
            if cur.rowcount != 1:
                raise ReservationError('بازگرداندن موجودی ممکن نشد.')

        reservation.status = 'released'
        reservation.resolved_at = now
        reservation.save(update_fields=['status', 'resolved_at'])
        StockMovement.objects.create(
            product_id=product_id,
            movement_type='return',
            delta_on_hand=quantity,
            delta_reserved=0,
            reason=reason,
            ref_type='order_item',
            ref_id=reservation.order_item_id,
            actor_user_id=actor_user_id,
        )
        return True


def _cancel_pending_order(order_item_id, now):
    """Cancel the still-unpaid order behind an expired reservation.

    Uses the single Phase 6 state machine (so the cancel gets its history row)
    but only for ``pending_payment`` orders with no payment in flight; a paid
    or in-flight order is left for its own path and cannot be overwritten.
    """
    from orders.models import Order
    from orders.services import OrderTransitionError, transition_order

    order = Order.objects.filter(items__id=order_item_id).first()
    if order is None:
        return 0
    try:
        transition_order(
            order, 'cancelled',
            actor_type='system', reason='reservation_expired',
        )
    except OrderTransitionError:
        # Payment in flight or already resolved: expiry owns the stock row,
        # not the order's payment decision.
        return 0
    return 1


def expire_reservations(*, now=None, limit=None):
    """Expire every active reservation whose TTL has passed.

    Safe to run twice: each reservation is released under a row lock only while
    it is still ``active``. Returns the ids that actually expired this run. The
    scheduler wiring is Phase 5; this is the tested service function.
    """
    now = now or timezone.now()
    expired_ids = []
    with transaction.atomic():
        queryset = (
            StockReservation.objects.select_for_update(skip_locked=True)
            .filter(status='active', expires_at__lte=now)
            .order_by('product_id', 'id')
        )
        if limit is not None:
            queryset = queryset[:limit]
        for reservation in list(queryset):
            if _release_locked(
                reservation,
                status='expired',
                reason='reservation_expired',
                now=now,
            ):
                expired_ids.append(reservation.id)
                _cancel_pending_order(reservation.order_item_id, now)
    return expired_ids
