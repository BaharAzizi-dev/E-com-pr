"""Phase 7 cancellation rules, refund flow and admin queue (F-13, PRD 7.5).

Covers T-13, T-14, T-15, T-16, T-17, T-35, AC-07, AC-08 and AC-09 through the
real HTTP views, the real state machine, the real refund service and the mock
gateway adapter. No money state is ever assumed: ``refunded`` only appears in
the database because the adapter confirmed it.
"""
import os
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import Client, TestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile, StockMovement
from core.models import AuditLog, Product, Store
from inventory.models import StockReservation
from inventory.services import commit_reservation, reserve_order_lines
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import post_payment_paid, seller_wallet, wallet_matches_ledger
from orders.jobs import enforce_seller_sla
from orders.models import Order, OrderItem, Payment
from refunds.models import Refund
from refunds.services import (
    poll_refunds,
    process_refund_pending_orders,
)
from refunds.tests import make_user

PAID_STATUSES = frozenset(
    {'awaiting_seller', 'accepted', 'ready_for_handover', 'completed'}
)


class RefundFlowTestBase(TestCase):
    """A seller/store/product, buyer, other buyer and admin on PostgreSQL."""

    def setUp(self):
        now = timezone.now()
        token = uuid.uuid4().int
        self.category = Category.objects.create(
            name=f'Flow Cat {uuid.uuid4().hex[:8]}', is_active=True, sort_order=0
        )
        self.seller = make_user(
            '0939' + str(token)[:7], roles=('buyer', 'seller')
        )
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Flow Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('0938' + str(token)[-7:], roles=('buyer',))
        self.other_buyer = make_user(
            '0937' + str(uuid.uuid4().int)[:7], roles=('buyer',)
        )
        self.admin = make_user(
            '0900' + str(uuid.uuid4().int)[:7], roles=('admin',)
        )
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Flow Store',
            description='',
            status='active',
            delivery_instructions='اتاق ۳۰۲، طبقه سوم',
            delivery_contact='09121112233',
        )
        self.product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Flow Product',
            description='',
            price=1200000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )

    def login(self, user):
        client = Client()
        client.force_login(user)
        return client

    def make_order(
        self, *, status='awaiting_seller', buyer=None, with_reservation=False,
        refund_pending=False, sla_deadline_at=None, auto_complete_at=None,
    ):
        buyer = buyer or self.buyer
        token = uuid.uuid4().hex
        now = timezone.now()
        paid = status in PAID_STATUSES or refund_pending
        if paid:
            payment_status = 'refund_pending' if refund_pending else 'paid'
        else:
            payment_status = 'none'
        if status == 'completed':
            settlement = 'credited'
        elif status in ('awaiting_seller', 'accepted', 'ready_for_handover'):
            settlement = 'held'
        else:
            settlement = 'not_applicable'
        order = Order.objects.create(
            order_number=f'FLOW-{token}',
            buyer_id=buyer.id,
            store_id=self.store.id,
            seller_id=self.seller.id,
            order_status=status,
            payment_status=payment_status,
            settlement_status=settlement,
            subtotal_p=1200000,
            buyer_fee_bps=0,
            buyer_fee_b=0,
            amount_a=1200000,
            commission_bps=500,
            commission_c=60000,
            seller_net_s=1140000,
            idempotency_key=f'flow-{token}',
            cancel_reason=(
                'render_test' if status in ('cancelled', 'rejected') else None
            ),
            cancelled_by=(
                'system' if status in ('cancelled', 'rejected') else None
            ),
            expires_at=now + timedelta(minutes=15),
            paid_at=now if paid else None,
            accepted_at=(
                now if status in ('accepted', 'ready_for_handover', 'completed')
                else None
            ),
            ready_at=(
                now if status in ('ready_for_handover', 'completed') else None
            ),
            completed_at=now if status == 'completed' else None,
            sla_deadline_at=(
                sla_deadline_at
                if sla_deadline_at is not None
                else (now + timedelta(hours=12) if status == 'awaiting_seller' else None)
            ),
            auto_complete_at=(
                auto_complete_at
                if auto_complete_at is not None
                else (now + timedelta(hours=48) if status == 'ready_for_handover' else None)
            ),
        )
        item = OrderItem.objects.create(
            order_id=order.id,
            product_id=self.product.id,
            product_name=self.product.name,
            unit_price=self.product.price,
            quantity=1,
            line_total=self.product.price,
        )
        if paid:
            ref_id = f'FLOW-R-{token}'
            payment = Payment.objects.create(
                order_id=order.id,
                provider='mock',
                authority=f'FLOW-A-{token}',
                ref_id=ref_id,
                amount=order.amount_a,
                gateway_fee=12000,
                status='paid',
                idempotency_key=f'flow-pay-{token}',
                paid_at=now,
            )
            post_payment_paid(payment=payment, order=order)
            with connection.cursor() as cur:
                cur.execute(
                    'INSERT INTO mock_gateway.mock_transaction '
                    '(authority, order_ref, amount, callback_url, status, ref_id, fee) '
                    "VALUES (%s, %s, %s, 'http://testserver/cb', 'paid', %s, %s)",
                    [payment.authority, str(order.id), order.amount_a, ref_id, 12000],
                )
        if with_reservation:
            reservation = reserve_order_lines(
                [{'order_item_id': item.id, 'product_id': self.product.id, 'quantity': 1}],
            )[0]
            commit_reservation(reservation.id)
        return order

    def refund_ledger_entries(self, refund_id):
        tx = LedgerTransaction.objects.filter(
            event_type='refund_before_completion',
            ref_type='refund', ref_id=refund_id,
        ).first()
        if tx is None:
            return None
        return {
            entry.account: entry.amount
            for entry in LedgerEntry.objects.filter(tx_id=tx.id)
        }

    def refund_tx_count(self, refund_id):
        return LedgerTransaction.objects.filter(
            event_type='refund_before_completion',
            ref_type='refund', ref_id=refund_id,
        ).count()


