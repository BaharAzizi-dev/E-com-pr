from django.contrib.auth.base_user import AbstractBaseUser
from django.db import models


class User(AbstractBaseUser):
    phone = models.CharField(max_length=11, unique=True)
    display_name = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(max_length=20, default='active')
    created_at = models.DateTimeField(auto_now_add=True)
    last_login_at = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = 'phone'
    REQUIRED_FIELDS = []

    class Meta:
        db_table = 'app_user'
        managed = False

    def __str__(self):
        return self.phone


class UserRole(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, db_column='user_id', primary_key=True)
    role = models.CharField(max_length=20)
    status = models.CharField(max_length=20, default='active')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'user_role'
        managed = False
        unique_together = (('user', 'role'),)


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
