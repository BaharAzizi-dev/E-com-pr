"""Ledger tests (F-14, PRD 5.4, T-18, AC-08).

The ledger is the money source of truth. These tests post through the real
service against the real (unmanaged) tables and assert the PRD 5.4 entries,
zero sums, seller isolation and append-only behaviour. Completion, payout and
refund postings belong to Phase 6/7 and are not faked here.
"""
import uuid
from datetime import timedelta

from django.db import DatabaseError, connection, transaction
from django.test import TestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile
from core.models import Store
from core.money import breakdown, invariant_holds
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import (
    LedgerError,
    _write_transaction,
    ledger_is_balanced,
    post_payment_paid,
    seller_entries_total,
    seller_wallet,
    wallet_matches_ledger,
)
from orders.models import Order, Payment
from orders.tests import make_user
from payments import mock_service
from payments.tests_callback import CallbackTestBase


def make_order(*, buyer, store, seller, snapshot, expires_at=None):
    token = uuid.uuid4().hex
    return Order.objects.create(
        order_number=f'LEDGER-{token}',
        buyer_id=buyer.id,
        store_id=store.id,
        seller_id=seller.id,
        order_status='pending_payment',
        payment_status='initiated',
        settlement_status='not_applicable',
        subtotal_p=snapshot['subtotal_p'],
        buyer_fee_bps=snapshot['buyer_fee_bps'],
        buyer_fee_b=snapshot['buyer_fee_b'],
        amount_a=snapshot['amount_a'],
        commission_bps=snapshot['commission_bps'],
        commission_c=snapshot['commission_c'],
        seller_net_s=snapshot['seller_net_s'],
        idempotency_key=f'ledger-{token}',
        expires_at=expires_at or timezone.now() + timedelta(minutes=15),
    )


def make_paid_payment(order, amount, fee):
    token = uuid.uuid4().hex
    return Payment.objects.create(
        order_id=order.id,
        provider='mock',
        authority=f'LEDGER-A-{token}',
        ref_id=f'LEDGER-R-{token}',
        amount=amount,
        gateway_fee=fee,
        status='paid',
        idempotency_key=f'ledger-pay-{token}',
        paid_at=timezone.now(),
    )


class LedgerTestBase(TestCase):
    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(
            name='Ledger Cat', is_active=True, sort_order=0
        )
        self.seller = make_user('09170000001', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Ledger Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09170000002', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Ledger Store',
            description='',
            status='active',
        )

    def post(self, *, subtotal, buyer_fee_bps, commission_bps=500):
        snapshot = breakdown(subtotal, buyer_fee_bps, commission_bps)
        order = make_order(
            buyer=self.buyer,
            store=self.store,
            seller=self.seller,
            snapshot=snapshot,
        )
        fee = mock_service.mock_fee(snapshot['amount_a'])
        payment = make_paid_payment(order, snapshot['amount_a'], fee)
        tx = post_payment_paid(payment=payment, order=order)
        return snapshot, order, payment, tx

    @staticmethod
    def entry_map(tx):
        return {
            entry.account: entry.amount
            for entry in LedgerEntry.objects.filter(tx_id=tx.id)
        }