class BuyerCancellationRuleTests(RefundFlowTestBase):
    def test_buyer_cancels_pending_payment_free_without_a_refund_row(self):
        order = self.make_order(status='pending_payment')
        response = self.login(self.buyer).post(
            f'/orders/{order.id}/cancel/', {'reason': 'منصرف شدم'}
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.payment_status, 'none')
        self.assertEqual(order.settlement_status, 'not_applicable')
        self.assertEqual(order.cancelled_by, 'buyer')
        self.assertEqual(order.cancel_reason, 'منصرف شدم')
        self.assertFalse(Refund.objects.filter(order_id=order.id).exists())
        audit = AuditLog.objects.get(action='order.cancelled', target_id=order.id)
        self.assertEqual(audit.actor_user_id, self.buyer.id)
        self.assertEqual(audit.reason, 'منصرف شدم')
        with connection.cursor() as cur:
            cur.execute(
                'SELECT from_status, to_status, actor_type, actor_user_id, reason '
                'FROM order_status_history WHERE order_id=%s ORDER BY id',
                [order.id],
            )
            self.assertEqual(
                cur.fetchall(),
                [('pending_payment', 'cancelled', 'buyer', self.buyer.id, 'منصرف شدم')],
            )

    def test_buyer_cancel_reason_is_optional(self):
        order = self.make_order(status='pending_payment')
        response = self.login(self.buyer).post(f'/orders/{order.id}/cancel/', {})
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        # The buyer's reason is optional to type, but the row still records
        # who cancelled and a non-null reason (DB cancel_needs_reason).
        self.assertEqual(order.cancel_reason, 'buyer_cancelled')
        self.assertEqual(order.cancelled_by, 'buyer')
        audit = AuditLog.objects.get(action='order.cancelled', target_id=order.id)
        self.assertEqual(audit.reason, 'buyer_cancelled')

    def test_buyer_cancels_awaiting_seller_for_a_full_refund_and_zero_commission(self):
        order = self.make_order(status='awaiting_seller', with_reservation=True)
        response = self.login(self.buyer).post(
            f'/orders/{order.id}/cancel/', {'reason': 'نیازی ندارم'}
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.payment_status, 'refunded')
        self.assertEqual(order.settlement_status, 'not_applicable')
        self.assertEqual(order.cancelled_by, 'buyer')
        # Stock returned automatically before handover (PRD 7.5).
        self.assertEqual(self.product.stock_on_hand, 5)
        reservation = StockReservation.objects.get(order_item_id=order.items.get().id)
        self.assertEqual(reservation.status, 'released')
        self.assertEqual(
            StockMovement.objects.filter(movement_type='return').count(), 1
        )

        refund = Refund.objects.get(order_id=order.id)
        self.assertEqual(refund.status, 'success')
        self.assertEqual(refund.amount, 1200000)
        self.assertTrue(refund.provider_ref)
        self.assertEqual(refund.idempotency_key, f'order:{order.id}:full')
        entries = self.refund_ledger_entries(refund.id)
        self.assertEqual(
            entries,
            {
                'gateway_cash': -1200000,
                'seller_pending': 1140000,
                'platform_fees_pending': 60000,
            },
        )
        self.assertEqual(sum(entries.values()), 0)
        # BR-38: gateway fee expense stays; BR-39: no commission earned.
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM ledger_entry WHERE account='gateway_fee_expense'"
            )
            self.assertEqual(cur.fetchone()[0], 12000)
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM ledger_entry "
                "WHERE account='platform_fees_earned'"
            )
            self.assertEqual(cur.fetchone()[0], 0)
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM ledger_entry "
                "WHERE account IN ('platform_fees_pending','platform_fees_earned')"
            )
            self.assertEqual(cur.fetchone()[0], 0)
        wallet = seller_wallet(self.seller.id)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['available'], 0)
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        self.assertTrue(
            AuditLog.objects.filter(
                action='refund.confirmed', target_type='refund', target_id=refund.id
            ).exists()
        )

    def test_buyer_cannot_cancel_after_accepted_or_ready_or_completed(self):
        for status in ('accepted', 'ready_for_handover', 'completed'):
            order = self.make_order(status=status)
            response = self.login(self.buyer).post(
                f'/orders/{order.id}/cancel/', {'reason': 'می‌خواهم'}
            )
            self.assertEqual(response.status_code, 409, status)
            order.refresh_from_db()
            self.assertEqual(order.order_status, status)
            self.assertEqual(order.payment_status, 'paid')
            self.assertFalse(Refund.objects.filter(order_id=order.id).exists())
            self.assertTrue(
                AuditLog.objects.filter(
                    action='order.transition_rejected', target_id=order.id
                ).exists()
            )

    def test_buyer_cannot_cancel_another_buyers_order(self):
        order = self.make_order(status='awaiting_seller')
        response = self.login(self.other_buyer).post(
            f'/orders/{order.id}/cancel/', {'reason': 'x'}
        )
        self.assertEqual(response.status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertFalse(Refund.objects.filter(order_id=order.id).exists())

    def test_buyer_detail_shows_cancel_only_where_allowed_and_points_to_seller_after_accept(self):
        client = self.login(self.buyer)
        pending = self.make_order(status='pending_payment')
        awaiting = self.make_order(status='awaiting_seller')
        accepted = self.make_order(status='accepted')
        ready = self.make_order(status='ready_for_handover')
        completed = self.make_order(status='completed')

        for order in (pending, awaiting):
            body = client.get(f'/orders/{order.id}/').content.decode()
            self.assertIn(f'/orders/{order.id}/cancel/', body)
        accepted_body = client.get(f'/orders/{accepted.id}/').content.decode()
        self.assertNotIn(f'/orders/{accepted.id}/cancel/', accepted_body)
        self.assertIn('تماس فروشنده', accepted_body)
        self.assertIn('09121112233', accepted_body)
        self.assertIn('هماهنگ', accepted_body)
        for order in (ready, completed):
            body = client.get(f'/orders/{order.id}/').content.decode()
            self.assertNotIn(f'/orders/{order.id}/cancel/', body)
            self.assertNotIn('هماهنگ', body)

    def test_checkout_states_the_gateway_fee_is_not_refunded(self):
        from cart.services import add_to_cart

        add_to_cart(self.buyer.id, self.product.id)
        response = self.login(self.buyer).get('/checkout/')
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('کارمزد درگاه پرداخت بازپرداخت نمی‌شود', body)
        self.assertIn('بازپرداخت فقط کامل است', body)


class SellerAndAdminCancellationTests(RefundFlowTestBase):
    def test_seller_cancel_after_accept_requires_a_reason_and_refunds(self):
        order = self.make_order(status='accepted')
        client = self.login(self.seller)
        response = client.post(
            f'/sell/orders/{order.id}/cancel/', {'reason': '  '}
        )
        self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'accepted')
        self.assertFalse(Refund.objects.filter(order_id=order.id).exists())

        response = client.post(
            f'/sell/orders/{order.id}/cancel/', {'reason': 'ناموجود شد'}
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.payment_status, 'refunded')
        self.assertEqual(order.cancelled_by, 'seller')
        self.assertEqual(order.cancel_reason, 'ناموجود شد')
        refund = Refund.objects.get(order_id=order.id)
        self.assertEqual(refund.status, 'success')
        entries = self.refund_ledger_entries(refund.id)
        self.assertEqual(sum(entries.values()), 0)
        self.assertEqual(entries['gateway_cash'], -1200000)
        audit = AuditLog.objects.get(action='order.cancelled', target_id=order.id)
        self.assertEqual(audit.actor_user_id, self.seller.id)
        self.assertEqual(audit.reason, 'ناموجود شد')

    def test_seller_cannot_cancel_while_awaiting_acceptance(self):
        order = self.make_order(status='awaiting_seller')
        response = self.login(self.seller).post(
            f'/sell/orders/{order.id}/cancel/', {'reason': 'x'}
        )
        self.assertEqual(response.status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertFalse(Refund.objects.filter(order_id=order.id).exists())

    def test_seller_reject_returns_stock_then_poll_refunds_and_reverses_commission(self):
        order = self.make_order(status='awaiting_seller', with_reservation=True)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 4)
        response = self.login(self.seller).post(
            f'/sell/orders/{order.id}/reject/', {'reason': 'ناموجود شد'}
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.order_status, 'rejected')
        self.assertEqual(order.payment_status, 'refund_pending')
        self.assertEqual(self.product.stock_on_hand, 5)
        self.assertFalse(Refund.objects.filter(order_id=order.id).exists())

        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            first = poll_refunds(threshold_seconds=0)
        self.assertEqual(len(first['started']), 1)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'refunded')
        refund = Refund.objects.get(order_id=order.id)
        self.assertEqual(refund.status, 'success')
        entries = self.refund_ledger_entries(refund.id)
        self.assertEqual(sum(entries.values()), 0)
        self.assertEqual(self.refund_tx_count(refund.id), 1)
        self.assertEqual(seller_wallet(self.seller.id)['pending'], 0)
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM ledger_entry "
                "WHERE account IN ('platform_fees_pending','platform_fees_earned')"
            )
            self.assertEqual(cur.fetchone()[0], 0)

        # A second run changes nothing: one row, one ledger set (T-17).
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            second = poll_refunds(threshold_seconds=0)
        self.assertEqual(second['started'], [])
        self.assertEqual(second['finished'], [])
        self.assertEqual(Refund.objects.filter(order_id=order.id).count(), 1)
        self.assertEqual(self.refund_tx_count(refund.id), 1)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'refunded')

    def test_sla_expiry_cancels_and_poll_refunds_exactly_once(self):
        order = self.make_order(
            status='awaiting_seller',
            sla_deadline_at=timezone.now() - timedelta(seconds=1),
        )
        changed = enforce_seller_sla()
        self.assertEqual(changed, [order.id])
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.cancel_reason, 'sla_expired')
        self.assertEqual(order.payment_status, 'refund_pending')
        audit = AuditLog.objects.get(action='order.cancelled', target_id=order.id)
        self.assertIsNone(audit.actor_user_id)
        self.assertEqual(audit.reason, 'sla_expired')

        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            result = poll_refunds(threshold_seconds=0)
        self.assertEqual(len(result['started']), 1)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'refunded')
        refund = Refund.objects.get(order_id=order.id)
        self.assertEqual(self.refund_tx_count(refund.id), 1)

    def test_admin_cancels_non_terminal_orders_with_a_mandatory_reason(self):
        client = self.login(self.admin)
        for status, paid in (
            ('pending_payment', False),
            ('awaiting_seller', True),
            ('accepted', True),
            ('ready_for_handover', True),
        ):
            order = self.make_order(status=status)
            response = client.post(
                f'/manage/orders/{order.id}/cancel/', {'reason': '   '}
            )
            self.assertEqual(response.status_code, 400, status)
            order.refresh_from_db()
            self.assertEqual(order.order_status, status)
            self.assertFalse(Refund.objects.filter(order_id=order.id).exists())

            response = client.post(
                f'/manage/orders/{order.id}/cancel/',
                {'reason': 'تخلف فروشنده'},
            )
            self.assertEqual(response.status_code, 302, status)
            order.refresh_from_db()
            self.assertEqual(order.order_status, 'cancelled', status)
            self.assertEqual(order.cancelled_by, 'admin', status)
            self.assertEqual(order.cancel_reason, 'تخلف فروشنده', status)
            audit = AuditLog.objects.get(
                action='order.cancelled', target_id=order.id
            )
            self.assertEqual(audit.actor_user_id, self.admin.id)
            self.assertEqual(audit.reason, 'تخلف فروشنده')
            if paid:
                self.assertEqual(order.payment_status, 'refunded', status)
                refund = Refund.objects.get(order_id=order.id)
                self.assertEqual(refund.status, 'success')
                self.assertEqual(sum(self.refund_ledger_entries(refund.id).values()), 0)
            else:
                self.assertEqual(order.payment_status, 'none')
                self.assertFalse(Refund.objects.filter(order_id=order.id).exists())

    def test_admin_cannot_cancel_terminal_orders(self):
        client = self.login(self.admin)
        for status in ('completed', 'cancelled', 'rejected'):
            order = self.make_order(
                status=status,
                refund_pending=status == 'rejected',
            )
            response = client.post(
                f'/manage/orders/{order.id}/cancel/', {'reason': 'x'}
            )
            self.assertEqual(response.status_code, 409, status)
            order.refresh_from_db()
            self.assertEqual(order.order_status, status)

    def test_admin_orders_page_lists_axes_and_only_offers_allowed_cancels(self):
        non_terminal = self.make_order(status='accepted')
        terminal = self.make_order(status='completed')
        body = self.login(self.admin).get('/manage/orders/').content.decode()
        self.assertIn(non_terminal.order_number, body)
        self.assertIn(terminal.order_number, body)
        self.assertIn(f'/manage/orders/{non_terminal.id}/cancel/', body)
        self.assertNotIn(f'/manage/orders/{terminal.id}/cancel/', body)


