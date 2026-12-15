"""Phase 6 fulfilment, delivery info and timeline tests (F-11, F-12).

Covers AC-06, T-14, T-20, T-27 and the fulfilment half of T-01 with real
services, real database rows and real ledger postings. Refund *money* is Phase 7:
a rejected/cancelled paid order honestly stops at ``refund_pending`` and its
stock is returned here.
"""
import uuid
from datetime import timedelta

from django.db import connection
from django.test import Client, TestCase
from django.utils import timezone

from catalog.models import Category, SellerProfile, StockMovement
from core.models import Product, Store, User
from inventory.models import StockReservation
from inventory.services import commit_reservation, reserve_order_lines
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import post_payment_paid, seller_wallet, wallet_matches_ledger
from orders.jobs import auto_complete_orders, enforce_seller_sla
from orders.models import Order, OrderItem, Payment
from orders.services import transition_order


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


def login_client(user):
    client = Client()
    client.force_login(user)
    return client


class FulfilmentTestBase(TestCase):
    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(
            name='Fulfil Cat', is_active=True, sort_order=0
        )
        self.seller = make_user('09190000001', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Fulfil Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09190000002', roles=('buyer',))
        self.other_buyer = make_user('09190000003', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Fulfil Store',
            description='',
            status='active',
            delivery_instructions='طبقهٔ دوم، اتاق ۲۰۴، زنگ واحد ۲',
            delivery_contact='09190000001',
        )
        self.product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Fulfil Product',
            description='',
            price=100000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )

        # A second seller/store proves isolation.
        self.other_seller = make_user('09190000004', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.other_seller.id,
            store_name='Other Fulfil Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D2',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.other_store = Store.objects.create(
            seller_id=self.other_seller.id,
            category_id=self.category.id,
            name='Other Fulfil Store',
            description='',
            status='active',
        )

    def make_order(
        self, *, status='awaiting_seller', buyer=None, seller=None, store=None,
        product=None, sla_deadline_at=None, auto_complete_at=None,
    ):
        buyer = buyer or self.buyer
        seller = seller or self.seller
        store = store or self.store
        product = product or self.product
        token = uuid.uuid4().hex
        paid = status in ('awaiting_seller', 'accepted', 'ready_for_handover', 'completed')
        now = timezone.now()
        order = Order.objects.create(
            order_number=f'FUL-{token}',
            buyer_id=buyer.id,
            store_id=store.id,
            seller_id=seller.id,
            order_status=status,
            payment_status='paid' if paid else 'none',
            settlement_status=(
                'credited' if status == 'completed'
                else 'held' if paid else 'not_applicable'
            ),
            subtotal_p=100000,
            buyer_fee_bps=0,
            buyer_fee_b=0,
            amount_a=100000,
            commission_bps=500,
            commission_c=5000,
            seller_net_s=95000,
            buyer_note='لطفاً بعد از ساعت ۲۰ تحویل دهید.',
            idempotency_key=f'ful-{token}',
            expires_at=now + timedelta(minutes=15),
            paid_at=now if paid else None,
            accepted_at=now if status in ('accepted', 'ready_for_handover', 'completed') else None,
            ready_at=now if status in ('ready_for_handover', 'completed') else None,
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
            product_id=product.id,
            product_name=product.name,
            unit_price=product.price,
            quantity=1,
            line_total=product.price,
        )
        if paid:
            payment = Payment.objects.create(
                order_id=order.id,
                provider='mock',
                authority=f'FUL-A-{token}',
                ref_id=f'FUL-R-{token}',
                amount=order.amount_a,
                gateway_fee=1000,
                status='paid',
                idempotency_key=f'ful-pay-{token}',
                paid_at=now,
            )
            post_payment_paid(payment=payment, order=order)
            reservation = reserve_order_lines(
                [{'order_item_id': item.id, 'product_id': product.id, 'quantity': 1}],
            )[0]
            commit_reservation(reservation.id)
        return order

    def history(self, order):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT from_status, to_status, actor_type, actor_user_id, reason '
                'FROM order_status_history WHERE order_id=%s ORDER BY id',
                [order.id],
            )
            return cur.fetchall()


