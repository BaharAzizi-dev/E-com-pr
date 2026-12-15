"""Refund model, service and ledger tests (F-13, PRD 5.3.5/5.4, T-17, T-35).

These tests drive the real mock adapter and the real ledger. A refund is only
ever ``success`` because the mock gateway said so; the ledger set is read back
from the database and must sum to zero.
"""
import os
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile
from core.models import Product, Store, User
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import post_payment_paid, seller_wallet, wallet_matches_ledger
from orders.models import Order, OrderItem, Payment
from refunds.models import Refund
from refunds.services import (
    RefundError,
    confirm_refund,
    poll_refunds,
    request_refund,
)


def make_user(phone, roles=()):
    now = timezone.now()
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO app_user(phone,display_name,status,created_at) "
            "VALUES(%s,%s,'active',%s) RETURNING id",
            [phone, phone, now],
        )
        uid = cur.fetchone()[0]
        for role in roles:
            cur.execute(
                "INSERT INTO user_role(user_id,role,status,created_at) "
                "VALUES(%s,%s,'active',%s) ON CONFLICT DO NOTHING",
                [uid, role, now],
            )
    return User.objects.get(id=uid)


class RefundTestBase(TestCase):
    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(
            name=f'Refund Cat {uuid.uuid4().hex[:8]}', is_active=True, sort_order=0
        )
        self.seller = make_user(
            '0939' + str(uuid.uuid4().int)[:7], roles=('buyer', 'seller')
        )
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Refund Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('0938' + str(uuid.uuid4().int)[:7], roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Refund Store',
            description='',
            status='active',
            delivery_instructions='اتاق ۱۰۱',
            delivery_contact='09120000000',
        )
        self.product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Refund Product',
            description='',
            price=100000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )

    def make_order(self, *, order_status='cancelled', payment_status='refund_pending',
                   amount_a=100000, commission_c=5000, seller_net_s=95000,
                   gateway_fee=1000, with_payment=True):
        token = uuid.uuid4().hex
        now = timezone.now()
        order = Order.objects.create(
            order_number=f'REF-{token}',
            buyer_id=self.buyer.id,
            store_id=self.store.id,
            seller_id=self.seller.id,
            order_status=order_status,
            payment_status=payment_status,
            settlement_status=(
                'credited' if order_status == 'completed' else 'not_applicable'
            ),
            subtotal_p=amount_a,
            buyer_fee_bps=0,
            buyer_fee_b=0,
            amount_a=amount_a,
            commission_bps=500,
            commission_c=commission_c,
            seller_net_s=seller_net_s,
            idempotency_key=f'ref-{token}',
            expires_at=now + timedelta(minutes=15),
            cancel_reason='customer_changed_mind',
            cancelled_by='buyer',
            cancelled_at=now,
        )
        OrderItem.objects.create(
            order_id=order.id,
            product_id=self.product.id,
            product_name=self.product.name,
            unit_price=self.product.price,
            quantity=1,
            line_total=self.product.price,
        )
        if with_payment:
            ref_id = f'REF-R-{token}'
            payment = Payment.objects.create(
                order_id=order.id,
                provider='mock',
                authority=f'REF-A-{token}',
                ref_id=ref_id,
                amount=amount_a,
                gateway_fee=gateway_fee,
                status='paid',
                idempotency_key=f'ref-pay-{token}',
                paid_at=now,
            )
            post_payment_paid(payment=payment, order=order)
            with connection.cursor() as cur:
                cur.execute(
                    'INSERT INTO mock_gateway.mock_transaction '
                    '(authority, order_ref, amount, callback_url, status, ref_id, fee) '
                    "VALUES (%s, %s, %s, 'http://testserver/cb', 'paid', %s, %s)",
                    [payment.authority, str(order.id), amount_a, ref_id, gateway_fee],
                )
        return order

    def ledger_entries(self, event_type, ref_id):
        tx = LedgerTransaction.objects.filter(
            event_type=event_type, ref_type='refund', ref_id=ref_id
        ).first()
        if tx is None:
            return None
        return {
            e.account: e.amount
            for e in LedgerEntry.objects.filter(tx_id=tx.id)
        }


