from django.db import models


class Order(models.Model):
    """One checkout order over the pre-created ``shop_order`` table.

    Phase 4 implements only the two transitions this phase owns:
    ``pending_payment -> awaiting_seller`` (verified payment) and
    ``pending_payment -> cancelled`` (gateway unavailable, buyer gave up, TTL).
    The full PRD 5.2 state machine is Phase 6.

    Money columns are snapshotted at creation (BR-26): integer rials, rates in
    basis points, with the database CHECKs enforcing ``A = P + B`` and
    ``A = S + C + B``. ``seller_id`` stores ``seller_profile.user_id`` as a
    plain bigint, the same style the catalog models use for ``category_id``.
    """

    order_number = models.CharField(max_length=64, unique=True)
    buyer = models.ForeignKey(
        'core.User', on_delete=models.CASCADE, db_column='buyer_id', related_name='orders'
    )
    store = models.ForeignKey(
        'core.Store', on_delete=models.CASCADE, db_column='store_id', related_name='+'
    )
    seller_id = models.BigIntegerField()
    order_status = models.CharField(max_length=30, default='pending_payment')
    payment_status = models.CharField(max_length=30, default='none')
    settlement_status = models.CharField(max_length=30, default='not_applicable')
    # Snapshotted money (PRD 3.2, BR-26), all rials / bps.
    subtotal_p = models.BigIntegerField()
    buyer_fee_bps = models.IntegerField(default=0)
    buyer_fee_b = models.BigIntegerField(default=0)
    amount_a = models.BigIntegerField()
    commission_bps = models.IntegerField(default=0)
    commission_c = models.BigIntegerField(default=0)
    seller_net_s = models.BigIntegerField()
    buyer_note = models.TextField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)
    cancel_reason = models.TextField(null=True, blank=True)
    cancelled_by = models.CharField(max_length=16, null=True, blank=True)
    # Deadlines read by the Phase 5 jobs.
    expires_at = models.DateTimeField()
    sla_deadline_at = models.DateTimeField(null=True, blank=True)
    auto_complete_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'shop_order'
        managed = False
        ordering = ['id']  # noqa: RUF012

    def __str__(self):
        return f'order {self.order_number} ({self.order_status})'


class OrderItem(models.Model):
    """One line of an order over the pre-created ``order_item`` table.

    ``product_name`` and ``unit_price`` are snapshots (BR-07): a later price or
    rename never rewrites an existing order. The table's
    ``UNIQUE (order_id, product_id)`` and ``line_total = unit_price * quantity``
    CHECKs are already enforced by PostgreSQL.
    """

    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, db_column='order_id', related_name='items'
    )
    product = models.ForeignKey(
        'core.Product', on_delete=models.CASCADE, db_column='product_id', related_name='+'
    )
    product_name = models.CharField(max_length=255)
    unit_price = models.BigIntegerField()
    quantity = models.IntegerField()
    line_total = models.BigIntegerField()

    class Meta:
        db_table = 'order_item'
        managed = False
        ordering = ['id']  # noqa: RUF012

    def __str__(self):
        return f'{self.quantity} x {self.product_name}'


class OrderStatusHistory(models.Model):
    """One server-written row per accepted order transition (BR-12, F-12).

    ``from_status`` is null only for a first row, which this project never
    writes: every order starts in ``pending_payment``. ``actor_type`` is one of
    buyer/seller/admin/system; ``actor_user_id`` is set for the three human
    actors and null for the system.
    """

    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, db_column='order_id',
        related_name='status_history',
    )
    from_status = models.CharField(max_length=30, null=True, blank=True)
    to_status = models.CharField(max_length=30)
    actor_type = models.CharField(max_length=16)
    actor_user_id = models.BigIntegerField(null=True, blank=True)
    reason = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'order_status_history'
        managed = False
        ordering = ['created_at', 'id']  # noqa: RUF012

    def __str__(self):
        return f'{self.from_status} -> {self.to_status} ({self.actor_type})'


class Payment(models.Model):
    """One payment attempt over the pre-created ``payment`` table (PRD 5.3).

    The app stores only what PRD 12.2 allows: ``authority``, ``ref_id``,
    amount, fee, status, timestamps and the idempotency key. Card data or PINs
    are never stored or logged (BR-23). Several attempts may exist for one
    order; the partial unique index ``one_paid_payment_per_order`` allows at
    most one ``paid`` row (BR-18).
    """

    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, db_column='order_id', related_name='payments'
    )
    provider = models.CharField(max_length=16)
    authority = models.CharField(max_length=128, unique=True, null=True, blank=True)
    ref_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    amount = models.BigIntegerField()
    gateway_fee = models.BigIntegerField(null=True, blank=True)
    status = models.CharField(max_length=16, default='created')
    failure_reason = models.CharField(max_length=64, null=True, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)
    last_inquired_at = models.DateTimeField(null=True, blank=True)
    last_inquiry_result = models.CharField(max_length=32, null=True, blank=True)
    raw_response = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'payment'
        managed = False
        ordering = ['id']  # noqa: RUF012

    def __str__(self):
        return f'payment {self.id} ({self.status})'
