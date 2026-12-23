"""Callback + verify tests (F-09, PRD 5.3.1 steps 5-8, BR-16/19, SEC-07).

The named PRD tests T-05 (duplicate callback) and T-06 (forged callback) run
end to end through the real mock gateway, together with the retry path
(the failed-then-paid core of T-04), the under-review states of PRD 5.3.3 and
the SEC-07 contract: lookup by ``authority`` only, no query-parameter trust,
rate limiting and a rejection that discloses nothing.

Every test drives the gateway the way the demo does — checkout, then the
mock pay page — so no assertion depends on a stubbed redirect.
"""
import re
import uuid
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cart.services import add_to_cart, cart_summary
from catalog.models import Category, SellerProfile
from core.models import Product, Store
from inventory.models import StockReservation
from inventory.services import release_reservation
from orders.checkout import CALLBACK_PATH, checkout
from orders.models import Order, Payment
from orders.services import transition_order
from orders.tests import make_user
from payments import mock_service
from payments.gateway import (
    GatewayUnavailable,
    VerifyResult,
)
from payments.verify import (
    CALLBACK_IP_LIMIT,
    UnknownAuthority,
    handle_callback,
)

CALLBACK_URL = 'http://testserver' + CALLBACK_PATH

NO_CARD_MARKERS = ('cvv', 'card_number', 'type="password"', 'شماره کارت')


class CallbackTestBase(TestCase):
    """One buyer, one seller, one 150,000-rial product, a filled cart."""

    def setUp(self):
        now = timezone.now()
        self.category = Category.objects.create(
            name='Callback Cat', is_active=True, sort_order=0
        )
        self.seller = make_user('09160000031', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=self.seller.id,
            store_name='Callback Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            review_status='approved',
            terms_accepted_at=now,
        )
        self.buyer = make_user('09160000032', roles=('buyer',))
        self.store = Store.objects.create(
            seller_id=self.seller.id,
            category_id=self.category.id,
            name='Callback Store',
            description='',
            status='active',
        )
        self.product = Product.objects.create(
            store_id=self.store.id,
            category_id=self.category.id,
            name='Callback Product',
            description='',
            price=150_000,
            stock_on_hand=5,
            stock_reserved=0,
            is_active=True,
        )
        add_to_cart(self.buyer.id, self.product.id, quantity=1)

    def start_checkout(self):
        """Run the real checkout: order + reservation + initiated payment."""
        summary = cart_summary(self.buyer.id)
        return checkout(
            self.buyer.id,
            idempotency_key=uuid.uuid4().hex,
            callback_url=CALLBACK_URL,
            delivery_note='',
            displayed_subtotal=summary['subtotal_p'],
            displayed_amount=summary['amount_a'],
        )

    def pay(self, result, scenario, follow=False):
        """Drive the mock pay page like the buyer would."""
        return self.client.post(
            f'/mock-gateway/pay/{result.payment.authority}',
            {'scenario': scenario},
            follow=follow,
        )

    def fire(self, authority, status='OK', client=None):
        """One gateway redirect: a GET with the query a gateway sends."""
        c = client if client is not None else Client()
        return c.get(f'{CALLBACK_PATH}?Authority={authority}&Status={status}')

    def buyer_client(self):
        client = Client()
        client.force_login(self.buyer)
        return client

    @staticmethod
    def events(payment_id, event_type=None):
        """Event types (or one type's summaries) for a payment, in order."""
        with connection.cursor() as cur:
            if event_type is None:
                cur.execute(
                    'SELECT event_type FROM payment_event '
                    'WHERE payment_id=%s ORDER BY id',
                    [payment_id],
                )
            else:
                cur.execute(
                    'SELECT summary::text FROM payment_event '
                    'WHERE payment_id=%s AND event_type=%s ORDER BY id',
                    [payment_id, event_type],
                )
            return [row[0] for row in cur.fetchall()]

    @staticmethod
    def audit_rows(action):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT target_id, reason FROM audit_log '
                'WHERE action=%s ORDER BY id',
                [action],
            )
            return cur.fetchall()

    @staticmethod
    def history_rows(order_id):
        with connection.cursor() as cur:
            cur.execute(
                'SELECT from_status, to_status, actor_type, reason '
                'FROM order_status_history WHERE order_id=%s ORDER BY id',
                [order_id],
            )
            return cur.fetchall()

    @staticmethod
    def commit_movements():
        with connection.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM stock_movement WHERE movement_type='commit'"
            )
            return cur.fetchone()[0]


