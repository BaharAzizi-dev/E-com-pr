"""Shared money math for cart and checkout (PRD 3.2, BR-25).

Every amount is an **integer rial**; every rate is **basis points** (1% = 100 bps).
Rounding is round-half-up with integer arithmetic only:

    round_half_up(x * y / 10000) = (x * y + 5000) // 10000

Sellers are paid by subtraction (``S = P - C``) so any rounding remainder goes to
the platform, and every order must satisfy the invariant ``A = S + C + B``
(a transaction violating it is rejected).

This module is the single implementation: ``cart.services`` and the Phase 4
checkout service both call it, so the cart display and the stored order can
never disagree.
"""

# round_half_up(x * y / 10000) = (x * y + 5000) // 10000
_BPS_DIVISOR = 10_000
_HALF = 5_000


def round_half_up_bps(amount, bps):
    """``round_half_up(amount * bps / 10000)`` without floats."""
    return (amount * bps + _HALF) // _BPS_DIVISOR


def buyer_fee_b(subtotal_p, buyer_fee_bps):
    """``B = round_half_up(P * b / 10000)`` (PRD 3.2)."""
    return round_half_up_bps(subtotal_p, buyer_fee_bps)


def commission_c(subtotal_p, commission_bps, c_min=0):
    """``C = max(round_half_up(P * r / 10000), C_min)`` clamped to ``C <= P``.

    ``C_min`` defaults to 0. The clamp keeps the PRD 3.2 constraint ``C <= P``
    true even for a misconfigured rate on a tiny subtotal.
    """
    c = max(round_half_up_bps(subtotal_p, commission_bps), int(c_min))
    return min(c, subtotal_p)


def seller_net_s(subtotal_p, commission_c_value):
    """``S = P - C``: computed by subtraction so remainders go to the platform."""
    return subtotal_p - commission_c_value


def amount_a(subtotal_p, buyer_fee_b_value):
    """``A = P + B``: the amount the buyer pays."""
    return subtotal_p + buyer_fee_b_value


def invariant_holds(amount_a_value, seller_net_s_value, commission_c_value, buyer_fee_b_value):
    """``A = S + C + B`` — a transaction violating this must be rejected."""
    return amount_a_value == seller_net_s_value + commission_c_value + buyer_fee_b_value


def breakdown(subtotal_p, buyer_fee_bps, commission_bps, c_min=0):
    """Compute the full PRD 3.2 snapshot ``P b B A r C S`` as one dict.

    ``A = S + C + B`` holds by construction here (``S = P - C`` and
    ``A = P + B``); use :func:`invariant_holds` to validate values loaded from
    the database before acting on them.
    """
    p = int(subtotal_p)
    bps = int(buyer_fee_bps)
    r = int(commission_bps)
    b = buyer_fee_b(p, bps)
    c = commission_c(p, r, c_min)
    s = seller_net_s(p, c)
    a = amount_a(p, b)
    return {
        'subtotal_p': p,
        'buyer_fee_bps': bps,
        'buyer_fee_b': b,
        'amount_a': a,
        'commission_bps': r,
        'commission_c': c,
        'seller_net_s': s,
    }