class T18CommissionLedgerTests(LedgerTestBase):
    """T-18: 20 boundary amounts with b = 0 and b > 0."""

    BOUNDARIES = (
        1, 2, 3, 50, 99, 100, 999, 1_000, 1_001, 4_999,
        5_000, 5_001, 9_999, 10_000, 10_001, 99_999,
        100_000, 100_001, 1_199_999, 1_200_000,
    )

    def test_t18_commission_math_and_ledger_sum_for_20_boundaries(self):
        """Every boundary keeps A = P + B, A = S + C + B and a zero-sum ledger."""
        self.assertEqual(len(self.BOUNDARIES), 20)
        checked = 0
        for buyer_fee_bps in (0, 100):
            for subtotal in self.BOUNDARIES:
                with self.subTest(subtotal=subtotal, buyer_fee_bps=buyer_fee_bps):
                    snapshot, order, _payment, tx = self.post(
                        subtotal=subtotal, buyer_fee_bps=buyer_fee_bps
                    )
                    p = snapshot['subtotal_p']
                    b = snapshot['buyer_fee_b']
                    c = snapshot['commission_c']
                    s = snapshot['seller_net_s']
                    a = snapshot['amount_a']

                    self.assertEqual(a, p + b)
                    self.assertTrue(invariant_holds(a, s, c, b))
                    self.assertEqual(s + c, p)
                    self.assertEqual(
                        c, (p * 500 + 5_000) // 10_000
                    )
                    self.assertEqual(s, p - c)
                    self.assertLessEqual(c, p)

                    entries = self.entry_map(tx)
                    fee = mock_service.mock_fee(a)
                    self.assertEqual(sum(entries.values()), 0)
                    self.assertEqual(len(entries), len(LedgerEntry.objects.filter(tx_id=tx.id)))
                    self.assertEqual(entries.get('gateway_cash', 0), a - fee)
                    if fee:
                        self.assertEqual(entries['gateway_fee_expense'], fee)
                    self.assertEqual(entries.get('seller_pending', 0), -s)
                    expected_fees = -(c + b)
                    if expected_fees:
                        self.assertEqual(entries['platform_fees_pending'], expected_fees)
                    self.assertTrue(ledger_is_balanced())
                    self.assertEqual(order.seller_id, self.seller.id)
                    seller_line = LedgerEntry.objects.get(
                        tx_id=tx.id, account='seller_pending'
                    )
                    self.assertEqual(seller_line.seller_id, self.seller.id)
                    checked += 1
        self.assertEqual(checked, 40)

    def test_t18_rounding_remainder_goes_to_the_platform(self):
        # P = 999, r = 500 -> C = 50 (49.95 rounds half up), S = 949 = P - C.
        snapshot, _order, _payment, _tx = self.post(subtotal=999, buyer_fee_bps=0)
        self.assertEqual(snapshot['commission_c'], 50)
        self.assertEqual(snapshot['seller_net_s'], 949)
        self.assertEqual(
            snapshot['seller_net_s'] + snapshot['commission_c'], 999
        )


class Ac08WorkedExampleTests(CallbackTestBase):
    """AC-08 worked example through the real checkout + paid event."""

    def test_ac08_prd_worked_example_and_zero_sum_entries(self):
        self.product.price = 1_200_000
        self.product.save(update_fields=['price'])
        result = self.start_checkout()
        self.pay(result, 'S1', follow=True)

        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.subtotal_p, 1_200_000)
        self.assertEqual(order.buyer_fee_b, 0)
        self.assertEqual(order.amount_a, 1_200_000)
        self.assertEqual(order.commission_c, 60_000)
        self.assertEqual(order.seller_net_s, 1_140_000)

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.gateway_fee, 12_000)
        platform_net_n = order.commission_c + order.buyer_fee_b - payment.gateway_fee
        self.assertEqual(platform_net_n, 48_000)

        tx = LedgerTransaction.objects.get(event_type='payment_paid', ref_id=order.id)
        entries = {
            entry.account: entry.amount
            for entry in LedgerEntry.objects.filter(tx_id=tx.id)
        }
        self.assertEqual(entries, {
            'gateway_cash': 1_188_000,
            'gateway_fee_expense': 12_000,
            'seller_pending': -1_140_000,
            'platform_fees_pending': -60_000,
        })
        self.assertEqual(sum(entries.values()), 0)

        wallet = seller_wallet(order.seller_id)
        self.assertEqual(wallet['pending'], 1_140_000)
        self.assertEqual(wallet['available'], 0)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertTrue(wallet_matches_ledger(order.seller_id))

    def test_ac08_changing_commission_rate_keeps_earlier_snapshots(self):
        self.product.price = 1_200_000
        self.product.save(update_fields=['price'])
        result = self.start_checkout()
        self.pay(result, 'S1', follow=True)
        before = Order.objects.get(pk=result.order.id)
        before_entries = self.entry_map(before.id)

        with connection.cursor() as cur:
            cur.execute(
                "UPDATE system_setting SET value_int = 700 WHERE key = 'commission_bps'"
            )

        after = Order.objects.get(pk=result.order.id)
        self.assertEqual(after.commission_bps, 500)
        self.assertEqual(after.commission_c, 60_000)
        self.assertEqual(after.seller_net_s, 1_140_000)
        self.assertEqual(self.entry_map(before.id), before_entries)

    @staticmethod
    def entry_map(order_id):
        tx = LedgerTransaction.objects.get(event_type='payment_paid', ref_id=order_id)
        return {
            entry.account: entry.amount
            for entry in LedgerEntry.objects.filter(tx_id=tx.id)
        }