class CallbackRouteTests(CallbackTestBase):
    def test_callback_route_matches_the_checkout_constant(self):
        # checkout builds callback_url from CALLBACK_PATH; the route must be
        # exactly that path or the gateway would be sent nowhere.
        self.assertEqual(reverse('payment_callback'), CALLBACK_PATH)


class CallbackFlowTests(CallbackTestBase):
    """PRD 5.3.1 steps 5-8: verify, one transaction, result page from DB."""

    def test_s1_success_pays_the_order_and_commits_stock_once(self):
        result = self.start_checkout()
        redirect_response = self.pay(result, 'S1')
        self.assertEqual(redirect_response.status_code, 302)
        final = self.client.get(redirect_response['Location'])
        self.assertEqual(final.status_code, 200)
        self.assertContains(final, 'پرداخت با موفقیت انجام شد.')

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'paid')
        self.assertTrue(payment.ref_id)
        self.assertEqual(payment.gateway_fee, mock_service.mock_fee(150_000))
        self.assertIsNotNone(payment.paid_at)
        self.assertIsNone(payment.failure_reason)

        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(order.settlement_status, 'held')
        self.assertIsNotNone(order.paid_at)
        self.assertIsNotNone(order.sla_deadline_at)

        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.status, 'committed')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 4)
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertEqual(self.commit_movements(), 1)

        self.assertEqual(
            self.history_rows(order.id),
            [('pending_payment', 'awaiting_seller', 'system', 'payment_verified')],
        )
        self.assertEqual(
            self.events(payment.id), ['request', 'callback', 'verify']
        )
        self.assertEqual(len(self.audit_rows('payment.paid')), 1)

    def test_result_page_reads_the_database_not_the_query(self):
        result = self.start_checkout()
        self.pay(result, 'S1', follow=True)
        # even a lying Status=Failed cannot change what the page says: every
        # number comes from the stored rows (PRD 5.3.1 step 8)
        response = self.fire(result.payment.authority, status='Failed')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('پرداخت با موفقیت انجام شد.', html)
        self.assertNotIn('پرداخت انجام نشد.', html)
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertIn(payment.ref_id, html)
        self.assertIn(result.order.order_number, html)

    def test_t05_same_callback_five_times_pays_exactly_once(self):
        result = self.start_checkout()
        # the gateway side is paid, but its browser return is NOT followed:
        # we control exactly how many callbacks arrive (PRD T-05's "same
        # callback sent 5 times")
        self.pay(result, 'S1')
        client = Client()
        responses = [
            self.fire(result.payment.authority, client=client)
            for _ in range(5)
        ]
        self.assertEqual([r.status_code for r in responses], [200] * 5)
        # identical result every time (BR-19): the page is DB state, not the
        # Nth delivery's input
        self.assertEqual(len({r.content for r in responses}), 1)

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(Order.objects.filter(order_status='awaiting_seller').count(), 1)
        self.assertEqual(len(self.history_rows(result.order.id)), 1)
        self.assertEqual(self.commit_movements(), 1)
        self.assertEqual(len(self.audit_rows('payment.paid')), 1)
        self.assertEqual(len(self.events(payment.id, 'verify')), 1)
        self.assertEqual(len(self.events(payment.id, 'callback')), 5)
        self.assertEqual(StockReservation.objects.count(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 4)
        self.assertEqual(self.product.stock_reserved, 0)

    def test_t06_forged_callback_is_rejected_with_a_security_event(self):
        result = self.start_checkout()
        response = self.fire('FORGED-0123456789abcdef', status='OK')
        self.assertEqual(response.status_code, 404)
        self.assertContains(
            response, 'درخواست پرداخت نامعتبر است.', status_code=404
        )

        # no state change anywhere (PRD T-06)
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'initiated')
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'initiated')
        self.assertEqual(self.events(payment.id), ['request'])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_reserved, 1)

        rows = self.audit_rows('security.forged_callback')
        self.assertEqual(len(rows), 1)
        self.assertIn('FORGED-0123456789abcdef', rows[0][1])

        # the service refuses it directly, too
        with self.assertRaises(UnknownAuthority):
            handle_callback(authority='FORGED-0123456789abcdef')

    def test_foreign_authority_is_rejected_and_logged(self):
        # an authority the gateway issued for somebody else's order: it
        # exists gateway-side but no payment row of ours carries it
        authority, _ = mock_service.create_transaction(
            amount=150_000, callback_url=CALLBACK_URL, order_ref=999
        )
        response = self.fire(authority)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(len(self.audit_rows('security.forged_callback')), 1)

    def test_status_ok_alone_never_marks_a_payment_paid(self):
        result = self.start_checkout()
        # the gateway transaction was never paid, but the query claims OK
        response = self.fire(result.payment.authority, status='OK')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'پرداخت انجام نشد.')

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'failed')
        self.assertEqual(payment.failure_reason, 'not_paid')
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'failed')

        # the lying Status was recorded for forensics, not obeyed (SEC-07)
        callbacks = self.events(payment.id, 'callback')
        self.assertEqual(len(callbacks), 1)
        self.assertIn('OK', callbacks[0])
        verifies = self.events(payment.id, 'verify')
        self.assertEqual(len(verifies), 1)
        self.assertIn('not_paid', verifies[0])

    def test_s2_decline_fails_the_payment_and_keeps_the_reservation(self):
        result = self.start_checkout()
        page = self.pay(result, 'S2', follow=True)
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn('پرداخت انجام نشد.', html)
        # US-B05: a clear retry option while the TTL keeps the stock held
        self.assertIn('تلاش مجدد پرداخت', html)
        self.assertIn(reverse('payment_retry', args=[result.order.id]), html)

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'failed')
        self.assertEqual(payment.failure_reason, 'not_paid')
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'failed')
        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.status, 'active')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 5)
        self.assertEqual(self.product.stock_reserved, 1)

    def test_failed_payment_then_retry_pays_the_same_order_once(self):
        result = self.start_checkout()
        self.pay(result, 'S2', follow=True)  # declined

        retry = self.buyer_client().post(
            reverse('payment_retry', args=[result.order.id])
        )
        self.assertEqual(retry.status_code, 302)
        self.assertTrue(
            retry['Location'].startswith('/mock-gateway/pay/'),
            retry['Location'],
        )
        # the decline evidence stays; the retry is a new attempt
        old = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(old.status, 'failed')
        new = Payment.objects.exclude(pk=old.id).get()
        self.assertEqual(new.status, 'initiated')
        self.assertNotEqual(new.authority, old.authority)
        # ONE reservation runs from checkout to paid (T-04)
        self.assertEqual(StockReservation.objects.count(), 1)

        page = self.buyer_client().post(
            retry['Location'], {'scenario': 'S1'}, follow=True
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'پرداخت با موفقیت انجام شد.')

        new.refresh_from_db()
        self.assertEqual(new.status, 'paid')
        self.assertEqual(Payment.objects.filter(status='paid').count(), 1)
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'awaiting_seller')
        self.assertEqual(StockReservation.objects.get().status, 'committed')
        self.assertEqual(self.commit_movements(), 1)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 4)
        self.assertEqual(self.product.stock_reserved, 0)

    def test_s6_duplicate_delivery_pays_once(self):
        result = self.start_checkout()
        page = self.pay(result, 'S6', follow=True)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'پرداخت با موفقیت انجام شد.')

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'paid')
        # server-to-server delivery plus the browser return: two callbacks,
        # one verify, one paid effect (PRD S6)
        self.assertEqual(len(self.events(payment.id, 'callback')), 2)
        self.assertEqual(len(self.events(payment.id, 'verify')), 1)
        self.assertEqual(self.commit_movements(), 1)
        self.assertEqual(len(self.history_rows(result.order.id)), 1)
        self.assertEqual(len(self.audit_rows('payment.paid')), 1)

    def test_s5_lost_callback_leaves_the_payment_for_reconciliation(self):
        result = self.start_checkout()
        response = self.pay(result, 'S5')
        self.assertEqual(response.status_code, 200)

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'initiated')  # nothing happened here
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'initiated')
        self.assertEqual(self.events(payment.id), ['request'])
        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.status, 'active')
        # the job that calls inquire and completes this is Phase 5
        # (BLOCKED BY): no fake success is written in its absence.

    def test_verify_receives_the_stored_amount(self):
        result = self.start_checkout()

        class RecordingGateway:
            def __init__(self):
                self.calls = []

            def verify(self, *, authority, expected_amount):
                self.calls.append((authority, expected_amount))
                return VerifyResult('paid', ref_id='REF-RECORD', fee=1_500)

        gateway = RecordingGateway()
        with mock.patch('payments.verify.get_gateway', return_value=gateway):
            self.fire(result.payment.authority)

        payment = Payment.objects.get(pk=result.payment.id)
        # BR-16: the amount match is part of the verify call itself; the
        # adapter answers 'paid' only for an equal amount (the mock enforces
        # it — payments/tests_mock_gateway.py)
        self.assertEqual(
            gateway.calls, [(payment.authority, payment.amount)]
        )
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(payment.ref_id, 'REF-RECORD')
        self.assertEqual(payment.gateway_fee, 1_500)


