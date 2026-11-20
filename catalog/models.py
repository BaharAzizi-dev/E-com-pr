from django.conf import settings
from django.db import models


class SellerProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        db_column='user_id',
        primary_key=True,
        related_name='seller_profile',
    )
    store_name = models.TextField()
    description = models.TextField(default='')
    activity_category = models.TextField()
    dorm_building = models.TextField()
    review_status = models.CharField(max_length=30, default='pending_review')
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_column='reviewed_by',
        related_name='+',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_reason = models.TextField(null=True, blank=True)
    terms_accepted_at = models.DateTimeField()
    payout_legal_name = models.TextField(null=True, blank=True)
    national_id_enc = models.BinaryField(null=True, blank=True)
    iban_enc = models.BinaryField(null=True, blank=True)
    iban_masked = models.TextField(null=True, blank=True)
    payout_details_status = models.CharField(max_length=20, default='none')
    payout_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_column='payout_approved_by',
        related_name='+',
    )
    payout_approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'seller_profile'
        managed = False


class Category(models.Model):
    name = models.TextField(unique=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = 'category'
        managed = False
        ordering = ['sort_order', 'id']  # noqa: RUF012

    def __str__(self):
        return self.name


class ProductImage(models.Model):
    product = models.ForeignKey('core.Product', on_delete=models.CASCADE, db_column='product_id', related_name='images')
    file_path = models.TextField()
    sort_order = models.SmallIntegerField()

    class Meta:
        db_table = 'product_image'
        managed = False
        ordering = ['sort_order', 'id']  # noqa: RUF012
        unique_together = [('product', 'sort_order')]  # noqa: RUF012


class StockMovement(models.Model):
    product = models.ForeignKey('core.Product', on_delete=models.CASCADE, db_column='product_id', related_name='stock_movements')
    movement_type = models.CharField(max_length=30)
    delta_on_hand = models.IntegerField(default=0)
    delta_reserved = models.IntegerField(default=0)
    reason = models.TextField(null=True, blank=True)
    ref_type = models.TextField(null=True, blank=True)
    ref_id = models.BigIntegerField(null=True, blank=True)
    actor_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_column='actor_user_id',
        related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'stock_movement'
        managed = False
        ordering = ['-created_at', '-id']  # noqa: RUF012
