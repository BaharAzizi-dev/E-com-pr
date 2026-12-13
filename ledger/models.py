from django.db import models


class LedgerTransaction(models.Model):
    """One immutable double-entry transaction (F-14, PRD 5.4, BR-29).

    The table is created by ``core.0001`` together with the append-only
    triggers and the deferred balance check. ``UNIQUE(event_type, ref_type,
    ref_id)`` makes every business event post at most once, so a retried job or
    repeated callback cannot duplicate the set.
    """

    event_type = models.CharField(max_length=32)
    ref_type = models.CharField(max_length=16)
    ref_id = models.BigIntegerField()
    description = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'ledger_transaction'
        managed = False
        ordering = ['id']  # noqa: RUF012

    def __str__(self):
        return f'ledger tx {self.id} ({self.event_type})'


class LedgerEntry(models.Model):
    """One signed line of a :class:`LedgerTransaction` (PRD 5.4).

    Assets and expenses are positive; liabilities and revenue are negative, so
    every transaction sums to exactly zero. Zero lines are skipped by the
    posting service because the database rejects ``amount = 0``. Every
    seller-related account carries ``seller_id`` (PRD 5.4 rule 3).
    """

    tx = models.ForeignKey(
        LedgerTransaction,
        on_delete=models.CASCADE,
        db_column='tx_id',
        related_name='entries',
    )
    account = models.CharField(max_length=32)
    seller_id = models.BigIntegerField(null=True, blank=True)
    amount = models.BigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'ledger_entry'
        managed = False
        ordering = ['id']  # noqa: RUF012

    def __str__(self):
        return f'{self.account} {self.amount:+d}'
