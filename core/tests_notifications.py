"""In-app notification feature tests (F-20, in-app only).

Covers the own-only pages/actions (including 404 isolation), idempotency and
the DB unique index, real event hooks for buyer/seller/refund/payout/
application events, the reminder + 75% SLA warning job, safe wording, and
XSS escaping.
"""
import os
import re
from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from cart.services import add_to_cart, cart_summary
from catalog.services import admin_review_seller, apply_for_seller
from core.models import Notification
from core.notification_messages import DEFAULT_LINKS, TEXTS
from core.notifications import notify, notify_order, notify_order_reminders
from orders.checkout import CALLBACK_PATH, checkout
from orders.jobs import enforce_seller_sla
from wallet.services import (
    mark_payout_failed,
    mark_payout_paid,
    reject_payout,
    request_payout,
)
from wallet.support import (
    WalletTestCaseBase,
    approve_payout_details,
    complete_order,
    create_paid_order,
    make_user,
    new_phone,
    reject_and_refund_order,
)


class NotificationPagesTests(TestCase):
    def setUp(self):
        self.user = make_user('09220000001', roles=('buyer',))
        self.other = make_user('09220000002', roles=('buyer',))
        self.now = timezone.now()
        self.client = Client()
        self.client.force_login(self.user)

    def make_notification(self, user, key, ntype='order_created', **extra):
        values = {
            'user_id': user.id,
            'type': ntype,
            'is_read': False,
            'created_at': self.now,
            'event_key': key,
        }
        values.update(extra)
        return Notification.objects.create(**values)

    def test_notify_is_idempotent_by_event_key_and_db_index_enforced(self):
        self.assertTrue(notify(self.user.id, 'order_created', 'test:key:1'))
        self.assertFalse(notify(self.user.id, 'order_created', 'test:key:1'))
        self.assertEqual(
            Notification.objects.filter(user_id=self.user.id, event_key='test:key:1').count(),
            1,
        )
        # A different user may use the same event key.
        self.assertTrue(notify(self.other.id, 'order_created', 'test:key:1'))
        # The database unique index rejects a duplicate even bypassing notify().
        with self.assertRaises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
            cur.execute(
                'INSERT INTO notification (user_id, type, ref_type, ref_id, '
                'is_read, created_at, event_key, message, link) '
                "VALUES (%s, 'order_created', NULL, NULL, false, now(), "
                "'test:key:1', '', '')",
                [self.user.id],
            )

    def test_legacy_null_event_key_insert_still_works(self):
        with connection.cursor() as cur:
            cur.execute(
                'INSERT INTO notification (user_id, type, ref_type, ref_id, created_at) '
                "VALUES (%s, 'payout_details_approved', 'seller_profile', %s, now())",
                [self.user.id, self.user.id],
            )
            cur.execute(
                'INSERT INTO notification (user_id, type, ref_type, ref_id, created_at) '
                "VALUES (%s, 'payout_details_approved', 'seller_profile', %s, now())",
                [self.user.id, self.user.id],
            )
        row = Notification.objects.filter(
            user_id=self.user.id, type='payout_details_approved'
        ).order_by('-id').first()
        self.assertIsNone(row.event_key)
        response = self.client.get('/notifications/')
        self.assertContains(response, TEXTS['payout_details_approved'])

    def test_pages_require_login(self):
        anonymous = Client()
        for url in ('/notifications/', '/notifications/read-all/', '/notifications/1/read/', '/notifications/1/open/'):
            response = anonymous.get(url)
            self.assertEqual(response.status_code, 302, msg=url)
            self.assertIn('/accounts/login/', response['Location'])

    def test_list_shows_only_own_newest_first_with_unread_count_and_links(self):
        self.make_notification(
            self.user, 'own-old', ntype='order_created',
            created_at=self.now - timedelta(hours=2),
        )
        self.make_notification(
            self.user, 'own-new', ntype='payment_confirmed',
            created_at=self.now, link='/orders/5/',
        )
        self.make_notification(self.other, 'other-key', ntype='order_created')
        response = self.client.get('/notifications/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertContains(response, 'پیام‌های من')
        self.assertContains(response, '۲ پیام خوانده‌نشده')
        text_old = TEXTS['order_created']
        text_new = TEXTS['payment_confirmed']
        self.assertIn(text_old, html)
        self.assertIn(text_new, html)
        self.assertLess(html.index(text_new), html.index(text_old))
        self.assertNotContains(response, 'own-old-not-on-other-page')
        # Header bell shows the unread count.
        home = self.client.get('/')
        self.assertContains(home, 'id="header-unread-count">۲<')
        self.assertContains(home, 'aria-label="پیام‌ها، ۲ پیام خوانده‌نشده"')
        self.assertContains(home, 'href="/notifications/"')

    def test_mark_read_and_open_are_owner_only(self):
        mine = self.make_notification(self.user, 'mine', link='/orders/9/')
        others = self.make_notification(self.other, 'theirs', link='/orders/9/')
        # Marking someone else's notification read is a 404 and does not mutate it.
        r = self.client.post(f'/notifications/{others.id}/read/', {'next': '/notifications/'})
        self.assertEqual(r.status_code, 404)
        others.refresh_from_db()
        self.assertFalse(others.is_read)
        # Opening someone else's link is a 404.
        r = self.client.get(f'/notifications/{others.id}/open/')
        self.assertEqual(r.status_code, 404)
        others.refresh_from_db()
        self.assertFalse(others.is_read)
        # Own mark-read.
        r = self.client.post(f'/notifications/{mine.id}/read/', {'next': '/notifications/'})
        self.assertEqual(r.status_code, 302)
        mine.refresh_from_db()
        self.assertTrue(mine.is_read)
        # Own open redirects to the relevant order and marks read.
        mine2 = self.make_notification(self.user, 'mine-2', link='/orders/9/')
        r = self.client.get(f'/notifications/{mine2.id}/open/')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/orders/9/')
        mine2.refresh_from_db()
        self.assertTrue(mine2.is_read)

    def test_mark_all_read_only_affects_own_notifications(self):
        a = self.make_notification(self.user, 'a1')
        b = self.make_notification(self.user, 'a2')
        other = self.make_notification(self.other, 'o1')
        response = self.client.post('/notifications/read-all/', {'next': '/notifications/'})
        self.assertEqual(response.status_code, 302)
        a.refresh_from_db()
        b.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(a.is_read)
        self.assertTrue(b.is_read)
        self.assertFalse(other.is_read)

    def test_unknown_notification_message_is_escaped(self):
        self.make_notification(
            self.user, 'xss', ntype='legacy_type',
            message='<script>alert(1)</script>',
            link='javascript:alert(1)',
        )
        response = self.client.get('/notifications/')
        self.assertNotContains(response, '<script>alert(1)</script>', html=False)
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;')
        # Open always redirects to our server-side link target, never renders it.
        row = Notification.objects.get(user_id=self.user.id, event_key='xss')
        opened = self.client.get(f'/notifications/{row.id}/open/')
        self.assertEqual(opened.status_code, 302)

    def test_safe_redirect_next_ignores_external_urls(self):
        row = self.make_notification(self.user, 'redir')
        r = self.client.post(f'/notifications/{row.id}/read/', {'next': 'https://evil.example/'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/notifications/')
        r = self.client.post('/notifications/read-all/', {'next': '//evil.example/'})
        self.assertEqual(r['Location'], '/notifications/')

    def test_all_wording_is_in_one_place_and_safe(self):
        required = {
            'order_created', 'payment_reminder', 'payment_confirmed',
            'seller_accepted', 'ready_for_handover', 'order_completed',
            'order_rejected', 'order_cancelled', 'refund_pending',
            'refund_completed', 'refund_failed', 'new_paid_order',
            'sla_warning', 'seller_order_completed', 'payout_details_approved',
            'payout_paid', 'payout_rejected', 'payout_failed',
            'application_approved', 'application_rejected',
        }
        self.assertTrue(required.issubset(set(TEXTS)))
        for key in required:
            text = TEXTS[key]
            self.assertTrue(text.strip(), key)
            self.assertIsNone(re.search(r'09\d{9}|IR\d{24}|https?://', text), key)
        self.assertEqual(DEFAULT_LINKS['seller_order_completed'], '/sell/wallet/')
        self.assertEqual(DEFAULT_LINKS['new_paid_order'], '/sell/orders/')
        # Unknown types get a friendly default instead of an empty message.
        from core.notification_messages import DEFAULT_TEXTS, message_for
        self.assertEqual(message_for('no_such_type'), DEFAULT_TEXTS['default'])


@override_settings(PAYMENT_MODE='mock')
class NotificationEventTests(WalletTestCaseBase):
    def types_for(self, user_id):
        return list(
            Notification.objects.filter(user_id=user_id).order_by('id')
            .values_list('type', flat=True)
        )

    def test_checkout_and_payment_events_notify_buyer_and_seller_once(self):
        order = create_paid_order(self.buyer, self.product)
        buyer_types = self.types_for(self.buyer.id)
        seller_types = self.types_for(self.seller.id)
        self.assertIn('order_created', buyer_types)
        self.assertIn('payment_confirmed', buyer_types)
        self.assertIn('new_paid_order', seller_types)
        self.assertNotIn('payment_confirmed', seller_types)
        self.assertNotIn('new_paid_order', buyer_types)
        created = Notification.objects.get(user_id=self.buyer.id, type='order_created')
        self.assertEqual(created.link, f'/orders/{order.id}/')
        self.assertIn(TEXTS['order_created'], created.message)
        paid = Notification.objects.get(user_id=self.seller.id, type='new_paid_order')
        self.assertEqual(paid.link, '/sell/orders/')
        # A repeated callback/event hook never creates a duplicate.
        before = Notification.objects.filter(user_id=self.buyer.id, type='payment_confirmed').count()
        self.assertFalse(notify_order(order, 'payment_confirmed', 'payment_confirmed'))
        self.assertEqual(
            Notification.objects.filter(user_id=self.buyer.id, type='payment_confirmed').count(),
            before,
        )

    def test_fulfilment_completion_notifications_and_links(self):
        order = create_paid_order(self.buyer, self.product)
        complete_order(order, seller_id=self.seller.id, buyer_id=self.buyer.id)
        buyer_types = self.types_for(self.buyer.id)
        seller_types = self.types_for(self.seller.id)
        for t in ('seller_accepted', 'ready_for_handover', 'order_completed'):
            self.assertIn(t, buyer_types)
        self.assertIn('seller_order_completed', seller_types)
        completed = Notification.objects.get(user_id=self.buyer.id, type='order_completed')
        self.assertIn('خرید محصول مورد نظرت تکمیل شد. مبارک!', completed.message)
        self.assertEqual(completed.link, f'/orders/{order.id}/')
        seller_done = Notification.objects.get(user_id=self.seller.id, type='seller_order_completed')
        self.assertEqual(seller_done.link, '/sell/wallet/')
        # Replaying the completion hook is idempotent.
        before = Notification.objects.filter(user_id=self.buyer.id, type='order_completed').count()
        notify_order(order, 'order_completed', 'completed')
        self.assertEqual(
            Notification.objects.filter(user_id=self.buyer.id, type='order_completed').count(),
            before,
        )

    def test_rejection_refund_success_and_failure_events(self):
        order = create_paid_order(self.buyer, self.product)
        reject_and_refund_order(order, seller_id=self.seller.id)
        buyer_types = self.types_for(self.buyer.id)
        self.assertIn('order_rejected', buyer_types)
        self.assertIn('refund_pending', buyer_types)
        self.assertIn('refund_completed', buyer_types)
        self.assertEqual(
            Notification.objects.filter(user_id=self.buyer.id, type='refund_pending').count(),
            1,
        )

        # A failing gateway refund produces the refund_failed notification.
        old_mode = os.environ.get('MOCK_REFUND_MODE')
        os.environ['MOCK_REFUND_MODE'] = 'fail'
        try:
            second = create_paid_order(self.buyer, self.product)
            reject_and_refund_order(second, seller_id=self.seller.id)
        finally:
            if old_mode is None:
                os.environ.pop('MOCK_REFUND_MODE', None)
            else:
                os.environ['MOCK_REFUND_MODE'] = old_mode
        failed = Notification.objects.filter(user_id=self.buyer.id, type='refund_failed')
        self.assertEqual(failed.count(), 1)
        self.assertIn(TEXTS['refund_failed'], failed.first().message)

    def test_payout_details_approved_legacy_insert_and_payout_events(self):
        self.fund_seller()
        approve_payout_details(self.seller, self.admin)
        details_note = Notification.objects.filter(
            user_id=self.seller.id, type='payout_details_approved'
        )
        self.assertEqual(details_note.count(), 1)
        self.assertIsNone(details_note.first().event_key)
        self.assertTrue(
            Notification.objects.filter(
                user_id=self.seller.id, type='payout_details_approved'
            ).exists()
        )

        p1 = request_payout(self.seller, amount=500000)
        reject_payout(self.admin, p1.id, reason='fake test reject')
        self.assertEqual(
            Notification.objects.filter(user_id=self.seller.id, type='payout_rejected').count(), 1
        )
        p2 = request_payout(self.seller, amount=500000)
        mark_payout_paid(self.admin, p2.id, bank_reference='FAKE-TEST-REF')
        self.assertEqual(
            Notification.objects.filter(user_id=self.seller.id, type='payout_paid').count(), 1
        )
        p3 = request_payout(self.seller, amount=500000)
        mark_payout_paid(self.admin, p3.id, bank_reference='FAKE-TEST-REF-2')
        mark_payout_failed(self.admin, p3.id, reason='fake bank failed')
        self.assertEqual(
            Notification.objects.filter(user_id=self.seller.id, type='payout_paid').count(), 2
        )
        self.assertEqual(
            Notification.objects.filter(user_id=self.seller.id, type='payout_failed').count(), 1
        )
        for ntype in ('payout_paid', 'payout_rejected', 'payout_failed'):
            n = Notification.objects.filter(user_id=self.seller.id, type=ntype).first()
            self.assertEqual(n.link, '/sell/wallet/')
        # The seller can see these on the notifications page.
        client = self.login(self.seller)
        page = client.get('/notifications/')
        self.assertContains(page, TEXTS['payout_paid'])
        self.assertContains(page, TEXTS['payout_rejected'])
        self.assertContains(page, TEXTS['payout_failed'])
        self.assertContains(page, TEXTS['payout_details_approved'])

    def test_application_approved_and_rejected_notifications(self):
        applicant = make_user(new_phone('0935'), roles=('buyer',))
        apply_for_seller(
            applicant,
            store_name='Applicant Store',
            description='',
            activity_category=self.category.name,
            dorm_building='D1',
            terms_accepted=True,
        )
        admin_review_seller(self.admin, applicant.id, 'reject', reason='fake incomplete docs')
        self.assertEqual(self.types_for(applicant.id), ['application_rejected'])
        apply_for_seller(
            applicant,
            store_name='Applicant Store',
            description='fixed',
            activity_category=self.category.name,
            dorm_building='D1',
            terms_accepted=True,
        )
        admin_review_seller(self.admin, applicant.id, 'approve', reason='fake approved now')
        self.assertEqual(self.types_for(applicant.id), ['application_rejected', 'application_approved'])
        approved = Notification.objects.get(user_id=applicant.id, type='application_approved')
        self.assertEqual(approved.link, '/sell/apply/')
        self.assertIn(TEXTS['application_approved'], approved.message)

    def test_payment_reminder_and_sla_warning_are_idempotent(self):
        now = timezone.now()
        # Pending order close to expiry gets one gentle reminder.
        add_to_cart(self.buyer.id, self.product.id, quantity=1)
        summary = cart_summary(self.buyer.id)
        checkout(
            self.buyer.id,
            idempotency_key='notify-pending-1',
            callback_url=CALLBACK_PATH,
            displayed_subtotal=summary['subtotal_p'],
            displayed_amount=summary['amount_a'],
        )
        pending = self.buyer.orders.filter(order_status='pending_payment').first()
        self.assertIsNotNone(pending)
        from orders.models import Order
        Order.objects.filter(id=pending.id).update(expires_at=now + timedelta(minutes=5))
        result = notify_order_reminders(now=now)
        self.assertEqual(result['payment_reminders'], 1)
        self.assertEqual(
            Notification.objects.filter(user_id=self.buyer.id, type='payment_reminder').count(), 1
        )
        reminder = Notification.objects.get(user_id=self.buyer.id, type='payment_reminder')
        self.assertIn('هنوز پولش رو ندادی', reminder.message)
        # Running the job again creates no duplicate.
        result2 = notify_order_reminders(now=now)
        self.assertEqual(result2['payment_reminders'], 0)
        self.assertEqual(
            Notification.objects.filter(user_id=self.buyer.id, type='payment_reminder').count(), 1
        )

        # A paid order at 80% of the seller SLA gets one warning through the job.
        order = create_paid_order(self.buyer, self.product)
        Order.objects.filter(id=order.id).update(
            paid_at=now - timedelta(minutes=4),
            sla_deadline_at=now + timedelta(minutes=1),
        )
        enforce_seller_sla(now=now)
        self.assertEqual(
            Notification.objects.filter(user_id=self.seller.id, type='sla_warning').count(), 1
        )
        # Calling the scheduler job twice does not duplicate the warning.
        enforce_seller_sla(now=now)
        self.assertEqual(
            Notification.objects.filter(user_id=self.seller.id, type='sla_warning').count(), 1
        )
        order.refresh_from_db()
        self.assertEqual(order.order_status, 'awaiting_seller')
