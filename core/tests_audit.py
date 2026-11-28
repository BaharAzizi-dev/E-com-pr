from django.db import connection
from django.test import TestCase

from core.audit import write_audit


def audit_count(action):
    with connection.cursor() as cur:
        cur.execute('SELECT count(*) FROM audit_log WHERE action = %s', [action])
        return cur.fetchone()[0]


class AuditReasonContractTests(TestCase):
    def test_action_name_no_longer_triggers_a_keyword_rule(self):
        # "payout" used to require a reason by keyword matching. The contract is
        # now explicit, so this call is allowed without one.
        write_audit(None, 'payout.approved', target_type='payout', target_id=1)
        self.assertEqual(audit_count('payout.approved'), 1)

    def test_explicit_contract_rejects_a_missing_reason(self):
        with self.assertRaises(ValueError):
            write_audit(None, 'seller_application.approved', requires_reason=True)
        self.assertEqual(audit_count('seller_application.approved'), 0)

    def test_explicit_contract_rejects_a_blank_reason(self):
        with self.assertRaises(ValueError):
            write_audit(None, 'seller_application.approved', reason='   ', requires_reason=True)
        self.assertEqual(audit_count('seller_application.approved'), 0)

    def test_explicit_contract_writes_the_reason(self):
        write_audit(
            None,
            'seller_application.approved',
            target_type='seller_profile',
            target_id=7,
            reason='documents checked',
            requires_reason=True,
        )
        with connection.cursor() as cur:
            cur.execute(
                'SELECT reason FROM audit_log WHERE action = %s AND target_id = %s',
                ['seller_application.approved', 7],
            )
            self.assertEqual(cur.fetchone()[0], 'documents checked')
