"""Phase D tests: admin notifications, optional Telegram ID, admin user detail
page with contact audit, and phone/Telegram isolation between users."""
import os
import uuid

from django.db import connection
from django.test import Client, override_settings

from catalog.services import admin_review_seller, apply_for_seller
from core.models import AuditLog, Notification
from core.notification_messages import TEXTS
from core.notifications import notify_admins
from refunds.models import Refund
from refunds.services import fail_refund
from wallet.services import (
    admin_approve_payout_details,
    request_payout,
    submit_payout_details,
)
from wallet.support import (
    FAKE_LEGAL_NAME,
    FAKE_NATIONAL_ID,
    WalletTestCaseBase,
    create_paid_order,
    make_user,
    new_phone,
    reject_and_refund_order,
)


@override_settings(PAYMENT_MODE='mock')
class AdminNotificationTests(WalletTestCaseBase):
    def setUp(self):
        super().setUp()
        self.admin2 = make_user(new_phone('0901'), roles=('admin',))

    def admin_notes(self, ntype):
        return Notification.objects.filter(
            user_id__in=[self.admin.id, self.admin2.id], type=ntype
        )

    def test_seller_application_submitted_notifies_active_admins_once_per_event(self):
        applicant = make_user(new_phone('0935'), roles=('buyer',))
        apply_for_seller(
            applicant,
            store_name='Notify Applicant Store',
            description='',
            activity_category=self.category.name,
            dorm_building='Private Dorm X',
            terms_accepted=True,
        )
        notes = self.admin_notes('admin_seller_application_submitted')
        self.assertEqual(notes.count(), 2)
        self.assertEqual(set(notes.values_list('user_id', flat=True)),
                         {self.admin.id, self.admin2.id})
        for note in notes:
            self.assertEqual(note.message, TEXTS['admin_seller_application_submitted'])
            self.assertEqual(note.link, '/manage/seller-applications/')
            self.assertNotIn(applicant.phone, note.message)
            self.assertNotIn('Private Dorm X', note.message)
        # Re-applying after rejection is a new event, still once per admin.
        admin_review_seller(self.admin, applicant.id, 'reject', reason='fake reason')
        apply_for_seller(
            applicant,
            store_name='Notify Applicant Store',
            description='fixed',
            activity_category=self.category.name,
            dorm_building='Private Dorm X',
            terms_accepted=True,
        )
        self.assertEqual(self.admin_notes('admin_seller_application_submitted').count(), 4)
        # Replaying the same event key never duplicates.
        self.assertEqual(
            notify_admins('admin_seller_application_submitted', 'fixed-test-event'),
            2,
        )
        self.assertEqual(
            notify_admins('admin_seller_application_submitted', 'fixed-test-event'),
            0,
        )

    def test_only_active_admins_are_notified(self):
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE user_role SET status='revoked' WHERE user_id=%s AND role='admin'",
                [self.admin2.id],
            )
        self.assertEqual(notify_admins('admin_unknown_payment', 'active-check'), 1)
        self.assertFalse(
            Notification.objects.filter(
                user_id=self.admin2.id, event_key='admin:active-check'
            ).exists()
        )

    def test_payout_details_submitted_and_payout_requested_notify_admins(self):
        self.fund_seller()
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=self.iban,
        )
        details_notes = self.admin_notes('admin_payout_details_submitted')
        self.assertEqual(details_notes.count(), 2)
        for note in details_notes:
            self.assertEqual(note.message, TEXTS['admin_payout_details_submitted'])
            self.assertEqual(note.link, '/manage/payouts/')
            self.assertNotIn(self.iban, note.message)
            self.assertNotIn('0900', note.message)
        # Submitting identical details again is a no-op and adds no notification.
        submit_payout_details(
            self.seller,
            legal_name=FAKE_LEGAL_NAME,
            national_id=FAKE_NATIONAL_ID,
            iban=self.iban,
        )
        self.assertEqual(self.admin_notes('admin_payout_details_submitted').count(), 2)

        admin_approve_payout_details(self.admin, self.seller.id, reason='fake approved')
        payout = request_payout(self.seller, amount=500000)
        payout_notes = self.admin_notes('admin_payout_requested')
        self.assertEqual(payout_notes.count(), 2)
        for note in payout_notes:
            self.assertEqual(note.message, TEXTS['admin_payout_requested'])
            self.assertEqual(note.link, '/manage/payouts/')
            self.assertEqual(note.ref_id, payout.id)
            self.assertNotIn('500000', note.message)
            self.assertNotIn(self.iban, note.message)

    def test_refund_failed_notifies_admins_idempotently(self):
        old_mode = os.environ.get('MOCK_REFUND_MODE')
        os.environ['MOCK_REFUND_MODE'] = 'fail'
        try:
            order = create_paid_order(self.buyer, self.product)
            reject_and_refund_order(order, seller_id=self.seller.id)
        finally:
            if old_mode is None:
                os.environ.pop('MOCK_REFUND_MODE', None)
            else:
                os.environ['MOCK_REFUND_MODE'] = old_mode
        notes = self.admin_notes('admin_refund_failed')
        self.assertEqual(notes.count(), 2)
        for note in notes:
            self.assertEqual(note.message, TEXTS['admin_refund_failed'])
            self.assertEqual(note.link, '/manage/refunds/')
            self.assertNotIn(self.buyer.phone, note.message)
        refund = Refund.objects.get(order_id=order.id)
        fail_refund(refund.id, reason='fake repeated failure')
        self.assertEqual(self.admin_notes('admin_refund_failed').count(), 2)

    def test_unknown_payment_notifies_admins_without_sensitive_authority(self):
        authority = f'UNKNOWN-{uuid.uuid4().hex}'
        anonymous = Client()
        response = anonymous.get('/payment/callback/', {'Authority': authority})
        self.assertEqual(response.status_code, 404)
        notes = self.admin_notes('admin_unknown_payment')
        self.assertEqual(notes.count(), 2)
        for note in notes:
            self.assertEqual(note.message, TEXTS['admin_unknown_payment'])
            self.assertEqual(note.link, '/manage/orders/')
            self.assertNotIn(authority, note.event_key or '')
            self.assertNotIn(authority, note.message)
            self.assertNotIn(authority, note.link)
        # Same forged authority again is deduplicated.
        anonymous.get('/payment/callback/', {'Authority': authority})
        self.assertEqual(self.admin_notes('admin_unknown_payment').count(), 2)


