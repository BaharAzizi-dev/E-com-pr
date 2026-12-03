from django.db import models


class StockReservation(models.Model):
    """One active hold on a product for an order line.

    The table already exists in the raw-SQL schema (created by core.0001), so
    this model is unmanaged. ``order_item`` has no Django model yet because
    checkout/orders are Phase 4/6 work; the database still enforces the foreign
    key, and the reservation service only needs its id.
    """

    order_item_id = models.BigIntegerField(unique=True)
    product = models.ForeignKey('core.Product', on_delete=models.CASCADE, db_column='product_id', related_name='stock_reservations')
    quantity = models.IntegerField()
    status = models.CharField(max_length=20, default='active')
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'stock_reservation'
        managed = False
        ordering = ['id']  # noqa: RUF012

    def __str__(self):
        return f'reservation {self.id} ({self.status})'
