"""Refund model over the pre-created ``refund`` table (F-13, PRD 5.3.5, 11).

The table already exists from ``core/migrations/0001_initial.py`` with its own
constraints: ``idempotency_key`` is UNIQUE and ``success_has_ref`` refuses a
``success`` row without a ``provider_ref``. This model is ``managed = False``;
the migration is state-only, matching every other app in this project.

The database speaks the table's own vocabulary (``pending`` / ``success`` /
``failed``); the order axis speaks PRD 5.2 (``refund_pending`` / ``refunded`` /
``refund_failed``). :data:`ORDER_PAYMENT_STATUS` is the single mapping between
them, so no view or service invents a fourth name.
"""

from django.db import models

# Table status -> order.payment_status (PRD 5.2/5.3.5).
ORDER_PAYMENT_STATUS = {
    'pending': 'refund_pending',
    'success': 'refunded',
    'failed': 'refund_failed',
}

STATUS_PENDING = 'pending'
STATUS_SUCCESS = 'success'
STATUS_FAILED = 'failed'


class Refund(models.Model):
    """One full-refund request for one paid order (BR-37).

    ``idempotency_key`` is ``order:<order id>:full``; the UNIQUE constraint plus
    the service's get-or-create make a second request for the same order and
    type a no-op instead of a second row (T-17). A row may only become
    ``success`` together with a non-null ``provider_ref`` supplied by the
    gateway adapter (BR-37, ``success_has_ref`` CHECK).
    """

    order = models.ForeignKey(
        'orders.Order', on_delete=models.CASCADE, db_column='order_id',
        related_name='refunds',
    )
    payment = models.ForeignKey(
        'orders.Payment', on_delete=models.CASCADE, db_column='payment_id',
        related_name='refunds',
    )
    amount = models.BigIntegerField()
    status = models.CharField(max_length=16, default=STATUS_PENDING)
    provider_ref = models.CharField(max_length=128, null=True, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)
    reason = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'refund'
        managed = False
        ordering = ['id']  # noqa: RUF012

    def __str__(self):
        return f'refund {self.id} order={self.order_id} ({self.status})'

    @property
    def payment_status(self):
        """The order-axis name this refund status maps to (PRD 5.2)."""
        return ORDER_PAYMENT_STATUS[self.status]