class SellerDashboardTests(FulfilmentTestBase):
    def test_br13_dashboard_shows_only_this_sellers_paid_orders_with_sla(self):
        mine = self.make_order()
        pending = self.make_order(status='pending_payment')
        other = self.make_order(
            seller=self.other_seller, store=self.other_store,
            product=Product.objects.create(
                store_id=self.other_store.id,
                category_id=self.category.id,
                name='Other Product',
                description='',
                price=100000,
                stock_on_hand=2,
                stock_reserved=0,
                is_active=True,
            ),
        )

        response = login_client(self.seller).get('/sell/orders/')

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(mine.order_number, html)
        self.assertNotIn(pending.order_number, html)
        self.assertNotIn(other.order_number, html)
        self.assertIn('sla-countdown', html)
        self.assertIn('دقیقه', html)

    def test_a_buyer_cannot_open_the_seller_dashboard(self):
        response = login_client(self.buyer).get('/sell/orders/')
        self.assertEqual(response.status_code, 404)


class SellerActionTests(FulfilmentTestBase):
    def test_ac06_seller_accepts_within_sla_and_history_is_written(self):
        order = self.make_order()
        response = login_client(self.seller).post(
            f'/sell/orders/{order.id}/accept/'
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'accepted')
        self.assertIsNotNone(order.accepted_at)
        self.assertEqual(
            self.history(order),
            [('awaiting_seller', 'accepted', 'seller', self.seller.id, None)],
        )

    def test_ac06_rejection_without_a_reason_is_a_validation_error(self):
        order = self.make_order()
        response = login_client(self.seller).post(
            f'/sell/orders/{order.id}/reject/', {'reason': '   '}
        )
        self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(self.history(order), [])

    def test_rejection_returns_stock_and_stops_at_refund_pending(self):
        order = self.make_order()
        response = login_client(self.seller).post(
            f'/sell/orders/{order.id}/reject/', {'reason': 'ناموجود شد'}
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.product.refresh_from_db()
        reservation = StockReservation.objects.get()
        self.assertEqual(order.order_status, 'rejected')
        self.assertEqual(order.payment_status, 'refund_pending')
        self.assertEqual(order.settlement_status, 'not_applicable')
        self.assertEqual(order.cancel_reason, 'ناموجود شد')
        self.assertEqual(order.cancelled_by, 'seller')
        self.assertEqual(reservation.status, 'released')
        self.assertEqual(self.product.stock_on_hand, 5)
        self.assertEqual(self.product.stock_reserved, 0)
        movement = StockMovement.objects.get(movement_type='return')
        self.assertEqual((movement.delta_on_hand, movement.delta_reserved), (1, 0))
        self.assertEqual(
            self.history(order),
            [('awaiting_seller', 'rejected', 'seller', self.seller.id, 'ناموجود شد')],
        )

    def test_seller_marks_ready_for_handover_after_accepting(self):
        order = self.make_order(status='accepted')
        response = login_client(self.seller).post(
            f'/sell/orders/{order.id}/ready/'
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'ready_for_handover')
        self.assertIsNotNone(order.ready_at)
        self.assertIsNotNone(order.auto_complete_at)

    def test_illegal_transition_is_409_changes_nothing_and_is_logged(self):
        order = self.make_order(status='accepted')
        before = self.history(order)
        response = login_client(self.seller).post(
            f'/sell/orders/{order.id}/accept/'
        )
        self.assertEqual(response.status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'accepted')
        self.assertEqual(self.history(order), before)
        with connection.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM audit_log "
                "WHERE action='order.transition_rejected' AND target_id=%s",
                [order.id],
            )
            self.assertEqual(cur.fetchone()[0], 1)

    def test_seller_cannot_accept_after_the_sla_deadline(self):
        order = self.make_order(sla_deadline_at=timezone.now() - timedelta(seconds=1))
        response = login_client(self.seller).post(
            f'/sell/orders/{order.id}/accept/'
        )
        self.assertEqual(response.status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(self.history(order), [])

    def test_seller_a_cannot_act_on_seller_bs_order(self):
        other_product = Product.objects.create(
            store_id=self.other_store.id,
            category_id=self.category.id,
            name='Other Product 2',
            description='',
            price=100000,
            stock_on_hand=2,
            stock_reserved=0,
            is_active=True,
        )
        order = self.make_order(
            seller=self.other_seller, store=self.other_store, product=other_product,
        )
        response = login_client(self.seller).post(
            f'/sell/orders/{order.id}/accept/'
        )
        self.assertEqual(response.status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')


class BuyerTimelineAndDeliveryTests(FulfilmentTestBase):
    def test_ac06_delivery_info_is_hidden_before_accept_and_visible_after(self):
        awaiting = self.make_order()
        client = login_client(self.buyer)
        before = client.get(f'/orders/{awaiting.id}/')
        self.assertEqual(before.status_code, 200)
        self.assertNotIn(self.store.delivery_instructions, before.content.decode())
        self.assertNotIn(self.store.delivery_contact, before.content.decode())

        accepted = self.make_order(status='accepted')
        after = client.get(f'/orders/{accepted.id}/')
        self.assertEqual(after.status_code, 200)
        html = after.content.decode()
        self.assertIn(self.store.delivery_instructions, html)
        self.assertIn(self.store.delivery_contact, html)

    def test_ac06_another_buyer_cannot_read_the_order_or_delivery_info(self):
        order = self.make_order(status='accepted')
        response = login_client(self.other_buyer).get(f'/orders/{order.id}/')
        self.assertEqual(response.status_code, 404)

    def test_buyer_list_and_detail_show_payment_settlement_and_timeline(self):
        order = self.make_order(status='accepted')
        transition_order(
            order, 'ready_for_handover',
            actor_type='seller', actor_user_id=self.seller.id,
        )
        client = login_client(self.buyer)
        listing = client.get('/orders/')
        self.assertContains(listing, order.order_number)
        detail = client.get(f'/orders/{order.id}/')
        html = detail.content.decode()
        self.assertIn('پرداخت‌شده', html)
        self.assertIn('نگه‌داشته‌شده برای فروشنده', html)
        self.assertIn('پذیرفته‌شده', html)
        self.assertIn('آمادهٔ تحویل', html)

    def test_buyer_note_is_visible_only_on_the_sellers_own_order(self):
        order = self.make_order()
        response = login_client(self.seller).get('/sell/orders/')
        self.assertContains(response, 'لطفاً بعد از ساعت ۲۰ تحویل دهید.')
        other_response = login_client(self.other_seller).get('/sell/orders/')
        self.assertNotContains(other_response, order.order_number)


class ReceivedAndCompletionTests(FulfilmentTestBase):
    def test_t01_t20_received_completes_once_and_releases_the_wallet(self):
        order = self.make_order(status='ready_for_handover')
        client = login_client(self.buyer)
        response = client.post(f'/orders/{order.id}/received/')
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(order.settlement_status, 'credited')
        self.assertIsNotNone(order.completed_at)
        self.assertEqual(
            self.history(order)[-1],
            ('ready_for_handover', 'completed', 'buyer', self.buyer.id, 'buyer_received'),
        )
        wallet = seller_wallet(self.seller.id)
        self.assertEqual((wallet['pending'], wallet['available']), (0, 95000))

        transactions = LedgerTransaction.objects.filter(
            event_type='order_completed', ref_type='order', ref_id=order.id
        )
        self.assertEqual(transactions.count(), 1)
        entries = LedgerEntry.objects.filter(tx_id=transactions.get().id)
        self.assertEqual(entries.count(), 4)
        self.assertEqual(sum(entries.values_list('amount', flat=True)), 0)

        # A second click is a 409 and writes no second completion.
        again = client.post(f'/orders/{order.id}/received/')
        self.assertEqual(again.status_code, 409)
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_id=order.id
            ).count(),
            1,
        )
        self.assertEqual(
            sum(1 for row in self.history(order) if row[1] == 'completed'), 1
        )

    def test_received_before_ready_is_rejected(self):
        order = self.make_order(status='accepted')
        response = login_client(self.buyer).post(f'/orders/{order.id}/received/')
        self.assertEqual(response.status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'accepted')


