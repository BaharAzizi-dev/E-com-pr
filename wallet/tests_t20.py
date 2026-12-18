"""Dedicated T-20 tests with a payout hold open on the same seller.

Each release path (buyer Received and auto-complete job) must move exactly
``S`` from pending to available once, leave an existing payout hold untouched,
and preserve pending + available + hold == negated sum of the seller's ledger
entries before and after.
"""
from datetime import timedelta

from django.test import Client
from django.utils import timezone

from ledger.services import seller_entries_total
from orders.jobs import auto_complete_orders
from orders.models import Order
from orders.services import transition_order
from wallet.services import (
    get_wallet,
    request_payout,
)
from wallet.support import (
    WalletTestCaseBase,
    approve_payout_details,
    create_paid_order,
)


class T20PayoutHoldReleaseTests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        # First completed order provides available balance for an open payout.
        self.first_order = self.fund_seller()
        self.first_s = int(self.first_order.seller_net_s)
        self.payout = request_payout(self.seller, amount=600_000)
        # Second paid order is still pending while the payout hold is open.
        self.order = create_paid_order(
            self.buyer, self.product, quantity=1, key='t20-second-order'
        )
        self.second_s = int(self.order.seller_net_s)
        self.assertGreater(self.second_s, 0)

    def buckets_sum(self):
        wallet = get_wallet(self.seller.id)
        return wallet['pending'] + wallet['available'] + wallet['payout_hold']

    def prepare_ready(self):
        order = transition_order(
            self.order, 'accepted', actor_type='seller', actor_user_id=self.seller.id
        )
        return transition_order(
            order, 'ready_for_handover', actor_type='seller', actor_user_id=self.seller.id
        )

    def assert_completed_once(self, order):
        wallet_after = get_wallet(self.seller.id)
        self.assertEqual(wallet_after['pending'], 0)
        self.assertEqual(
            wallet_after['available'],
            self.first_s - 600_000 + self.second_s,
        )
        self.assertEqual(wallet_after['payout_hold'], 600_000)
        self.assertEqual(
            wallet_after['pending'] + wallet_after['available'] + wallet_after['payout_hold'],
            -seller_entries_total(self.seller.id),
        )
        self.assertEqual(
            Order.objects.get(pk=order.pk).order_status,
            'completed',
        )

    def test_t20_received_releases_wallet_once_while_payout_hold_open(self):
        order = self.prepare_ready()
        before = get_wallet(self.seller.id)
        other_before = get_wallet(self.other_seller.id)
        self.assertEqual(before['pending'], self.second_s)
        self.assertEqual(before['payout_hold'], 600_000)
        self.assertEqual(self.buckets_sum(), -seller_entries_total(self.seller.id))

        buyer = Client()
        buyer.force_login(self.buyer)
        response = buyer.post(f'/orders/{order.id}/received/')
        self.assertEqual(response.status_code, 302)
        self.assert_completed_once(order)

        # A repeated Received click must not move S a second time.
        snapshot = get_wallet(self.seller.id)
        buyer.post(f'/orders/{order.id}/received/')
        self.assertEqual(get_wallet(self.seller.id), snapshot)
        self.assertEqual(get_wallet(self.other_seller.id), other_before)
        self.assertEqual(self.buckets_sum(), -seller_entries_total(self.seller.id))

    def test_t20_auto_complete_releases_wallet_once_while_payout_hold_open(self):
        order = self.prepare_ready()
        Order.objects.filter(pk=order.pk).update(
            auto_complete_at=timezone.now() - timedelta(seconds=1)
        )
        before = get_wallet(self.seller.id)
        self.assertEqual(before['pending'], self.second_s)
        self.assertEqual(before['payout_hold'], 600_000)
        self.assertEqual(self.buckets_sum(), -seller_entries_total(self.seller.id))

        self.assertEqual(auto_complete_orders(), [order.id])
        self.assert_completed_once(order)

        # Running the job again is a no-op, even with another stale timestamp.
        snapshot = get_wallet(self.seller.id)
        Order.objects.filter(pk=order.pk).update(
            auto_complete_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(auto_complete_orders(), [])
        self.assertEqual(get_wallet(self.seller.id), snapshot)
        self.assertEqual(self.buckets_sum(), -seller_entries_total(self.seller.id))