class LedgerIntegrityTests(LedgerTestBase):
    def test_a_not_equal_s_plus_c_plus_b_is_rejected_before_writing(self):
        snapshot = breakdown(150_000, 0, 500)
        order = make_order(
            buyer=self.buyer, store=self.store, seller=self.seller, snapshot=snapshot
        )
        payment = make_paid_payment(order, snapshot['amount_a'], 1_500)
        # Tamper in memory only: the stored row still satisfies the DB CHECK,
        # which is exactly what the service must not trust blindly.
        order.seller_net_s += 1
        with self.assertRaises(LedgerError):
            post_payment_paid(payment=payment, order=order)
        self.assertEqual(LedgerTransaction.objects.count(), 0)
        self.assertEqual(LedgerEntry.objects.count(), 0)

    def test_an_unbalanced_transaction_is_rejected(self):
        with self.assertRaises(LedgerError):
            _write_transaction(
                event_type='admin_adjustment',
                ref_type='adjustment',
                ref_id=1,
                description='bad test posting',
                entries=[
                    ('gateway_cash', None, 100),
                    ('platform_adjustments', None, -99),
                ],
            )
        self.assertEqual(LedgerTransaction.objects.count(), 0)

    def test_posting_the_same_business_event_twice_is_idempotent(self):
        _snapshot, order, payment, tx = self.post(subtotal=150_000, buyer_fee_bps=0)
        again = post_payment_paid(payment=payment, order=order)
        self.assertEqual(again.id, tx.id)
        self.assertEqual(LedgerTransaction.objects.count(), 1)
        self.assertEqual(LedgerEntry.objects.filter(tx_id=tx.id).count(), 4)
        self.assertTrue(ledger_is_balanced())

    def test_ledger_rows_are_append_only(self):
        _snapshot, _order, _payment, tx = self.post(
            subtotal=150_000, buyer_fee_bps=0
        )
        entry = LedgerEntry.objects.filter(tx_id=tx.id).first()
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                'UPDATE ledger_entry SET amount = amount + 1 WHERE id = %s',
                [entry.id],
            )
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute('DELETE FROM ledger_entry WHERE id = %s', [entry.id])
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                "UPDATE ledger_transaction SET description = 'x' WHERE id = %s",
                [tx.id],
            )
        self.assertEqual(LedgerEntry.objects.filter(tx_id=tx.id).count(), 4)

    def test_seller_wallet_is_isolated_from_another_seller(self):
        snapshot, order, _payment, _tx = self.post(
            subtotal=150_000, buyer_fee_bps=0
        )
        other = make_user('09170000003', roles=('buyer', 'seller'))
        self.assertEqual(seller_entries_total(other.id), 0)
        self.assertEqual(seller_wallet(other.id)['pending'], 0)
        self.assertEqual(seller_wallet(order.seller_id)['pending'], snapshot['seller_net_s'])