class FulfilmentJobTests(FulfilmentTestBase):
    def test_t14_sla_expiry_cancels_and_returns_stock_exactly_once(self):
        order = self.make_order(
            sla_deadline_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(enforce_seller_sla(), [order.id])
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.payment_status, 'refund_pending')
        self.assertEqual(order.cancel_reason, 'sla_expired')
        self.assertEqual(order.cancelled_by, 'system')
        self.assertEqual(self.product.stock_on_hand, 5)
        self.assertEqual(
            self.history(order),
            [('awaiting_seller', 'cancelled', 'system', None, 'sla_expired')],
        )
        self.assertEqual(StockMovement.objects.filter(movement_type='return').count(), 1)
        # Phase 7 owns refund money: nothing fakes a Refund row or ledger entry.
        with connection.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM refund WHERE order_id=%s', [order.id])
            self.assertEqual(cur.fetchone()[0], 0)
        self.assertFalse(
            LedgerTransaction.objects.filter(
                event_type='refund_before_completion', ref_id=order.id
            ).exists()
        )

        self.assertEqual(enforce_seller_sla(), [])
        self.assertEqual(
            StockMovement.objects.filter(movement_type='return').count(), 1
        )

    def test_t27_auto_complete_completes_exactly_once(self):
        order = self.make_order(
            status='ready_for_handover',
            auto_complete_at=timezone.now() - timedelta(seconds=1),
        )
        self.assertEqual(auto_complete_orders(), [order.id])
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(order.settlement_status, 'credited')
        self.assertEqual(
            self.history(order),
            [('ready_for_handover', 'completed', 'system', None, 'auto_complete')],
        )
        wallet = seller_wallet(self.seller.id)
        self.assertEqual((wallet['pending'], wallet['available']), (0, 95000))
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_id=order.id
            ).count(),
            1,
        )
        self.assertEqual(auto_complete_orders(), [])
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_id=order.id
            ).count(),
            1,
        )

    def test_jobs_leave_orders_inside_their_deadlines_alone(self):
        awaiting = self.make_order()
        ready = self.make_order(status='ready_for_handover')
        self.assertEqual(enforce_seller_sla(), [])
        self.assertEqual(auto_complete_orders(), [])
        awaiting.refresh_from_db()
        ready.refresh_from_db()
        self.assertEqual(awaiting.order_status, 'awaiting_seller')
        self.assertEqual(ready.order_status, 'ready_for_handover')


