"""PRD 3.2 money math tests (BR-25, shared cart/checkout implementation)."""
import itertools

from django.test import TestCase

from cart.services import _money_breakdown
from core.money import (
    amount_a,
    breakdown,
    buyer_fee_b,
    commission_c,
    invariant_holds,
    round_half_up_bps,
    seller_net_s,
)


class RoundHalfUpTests(TestCase):
    def test_round_half_up_is_half_up_not_bankers(self):
        # (x*y + 5000) // 10000: exactly .5 rounds away from zero (BR-25).
        self.assertEqual(round_half_up_bps(1, 5000), 1)      # 0.5 -> 1
        self.assertEqual(round_half_up_bps(1, 4999), 0)      # 0.4999 -> 0
        self.assertEqual(round_half_up_bps(3, 5000), 2)      # 1.5 -> 2
        self.assertEqual(round_half_up_bps(1, 15000), 2)     # 1.5 -> 2
        self.assertEqual(round_half_up_bps(1, 14999), 1)     # 1.4999 -> 1

    def test_no_floats_anywhere(self):
        # 0.1 + 0.2 style drift must be impossible: integer arithmetic only.
        p = 1_234_567
        expected = (p * 123 + 5000) // 10000
        self.assertEqual(round_half_up_bps(p, 123), expected)
        self.assertIsInstance(round_half_up_bps(p, 123), int)


class PrdWorkedExampleTests(TestCase):
    """PRD 3.2 worked example: P = 1,200,000, r = 500."""

    def test_defaults_b_zero(self):
        snap = breakdown(1_200_000, buyer_fee_bps=0, commission_bps=500)
        self.assertEqual(snap['subtotal_p'], 1_200_000)
        self.assertEqual(snap['buyer_fee_bps'], 0)
        self.assertEqual(snap['buyer_fee_b'], 0)
        self.assertEqual(snap['amount_a'], 1_200_000)
        self.assertEqual(snap['commission_bps'], 500)
        self.assertEqual(snap['commission_c'], 60_000)
        self.assertEqual(snap['seller_net_s'], 1_140_000)

    def test_with_one_percent_buyer_fee(self):
        snap = breakdown(1_200_000, buyer_fee_bps=100, commission_bps=500)
        self.assertEqual(snap['buyer_fee_b'], 12_000)
        self.assertEqual(snap['amount_a'], 1_212_000)
        self.assertEqual(snap['commission_c'], 60_000)
        self.assertEqual(snap['seller_net_s'], 1_140_000)

    def test_small_order_rounding_remainder_goes_to_platform(self):
        # P = 999, r = 500 -> C = round(49.95) = 50, S = 999 - 50 = 949.
        self.assertEqual(commission_c(999, 500), 50)
        self.assertEqual(seller_net_s(999, 50), 949)


class InvariantTests(TestCase):
    def test_invariant_holds_for_every_price_and_rate_combination(self):
        prices = [0, 1, 999, 100_000, 1_200_000, 999_999_999]
        rates = [0, 1, 100, 500, 2500, 10_000]
        for p, r, b in itertools.product(prices, rates, rates):
            snap = breakdown(p, buyer_fee_bps=b, commission_bps=r)
            with self.subTest(p=p, r=r, b=b):
                self.assertTrue(
                    invariant_holds(
                        snap['amount_a'],
                        snap['seller_net_s'],
                        snap['commission_c'],
                        snap['buyer_fee_b'],
                    ),
                    snap,
                )

    def test_invariant_holds_by_construction_for_the_prd_example(self):
        p, bps, r = 1_200_000, 100, 500
        b = buyer_fee_b(p, bps)
        c = commission_c(p, r)
        s = seller_net_s(p, c)
        a = amount_a(p, b)
        self.assertEqual(a, s + c + b)  # 1,212,000 = 1,140,000 + 60,000 + 12,000

    def test_invariant_holds_detects_a_corrupt_snapshot(self):
        # Validation helper for rows loaded from the DB (used by checkout).
        self.assertFalse(invariant_holds(100, 90, 5, 4))   # 99 != 100
        self.assertTrue(invariant_holds(100, 90, 5, 5))


class CommissionClampTests(TestCase):
    def test_commission_never_exceeds_the_subtotal(self):
        # C <= P (PRD 3.2): a silly rate on a tiny subtotal clamps, not negates.
        self.assertEqual(commission_c(100, 10_000), 100)   # 100% -> C = P
        self.assertEqual(seller_net_s(100, 100), 0)

    def test_c_min_is_a_floor(self):
        self.assertEqual(commission_c(100_000, 0, c_min=5_000), 5_000)
        self.assertEqual(commission_c(100_000, 500, c_min=5_000), 5_000)
        self.assertEqual(commission_c(10_000, 500, c_min=50_000), 10_000)  # clamped to P


class CartSharesTheSameMathTests(TestCase):
    def test_cart_breakdown_matches_the_shared_implementation(self):
        # The cart and checkout must never disagree: one implementation.
        # `_money_breakdown` reads buyer_fee_bps from settings (default 0).
        for p in [0, 1, 999, 100_000, 1_200_000]:
            cart_bps, cart_b, cart_a = _money_breakdown(p)
            with self.subTest(p=p):
                self.assertEqual(cart_bps, 0)  # default system setting
                self.assertEqual(cart_b, buyer_fee_b(p, cart_bps))
                self.assertEqual(cart_a, amount_a(p, cart_b))