class RefundSuccessTests(RefundTestBase):
    def test_success_marks_refunded_and_posts_the_prd_entries(self):
        order = self.make_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            refund = request_refund(order, reason='customer_changed_mind')

        order.refresh_from_db()
        self.assertEqual(refund.status, 'success')
        self.assertTrue(refund.provider_ref)
        self.assertEqual(refund.amount, 100000)
        self.assertEqual(refund.idempotency_key, f'order:{order.id}:full')
        self.assertEqual(order.payment_status, 'refunded')
        self.assertEqual(order.settlement_status, 'not_applicable')

        entries = self.ledger_entries('refund_before_completion', refund.id)
        self.assertEqual(
            entries,
            {
                'gateway_cash': -100000,
                'seller_pending': 95000,
                'platform_fees_pending': 5000,
            },
        )
        self.assertEqual(sum(entries.values()), 0)
        # BR-38: the gateway fee expense entry from the paid event is untouched
        # and the net gateway cash is exactly -G.
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM ledger_entry WHERE account = 'gateway_cash'"
            )
            self.assertEqual(cur.fetchone()[0], -1000)
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM ledger_entry "
                "WHERE account = 'gateway_fee_expense'"
            )
            self.assertEqual(cur.fetchone()[0], 1000)
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM ledger_entry "
                "WHERE account IN ('platform_fees_pending','platform_fees_earned')"
            )
            self.assertEqual(cur.fetchone()[0], 0)

        self.assertEqual(seller_wallet(self.seller.id)['pending'], 0)
        self.assertTrue(wallet_matches_ledger(self.seller.id))

    def test_second_request_creates_one_row_and_one_ledger_set(self):
        order = self.make_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            first = request_refund(order, reason='first')
            second = request_refund(order, reason='second')
        self.assertEqual(first.id, second.id)
        self.assertEqual(Refund.objects.filter(order_id=order.id).count(), 1)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='refund_before_completion', ref_type='refund', ref_id=first.id
            ).count(),
            1,
        )

    def test_confirm_twice_posts_one_ledger_set(self):
        order = self.make_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            refund = request_refund(order, reason='r')
        confirm_refund(refund.id, refund.provider_ref)
        confirm_refund(refund.id, refund.provider_ref)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='refund_before_completion', ref_type='refund', ref_id=refund.id
            ).count(),
            1,
        )

    def test_completed_order_cannot_be_refunded(self):
        order = self.make_order(order_status='completed', payment_status='paid')
        with self.assertRaises(RefundError):
            request_refund(order, reason='late')
        self.assertFalse(Refund.objects.filter(order_id=order.id).exists())


class RefundModesTests(RefundTestBase):
    def test_delayed_stays_pending_then_poll_confirms(self):
        order = self.make_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'delayed'}):
            refund = request_refund(order, reason='r')
        order.refresh_from_db()
        self.assertEqual(refund.status, 'pending')
        self.assertIsNone(refund.provider_ref)
        self.assertEqual(order.payment_status, 'refund_pending')
        self.assertIsNone(self.ledger_entries('refund_before_completion', refund.id))

        # Let the mock's scheduled confirmation moment pass, then poll. The
        # refund row is older than the threshold and the gateway reports truth.
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE mock_gateway.mock_transaction SET refunded_at = now() - interval '1 second' "
                'WHERE ref_id = (SELECT ref_id FROM payment WHERE order_id = %s)',
                [order.id],
            )
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'delayed'}):
            result = poll_refunds(
                now=timezone.now() + timedelta(seconds=61), threshold_seconds=0
            )
        self.assertEqual(result['finished'], [refund.id])
        refund.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(refund.status, 'success')
        self.assertTrue(refund.provider_ref)
        self.assertEqual(order.payment_status, 'refunded')
        entries = self.ledger_entries('refund_before_completion', refund.id)
        self.assertEqual(sum(entries.values()), 0)

    def test_fail_mode_marks_refund_failed_without_a_ledger_set(self):
        order = self.make_order()
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'fail'}):
            refund = request_refund(order, reason='r')
        order.refresh_from_db()
        self.assertEqual(refund.status, 'failed')
        self.assertEqual(order.payment_status, 'refund_failed')
        self.assertIsNone(self.ledger_entries('refund_before_completion', refund.id))
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM refund WHERE order_id = %s AND status = 'failed'",
                [order.id],
            )
            self.assertEqual(cur.fetchone()[0], 1)