class FailedRefundQueueTests(RefundFlowTestBase):
    def test_failed_refund_lands_in_the_admin_queue_and_the_ui_never_says_refunded(self):
        order = self.make_order(status='awaiting_seller')
        response = self.login(self.seller).post(
            f'/sell/orders/{order.id}/reject/', {'reason': 'ناموجود شد'}
        )
        self.assertEqual(response.status_code, 302)
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'fail'}):
            poll_refunds(threshold_seconds=0)
        order.refresh_from_db()
        refund = Refund.objects.get(order_id=order.id)
        self.assertEqual(refund.status, 'failed')
        self.assertEqual(order.payment_status, 'refund_failed')
        self.assertIsNone(self.refund_ledger_entries(refund.id))
        self.assertFalse(
            LedgerTransaction.objects.filter(
                event_type='refund_before_completion', ref_type='refund', ref_id=refund.id
            ).exists()
        )

        # T-16: the buyer sees the failure, never "refunded".
        body = self.login(self.buyer).get(f'/orders/{order.id}/').content.decode()
        self.assertIn('بازپرداخت ناموفق', body)
        self.assertIn('بازپرداخت انجام نشد', body)
        self.assertNotIn('بازپرداخت‌شده', body)

        # The admin queue lists exactly the failed refund.
        queue_body = self.login(self.admin).get('/manage/refunds/').content.decode()
        self.assertIn(order.order_number, queue_body)
        self.assertIn('بازپرداخت ناموفق', queue_body)
        self.assertIn(f'/manage/refunds/{refund.id}/retry/', queue_body)

        # A successful admin retry uses the adapter answer, then leaves the queue.
        client = self.login(self.admin)
        response = client.post(f'/manage/refunds/{refund.id}/retry/', {'reason': ' '})
        self.assertEqual(response.status_code, 400)
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            response = client.post(
                f'/manage/refunds/{refund.id}/retry/', {'reason': 'بررسی دستی'}
            )
        self.assertEqual(response.status_code, 302)
        refund.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(refund.status, 'success')
        self.assertEqual(order.payment_status, 'refunded')
        entries = self.refund_ledger_entries(refund.id)
        self.assertEqual(sum(entries.values()), 0)
        self.assertEqual(self.refund_tx_count(refund.id), 1)
        queue_body = client.get('/manage/refunds/').content.decode()
        self.assertNotIn(order.order_number, queue_body)

    def test_delayed_refund_stays_pending_until_inquiry_confirms_it(self):
        order = self.make_order(status='rejected', refund_pending=True)
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'delayed'}):
            # Phase 6 produced this refund_pending order; the first poll starts
            # the adapter refund and the delayed answer stays pending.
            result = poll_refunds(threshold_seconds=0)
        self.assertEqual(len(result['started']), 1)
        refund = Refund.objects.get(order_id=order.id)
        self.assertEqual(refund.status, 'pending')
        self.assertEqual(self.refund_tx_count(refund.id), 0)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'refund_pending')
        body = self.login(self.buyer).get(f'/orders/{order.id}/').content.decode()
        self.assertIn('بازپرداخت در حال پردازش', body)
        self.assertNotIn('بازپرداخت‌شده', body)

        # Make the mock's scheduled 60 s moment pass, then poll again.
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE mock_gateway.mock_transaction "
                "SET refunded_at = now() - interval '1 second' "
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
        self.assertEqual(order.payment_status, 'refunded')
        self.assertEqual(self.refund_tx_count(refund.id), 1)
        self.assertEqual(sum(self.refund_ledger_entries(refund.id).values()), 0)

    def test_phase6_refund_pending_orders_are_claimed_once(self):
        first = self.make_order(status='rejected', refund_pending=True)
        second = self.make_order(status='cancelled', refund_pending=True)
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            started = process_refund_pending_orders()
            again = process_refund_pending_orders()
        self.assertEqual(len(started), 2)
        self.assertEqual(again, [])
        for order in (first, second):
            order.refresh_from_db()
            self.assertEqual(order.payment_status, 'refunded')
            self.assertEqual(Refund.objects.filter(order_id=order.id).count(), 1)
            refund = Refund.objects.get(order_id=order.id)
            self.assertEqual(refund.status, 'success')
            self.assertEqual(self.refund_tx_count(refund.id), 1)