class T01PurchaseChainTests(FulfilmentTestBase):
    """T-01 up to Received; payout steps are BLOCKED BY Phase 8."""

    def test_t01_chain_from_pending_payment_to_received_releases_wallet_once(self):
        order = self.make_order(status='pending_payment')
        token = uuid.uuid4().hex
        payment = Payment.objects.create(
            order_id=order.id,
            provider='mock',
            authority=f'T01-A-{token}',
            ref_id=f'T01-R-{token}',
            amount=order.amount_a,
            gateway_fee=1000,
            status='paid',
            idempotency_key=f't01-pay-{token}',
            paid_at=timezone.now(),
        )
        post_payment_paid(payment=payment, order=order)
        transition_order(
            order, 'awaiting_seller', actor_type='system',
            reason='payment_verified',
        )
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(order.settlement_status, 'held')
        self.assertEqual(seller_wallet(self.seller.id)['pending'], 95000)

        seller = login_client(self.seller)
        self.assertEqual(
            seller.post(f'/sell/orders/{order.id}/accept/').status_code, 302
        )
        self.assertEqual(
            seller.post(f'/sell/orders/{order.id}/ready/').status_code, 302
        )
        buyer = login_client(self.buyer)
        self.assertEqual(
            buyer.post(f'/orders/{order.id}/received/').status_code, 302
        )
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(order.settlement_status, 'credited')
        self.assertEqual(
            [row[1] for row in self.history(order)],
            ['awaiting_seller', 'accepted', 'ready_for_handover', 'completed'],
        )
        wallet = seller_wallet(self.seller.id)
        self.assertEqual((wallet['pending'], wallet['available']), (0, 95000))
        self.assertTrue(wallet_matches_ledger(self.seller.id))

    def test_a_seller_with_several_orders_matches_the_ledger_every_time(self):
        by_click = self.make_order(status='ready_for_handover')
        by_job = self.make_order(
            status='ready_for_handover',
            auto_complete_at=timezone.now() - timedelta(seconds=1),
        )
        self.assertEqual(
            login_client(self.buyer)
            .post(f'/orders/{by_click.id}/received/')
            .status_code,
            302,
        )
        self.assertEqual(auto_complete_orders(), [by_job.id])

        wallet = seller_wallet(self.seller.id)
        self.assertEqual((wallet['pending'], wallet['available']), (0, 190000))
        self.assertTrue(wallet_matches_ledger(self.seller.id))
        for order in (by_click, by_job):
            tx = LedgerTransaction.objects.get(
                event_type='order_completed', ref_type='order', ref_id=order.id
            )
            entries = LedgerEntry.objects.filter(tx_id=tx.id)
            self.assertEqual(entries.count(), 4)
            self.assertEqual(sum(entries.values_list('amount', flat=True)), 0)