class CallbackFailureTests(CallbackTestBase):
    """PRD 5.3.3 situations: verify problems, dead orders, no double effects."""

    def test_verify_unreachable_shows_under_review_never_success_or_failure(self):
        result = self.start_checkout()

        class BrokenGateway:
            def verify(self, **kwargs):
                raise GatewayUnavailable('gateway down')

        with mock.patch(
            'payments.verify.get_gateway', return_value=BrokenGateway()
        ):
            response = self.fire(result.payment.authority)

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('پرداخت شما در حال بررسی است', html)
        self.assertNotIn('پرداخت با موفقیت انجام شد.', html)
        self.assertNotIn('پرداخت انجام نشد.', html)

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'unknown')
        self.assertEqual(payment.failure_reason, 'gateway_error')
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'unknown')
        reservation = StockReservation.objects.get()
        self.assertEqual(reservation.status, 'active')

    def test_adapter_error_marks_unknown_and_writes_the_admin_alert(self):
        result = self.start_checkout()

        class ErrorGateway:
            def verify(self, **kwargs):
                return VerifyResult('error')

        with mock.patch(
            'payments.verify.get_gateway', return_value=ErrorGateway()
        ):
            response = self.fire(result.payment.authority)

        self.assertContains(response, 'پرداخت شما در حال بررسی است')
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'unknown')
        self.assertEqual(payment.failure_reason, 'verify_error')
        # PRD 5.3.3 "admin alert": the Audit Log is this phase's admin
        # surface (real alerting is Phase 5/7, BLOCKED BY)
        rows = self.audit_rows('payment.verify_error')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], payment.id)
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.payment_status, 'unknown')

    def test_paid_for_a_cancelled_order_does_not_advance_it(self):
        result = self.start_checkout()
        # mimic the Phase 5 TTL job: axis to failed, release, cancel
        Order.objects.filter(pk=result.order.id).update(payment_status='failed')
        order = Order.objects.get(pk=result.order.id)
        for reservation_id in StockReservation.objects.filter(
            status='active'
        ).values_list('id', flat=True):
            release_reservation(reservation_id)
        transition_order(
            order, 'cancelled', actor_type='system', reason='ttl_expired'
        )

        self.pay(result, 'S1', follow=True)  # the gateway says paid anyway

        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'unknown')
        self.assertEqual(payment.failure_reason, 'order_not_accepting')
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'cancelled')
        self.assertEqual(order.payment_status, 'failed')  # axes CHECK holds
        self.assertEqual(StockReservation.objects.get().status, 'released')
        self.assertEqual(self.commit_movements(), 0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock_on_hand, 5)
        self.assertEqual(self.product.stock_reserved, 0)
        self.assertEqual(len(self.audit_rows('payment.verify_error')), 1)
        self.assertEqual(self.audit_rows('payment.paid'), [])

    def test_repeated_callback_after_paid_skips_the_gateway(self):
        result = self.start_checkout()
        self.pay(result, 'S1', follow=True)

        # any gateway call at all would explode: an already-paid payment
        # answers from storage with no side effects (BR-19)
        with mock.patch(
            'payments.verify.get_gateway',
            side_effect=AssertionError('gateway must not be called again'),
        ):
            response = self.fire(result.payment.authority)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'پرداخت با موفقیت انجام شد.')
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'paid')
        self.assertEqual(len(self.events(payment.id, 'verify')), 1)
        self.assertEqual(len(self.audit_rows('payment.paid')), 1)
        self.assertEqual(self.commit_movements(), 1)
        self.assertEqual(StockReservation.objects.get().status, 'committed')

    def test_live_mode_callback_reports_under_review_not_a_crash(self):
        # checkout happened in mock mode; the callback arrives while the
        # configured mode has no adapter at all (this repository's honest
        # live state) — the buyer must see "under review", never a crash
        # and never a fabricated success.
        result = self.start_checkout()
        with override_settings(PAYMENT_MODE='live'):
            response = self.fire(result.payment.authority)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'پرداخت شما در حال بررسی است')
        payment = Payment.objects.get(pk=result.payment.id)
        self.assertEqual(payment.status, 'unknown')
        self.assertEqual(payment.failure_reason, 'gateway_error')