class Phase7EndpointIsolationTests(RefundFlowTestBase):
    def test_admin_endpoints_are_404_for_buyer_and_seller(self):
        order = self.make_order(status='accepted')
        refund = Refund.objects.create(
            order_id=order.id,
            payment_id=Payment.objects.get(order_id=order.id).id,
            amount=1200000,
            status='failed',
            idempotency_key=f'manual-{order.id}',
            reason='manual',
        )
        for user in (self.buyer, self.seller):
            client = self.login(user)
            self.assertEqual(client.get('/manage/orders/').status_code, 404)
            self.assertEqual(client.get('/manage/refunds/').status_code, 404)
            self.assertEqual(
                client.post(
                    f'/manage/orders/{order.id}/cancel/', {'reason': 'x'}
                ).status_code,
                404,
            )
            self.assertEqual(
                client.post(
                    f'/manage/refunds/{refund.id}/retry/', {'reason': 'x'}
                ).status_code,
                404,
            )
        anonymous = Client()
        self.assertEqual(anonymous.get('/manage/orders/').status_code, 302)
        self.assertEqual(anonymous.get('/manage/refunds/').status_code, 302)

    def test_buyer_endpoints_reject_anonymous_and_seller_gets_404_for_plain_buyer(self):
        order = self.make_order(status='awaiting_seller')
        anonymous = Client()
        self.assertEqual(
            anonymous.post(f'/orders/{order.id}/cancel/').status_code, 302
        )
        # The seller role is also a buying role in this app; a non-owning
        # seller still cannot cancel someone else's order.
        response = self.login(self.seller).post(
            f'/orders/{order.id}/cancel/', {'reason': 'x'}
        )
        self.assertEqual(response.status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
