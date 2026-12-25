import hashlib

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import models


class User(AbstractBaseUser):
    password = models.CharField(max_length=128, null=True, blank=True)
    last_login = None

    phone = models.CharField(max_length=11, unique=True)
    display_name = models.CharField(max_length=255, blank=True, default='')
    telegram_id = models.CharField(max_length=64, blank=True, default='')
    status = models.CharField(max_length=20, default='active')
    created_at = models.DateTimeField(auto_now_add=True)
    last_login_at = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = 'phone'
    REQUIRED_FIELDS = []  # noqa: RUF012

    class Meta:
        db_table = 'app_user'
        managed = False

    def __str__(self):
        return self.phone

    @property
    def is_active(self):
        return self.status == 'active'

    def get_session_auth_hash(self):
        return hashlib.sha256(f'{self.pk}:{self.status}'.encode()).hexdigest()


class UserRole(models.Model):
    pk = models.CompositePrimaryKey('user', 'role')

    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id')
    role = models.CharField(max_length=20)
    status = models.CharField(max_length=20, default='active')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'user_role'
        managed = False


class OtpChallenge(models.Model):
    phone = models.CharField(max_length=11)
    code_hash = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.SmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    invalidated_at = models.DateTimeField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True, protocol='both')

    class Meta:
        db_table = 'otp_challenge'
        managed = False


class AuditLog(models.Model):
    actor_user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, db_column='actor_user_id')
    action = models.CharField(max_length=100)
    target_type = models.CharField(max_length=50, null=True, blank=True)
    target_id = models.BigIntegerField(null=True, blank=True)
    before_state = models.JSONField(null=True, blank=True)
    after_state = models.JSONField(null=True, blank=True)
    reason = models.TextField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True, protocol='both')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'audit_log'
        managed = False


class Store(models.Model):
    seller = models.ForeignKey(User, on_delete=models.CASCADE, db_column='seller_id', to_field='id')
    category_id = models.BigIntegerField()
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default='')
    image_path = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=20, default='active')
    deleted_at = models.DateTimeField(null=True, blank=True)
    delivery_instructions = models.TextField(blank=True, default='')
    delivery_contact = models.TextField(null=True, blank=True)
    public_room_label = models.CharField(max_length=30, blank=True, default='')
    show_public_room = models.BooleanField(default=False)
    room_consent_prompted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'store'
        managed = False

    @property
    def status_label(self):
        return {
            'active': 'فعال',
            'inactive': 'غیرفعال',
            'deleted': 'حذف‌شده',
        }.get(self.status, self.status)


class Product(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, db_column='store_id')
    category_id = models.BigIntegerField()
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default='')
    price = models.BigIntegerField()
    unit = models.CharField(max_length=15, blank=True, default='')
    badge = models.CharField(max_length=20, blank=True, default='')
    stock_on_hand = models.IntegerField(default=0)
    stock_reserved = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'product'
        managed = False


class Notification(models.Model):
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, db_column='user_id', related_name='+'
    )
    type = models.CharField(max_length=60)
    ref_type = models.CharField(max_length=50, null=True, blank=True)
    ref_id = models.BigIntegerField(null=True, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField()
    message = models.TextField(blank=True, default='')
    link = models.TextField(blank=True, default='')
    event_key = models.TextField(null=True, blank=True)

    class Meta:
        db_table = 'notification'
        managed = False
        ordering = ['-created_at', '-id']  # noqa: RUF012

    def __str__(self):
        return f'{self.type} for user {self.user_id}'
