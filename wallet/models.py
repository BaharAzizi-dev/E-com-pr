"""Unmanaged models over the pre-created payout and wallet-view tables.

No balance table exists: the wallet balances come from the ledger views
``v_seller_wallet`` / ``v_wallet_transaction`` (PRD 5.4/5.5, BR-34). The
migration for this app is state-only and creates no DDL.
"""
from django.db import models


class PayoutRequest(models.Model):
    """One seller payout request over the ``payout_request`` table (F-15).

    Statuses are ``requested``, ``paid``, ``rejected``, ``failed``. The DB
    enforces a unique ``payout_ref``, at most one ``requested`` row per seller
    (partial unique index ``one_open_payout_per_seller``) and the
    ``paid_is_recorded`` / ``negative_outcome_needs_reason`` CHECKs.
    """

    seller_id = models.BigIntegerField()
    payout_ref = models.CharField(max_length=64, unique=True)
    amount = models.BigIntegerField()
    status = models.CharField(max_length=16, default='requested')
    iban_masked = models.CharField(max_length=64)
    bank_reference = models.CharField(max_length=128, null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    reviewed_by_id = models.BigIntegerField(db_column='reviewed_by', null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'payout_request'
        managed = False
        ordering = ['-created_at', '-id']  # noqa: RUF012

    def __str__(self):
        return f'payout {self.payout_ref} ({self.status})'


class WalletTransaction(models.Model):
    """Read-only view ``v_wallet_transaction`` over the append-only ledger."""

    seller_id = models.BigIntegerField()
    event_type = models.CharField(max_length=32)
    account = models.CharField(max_length=32)
    amount = models.BigIntegerField()
    ref_type = models.CharField(max_length=16)
    ref_id = models.BigIntegerField()
    created_at = models.DateTimeField()

    class Meta:
        db_table = 'v_wallet_transaction'
        managed = False
        ordering = ['id']  # noqa: RUF012
