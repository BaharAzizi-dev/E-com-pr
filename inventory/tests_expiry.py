from datetime import timedelta

from django.db import connection
from django.utils import timezone

from catalog.models import StockMovement
from inventory.services import (
    expire_reservations,
    release_reservation,
    reserve_order_lines,
)
from inventory.tests import InventoryTestBase


class ReservationExpiryTests(InventoryTestBase):
    def expire_in_one_second(self, item_id=None):
        item_id = item_id or self.order_item
        return reserve_order_lines(
            [{'order_item_id': item_id, 'product_id': self.product.id, 'quantity': 1}],
            expires_at=timezone.now() - timedelta(seconds=1),
        )[0]

    def test_t03_expiry_frees_stock_cancels_order_and_writes_movement(self):
        reservation = self.expire_in_one_second()

        expired = expire_reservations()

        self.assertEqual(expired, [reservation.id])
        reservation.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(reservation.status, 'expired')
        self.assertIsNotNone(reservation.resolved_at)
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertEqual(self.product.stock_on_hand, 1)
        movement = StockMovement.objects.get(movement_type='expire')
        self.assertEqual(movement.delta_on_hand, 0)
        self.assertEqual(movement.delta_reserved, -1)
        self.assertEqual(movement.reason, 'reservation_expired')

        with connection.cursor() as cur:
            cur.execute('SELECT order_status, cancel_reason, cancelled_by FROM shop_order WHERE id=%s', [self.order])
            status, reason, actor = cur.fetchone()
        self.assertEqual(status, 'cancelled')
        self.assertEqual(reason, 'reservation_expired')
        self.assertEqual(actor, 'system')

    def test_expiry_is_idempotent_and_cannot_release_twice(self):
        reservation = self.expire_in_one_second()
        self.assertEqual(expire_reservations(), [reservation.id])

        self.assertEqual(expire_reservations(), [])
        self.assertFalse(release_reservation(reservation.id))
        self.assertEqual(StockMovement.objects.filter(movement_type='expire').count(), 1)
        self.assertEqual(StockMovement.objects.filter(movement_type='release').count(), 0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 0)

    def test_expiry_leaves_reservations_inside_ttl_alone(self):
        reservation = reserve_order_lines(
            [{'order_item_id': self.order_item, 'product_id': self.product.id, 'quantity': 1}],
            expires_at=timezone.now() + timedelta(minutes=5),
        )[0]
        self.assertEqual(expire_reservations(), [])
        reservation.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(reservation.status, 'active')
        self.assertEqual(self.product.stock_reserved, 1)

    def test_expiry_does_not_cancel_an_order_with_payment_in_flight(self):
        # The demo/product flow in Phase 3 has no payments. This verifies the
        # expiry cancellation is deliberately narrow: it must not overwrite an
        # initiated/verifying payment (Phase 4 owns that decision).
        order = self.order
        with connection.cursor() as cur:
            cur.execute("UPDATE shop_order SET payment_status='initiated' WHERE id=%s", [order])
        reservation = self.expire_in_one_second()

        self.assertEqual(expire_reservations(), [reservation.id])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 0)
        with connection.cursor() as cur:
            cur.execute('SELECT order_status FROM shop_order WHERE id=%s', [order])
            self.assertEqual(cur.fetchone()[0], 'pending_payment')