class CallbackSecurityTests(CallbackTestBase):
    """SEC-07: rate-limited, discloses nothing, no card data anywhere."""

    def test_rate_limit_blocks_a_callback_flood_before_any_lookup(self):
        for i in range(CALLBACK_IP_LIMIT):
            response = self.fire(f'GHOST-{i}')
            self.assertEqual(response.status_code, 404)
        blocked = self.fire('GHOST-OVER')
        self.assertEqual(blocked.status_code, 429)
        self.assertContains(
            blocked,
            'تعداد درخواست‌ها بیش از حد مجاز است',
            status_code=429,
        )
        self.assertEqual(
            len(self.audit_rows('security.callback_rate_limited')), 1
        )
        # the blocked request never reached a lookup: exactly the allowed
        # number of forged-callback events exists, none for GHOST-OVER
        self.assertEqual(
            len(self.audit_rows('security.forged_callback')),
            CALLBACK_IP_LIMIT,
        )

    def test_rejection_discloses_nothing(self):
        result = self.start_checkout()
        response = self.fire('FORGED-secret-probe', status='OK')
        html = response.content.decode()
        self.assertEqual(response.status_code, 404)
        # one fixed sentence: nothing reflected back, no order or payment
        # detail, no hint of what a valid authority looks like
        self.assertNotIn('FORGED-secret-probe', html)
        self.assertNotIn(result.order.order_number, html)
        self.assertNotIn('پرداخت با موفقیت', html)
        self.assertNotIn('150000', html)
        self.assertNotIn('۱۵۰', html)

    def test_result_page_and_events_carry_no_card_data(self):
        result = self.start_checkout()
        self.pay(result, 'S1', follow=True)
        response = self.fire(result.payment.authority)
        html = response.content.decode()
        lowered = re.sub(
            r'<input[^>]*name="csrfmiddlewaretoken"[^>]*>', '', html
        ).lower()
        for marker in NO_CARD_MARKERS:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, lowered)
        # no visible input anywhere except the redesigned header search box;
        # all other inputs are hidden (e.g. the CSRF token if logged in).
        for tag in re.findall(r'<input\b[^>]*>', html):
            if 'id="home-search"' in tag:
                continue
            with self.subTest(input=tag):
                self.assertIn('type="hidden"', tag)

        summaries = []
        with connection.cursor() as cur:
            cur.execute(
                'SELECT summary::text FROM payment_event WHERE payment_id=%s',
                [result.payment.id],
            )
            summaries = [row[0] for row in cur.fetchall()]
        self.assertTrue(summaries)
        for text in summaries:
            lowered_summary = text.lower()
            for marker in ('cvv', 'password', 'pin', 'card'):
                with self.subTest(summary=text, marker=marker):
                    self.assertNotIn(marker, lowered_summary)


