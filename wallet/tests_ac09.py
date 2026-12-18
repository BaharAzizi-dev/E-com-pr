"""Line-by-line AC-09 evidence tests (PRD AC-09).

Complements the existing Phase 8 tests by proving the exact lines that were
only partly asserted: fees move from pending to earned on completion, a paid
order cancelled (not only rejected) before completion removes pending S and
earns zero commission, and completion posting is idempotent.
"""
from django.db import connection

from ledger.models import LedgerTransaction
from ledger.services import post_order_completed, seller_entries_total
from orders.models import Order
from orders.services import OrderTransitionError, transition_order
from refunds.services import request_refund
from wallet.services import get_wallet
from wallet.support import WalletTestCaseBase, create_paid_order


class Ac09LineEvidenceTests(WalletTestCaseBase):
    def account_total(self, account):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT COALESCE(SUM(amount), 0) FROM ledger_entry WHERE account = %s',
                [account],
            )
            return cur.fetchone()[0]

    def test_ac09_payment_completion_fees_and_cancel_lines(self):
        order = create_paid_order(self.buyer, self.product, quantity=1)
        s = int(order.seller_net_s)
        fees = int(order.commission_c) + int(order.buyer_fee_b)
        self.assertGreater(s, 0)

        # Line 1: Payment => seller pending +S, available unchanged.
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], s)
        self.assertEqual(wallet['available'], 0)
        self.assertEqual(wallet['payout_hold'], 0)
        # Fees start as a pending platform liability, none earned yet.
        self.assertEqual(-self.account_total('platform_fees_pending'), fees)
        self.assertEqual(-self.account_total('platform_fees_earned'), 0)
        self.assertEqual(
            wallet['pending'] + wallet['available'] + wallet['payout_hold'],
            -seller_entries_total(self.seller.id),
        )

        # Line 2: Completion => S moves pending -> available exactly once;
        # fees move from pending to earned.
        order = transition_order(
            order, 'accepted', actor_type='seller', actor_user_id=self.seller.id
        )
        order = transition_order(
            order, 'ready_for_handover', actor_type='seller', actor_user_id=self.seller.id
        )
        order = transition_order(
            order, 'completed', actor_type='buyer', actor_user_id=self.buyer.id
        )
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['available'], s)
        self.assertEqual(-self.account_total('platform_fees_pending'), 0)
        self.assertEqual(-self.account_total('platform_fees_earned'), fees)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_type='order', ref_id=order.id
            ).count(),
            1,
        )

        # Re-posting completion is a no-op and a second transition is rejected:
        # S moves exactly once.
        before_entries = -seller_entries_total(self.seller.id)
        again = post_order_completed(order=order)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_type='order', ref_id=order.id
            ).count(),
            1,
        )
        self.assertEqual(again.event_type, 'order_completed')
        with self.assertRaises(OrderTransitionError):
            transition_order(
                Order.objects.get(pk=order.id), 'completed',
                actor_type='buyer', actor_user_id=self.buyer.id,
            )
        self.assertEqual(-seller_entries_total(self.seller.id), before_entries)
        self.assertEqual(get_wallet(self.seller.id)['available'], s)

        # Line 3: Buyer cancellation before completion (then full refund) =>
        # pending -S, no commission earned; available from earlier order intact.
        order2 = create_paid_order(self.buyer, self.product, quantity=1)
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], s)
        order2 = transition_order(
            order2, 'cancelled', actor_type='buyer', actor_user_id=self.buyer.id
        )
        refund = request_refund(order2, reason='buyer_cancelled')
        self.assertEqual(refund.status, 'success')
        wallet = get_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['available'], s)
        self.assertEqual(-self.account_total('platform_fees_pending'), 0)
        self.assertEqual(-self.account_total('platform_fees_earned'), fees)
        self.assertFalse(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_type='order', ref_id=order2.id
            ).exists()
        )
        self.assertEqual(
            wallet['pending'] + wallet['available'] + wallet['payout_hold'],
            -seller_entries_total(self.seller.id),
        )