class EndpointIsolationTests(FulfilmentTestBase):
    """T-23/BR-43/SEC-12: seller A cannot read or change seller B's order."""

    def test_t23_seller_a_cannot_read_or_change_seller_bs_order(self):
        other_product = Product.objects.create(
            store_id=self.other_store.id,
            category_id=self.category.id,
            name='Isolation Product',
            description='',
            price=100000,
            stock_on_hand=2,
            stock_reserved=0,
            is_active=True,
        )
        order = self.make_order(
            seller=self.other_seller, store=self.other_store, product=other_product,
        )
        client = login_client(self.seller)
        dashboard = client.get('/sell/orders/')
        self.assertNotContains(dashboard, order.order_number)
        for action in ('accept', 'reject', 'ready'):
            with self.subTest(action=action):
                response = client.post(
                    f'/sell/orders/{order.id}/{action}/', {'reason': 'x'}
                )
                self.assertEqual(response.status_code, 404)
        # Seller A also cannot open seller B's order as a buyer.
        self.assertEqual(client.get(f'/orders/{order.id}/').status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(self.history(order), [])

    def test_t23_buyers_and_anonymous_users_cannot_use_seller_endpoints(self):
        order = self.make_order()
        buyer = login_client(self.buyer)
        self.assertEqual(buyer.get('/sell/orders/').status_code, 404)
        for action in ('accept', 'reject', 'ready'):
            with self.subTest(action=action):
                response = buyer.post(
                    f'/sell/orders/{order.id}/{action}/', {'reason': 'x'}
                )
                self.assertEqual(response.status_code, 404)
        anonymous = Client()
        self.assertEqual(anonymous.get('/sell/orders/').status_code, 302)
        self.assertEqual(
            anonymous.post(f'/sell/orders/{order.id}/accept/').status_code, 302
        )
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(self.history(order), [])

    def test_delivery_info_is_not_leaked_to_admin_or_unrelated_seller(self):
        order = self.make_order(status='accepted')
        admin = make_user('09190000009', roles=('admin',))
        for client in (login_client(admin), login_client(self.other_seller)):
            with self.subTest(user=client):
                response = client.get(f'/orders/{order.id}/')
                self.assertEqual(response.status_code, 404)
                self.assertNotIn(
                    self.store.delivery_instructions, response.content.decode()
                )
                self.assertNotIn(
                    self.store.delivery_contact, response.content.decode()
                )