class RetryGuardTests(CallbackTestBase):
    """The retry endpoint refuses everything that is not a live decline."""

    def test_retry_is_refused_for_anyone_but_the_buyer_in_live_declines_only(self):
        result = self.start_checkout()

        # not declined yet: the session is live, there is nothing to retry
        response = self.buyer_client().post(
            reverse('payment_retry', args=[result.order.id]), follow=True
        )
        self.assertContains(response, 'قابل تلاش مجدد نیست')
        self.assertEqual(Payment.objects.count(), 1)

        # GET is not a valid retry; anonymous visitors go to login
        self.assertEqual(
            self.buyer_client().get(
                reverse('payment_retry', args=[result.order.id])
            ).status_code,
            405,
        )
        self.assertEqual(
            Client().post(reverse('payment_retry', args=[result.order.id])).status_code,
            302,
        )

        # another buyer gets the SAME message as for a missing order: the
        # endpoint must not disclose which orders exist
        other = make_user('09160000033', roles=('buyer',))
        other_client = Client()
        other_client.force_login(other)
        not_yours = other_client.post(
            reverse('payment_retry', args=[result.order.id]), follow=True
        )
        missing = other_client.post(
            reverse('payment_retry', args=[999_999]), follow=True
        )
        self.assertContains(not_yours, 'سفارش یافت نشد')
        self.assertContains(missing, 'سفارش یافت نشد')
        self.assertEqual(Payment.objects.count(), 1)

    def test_retry_after_the_ttl_is_refused(self):
        result = self.start_checkout()
        self.pay(result, 'S2', follow=True)  # declined
        Order.objects.filter(pk=result.order.id).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        response = self.buyer_client().post(
            reverse('payment_retry', args=[result.order.id]), follow=True
        )
        self.assertContains(response, 'مهلت پرداخت این سفارش تمام شده است')
        self.assertEqual(Payment.objects.count(), 1)
        # releasing and cancelling an expired order is the Phase 5 job
        # (BLOCKED BY); the retry window closes regardless.
        order = Order.objects.get(pk=result.order.id)
        self.assertEqual(order.order_status, 'pending_payment')
        self.assertEqual(order.payment_status, 'failed')