@override_settings(PAYMENT_MODE='mock')
class TelegramProfileAndAdminDetailTests(WalletTestCaseBase):
    def test_profile_saves_validates_and_clears_telegram_id(self):
        self.buyer.telegram_id = '@before_tg'
        self.buyer.save(update_fields=['telegram_id'])
        client = self.login(self.buyer)
        page = client.get('/account/')
        self.assertContains(page, 'شناسهٔ تلگرام')
        self.assertContains(page, 'فقط برای خودتان و مدیران نمایش داده می‌شود')
        response = client.post('/account/', {
            'form_type': 'telegram', 'telegram_id': 'dorm_shop',
        })
        self.assertEqual(response.status_code, 302)
        self.buyer.refresh_from_db()
        self.assertEqual(self.buyer.telegram_id, '@dorm_shop')
        self.assertTrue(
            self.buyer.telegram_id in client.get('/account/').content.decode()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action='profile.telegram_id_updated',
                actor_user_id=self.buyer.id,
                target_id=self.buyer.id,
            ).exists()
        )
        bad = client.post('/account/', {
            'form_type': 'telegram', 'telegram_id': 'ab',
        })
        self.assertEqual(bad.status_code, 200)
        self.assertContains(bad, 'شناسهٔ تلگرام باید نام کاربری معتبر')
        self.buyer.refresh_from_db()
        self.assertEqual(self.buyer.telegram_id, '@dorm_shop')
        numeric = client.post('/account/', {
            'form_type': 'telegram', 'telegram_id': '123456789',
        })
        self.assertEqual(numeric.status_code, 302)
        self.buyer.refresh_from_db()
        self.assertEqual(self.buyer.telegram_id, '123456789')
        cleared = client.post('/account/', {
            'form_type': 'telegram', 'telegram_id': '',
        })
        self.assertEqual(cleared.status_code, 302)
        self.buyer.refresh_from_db()
        self.assertEqual(self.buyer.telegram_id, '')

    def test_buyers_and_sellers_never_see_other_phone_or_telegram(self):
        self.seller.telegram_id = '@seller_hidden_tg'
        self.seller.save(update_fields=['telegram_id'])
        self.other_seller.telegram_id = '@other_seller_hidden_tg'
        self.other_seller.save(update_fields=['telegram_id'])
        self.admin.telegram_id = '@admin_hidden_tg'
        self.admin.save(update_fields=['telegram_id'])
        hidden = [
            self.seller.phone, self.other_seller.phone, self.admin.phone,
            self.buyer.phone,
            '@seller_hidden_tg', '@other_seller_hidden_tg', '@admin_hidden_tg',
        ]
        buyer_client = self.login(self.buyer)
        buyer_html = buyer_client.get('/account/').content.decode()
        self.assertIn(self.buyer.phone, buyer_html)
        for value in hidden:
            if value != self.buyer.phone:
                self.assertNotIn(value, buyer_html)
        for url in ('/', f'/products/{self.product.id}/', '/rules/'):
            html = buyer_client.get(url).content.decode()
            for value in hidden:
                self.assertNotIn(value, html, msg=f'{value} leaked on {url}')
        seller_client = self.login(self.seller)
        seller_html = seller_client.get('/account/').content.decode()
        self.assertIn(self.seller.phone, seller_html)
        self.assertIn('@seller_hidden_tg', seller_html)
        for value in (self.buyer.phone, self.other_seller.phone, self.admin.phone,
                      '@other_seller_hidden_tg', '@admin_hidden_tg'):
            self.assertNotIn(value, seller_html)
        self.assertEqual(
            buyer_client.get(f'/account/{self.seller.id}/').status_code, 404
        )
        self.assertEqual(
            seller_client.get(f'/account/{self.buyer.id}/').status_code, 404
        )
        self.assertEqual(
            buyer_client.get(f'/manage/users/{self.seller.id}/').status_code, 404
        )
        self.assertEqual(
            seller_client.get(f'/manage/users/{self.buyer.id}/').status_code, 404
        )

    def test_admin_detail_shows_fields_and_audits_contact_view(self):
        self.buyer.telegram_id = '@buyer_tg_detail'
        self.buyer.save(update_fields=['telegram_id'])
        order = create_paid_order(self.buyer, self.product)
        admin_client = self.login(self.admin)
        listing = admin_client.get('/manage/users/')
        self.assertContains(listing, f'/manage/users/{self.buyer.id}/')
        response = admin_client.get(f'/manage/users/{self.buyer.id}/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(self.buyer.phone, html)
        self.assertIn('@buyer_tg_detail', html)
        self.assertIn('خریدار', html)
        self.assertIn(order.order_number, html)
        self.assertIn('اطلاعات تماس', html)
        audit = AuditLog.objects.filter(
            action='admin.user_contact_viewed',
            actor_user_id=self.admin.id,
            target_type='user',
            target_id=self.buyer.id,
        ).latest('id')
        audit_text = f'{audit.before_state} {audit.after_state} {audit.reason}'
        self.assertNotIn(self.buyer.phone, audit_text)
        self.assertNotIn('@buyer_tg_detail', audit_text)
        self.assertEqual(Client().get(f'/manage/users/{self.buyer.id}/').status_code, 302)

    def test_rules_page_states_telegram_privacy(self):
        html = Client().get('/rules/').content.decode()
        self.assertIn('شناسهٔ تلگرام', html)
        self.assertIn('فقط برای شما و مدیران', html)
        self.assertIn('در صفحه‌های عمومی یا برای خریدار/فروشندهٔ دیگر نشان داده نمی‌شود', html)
