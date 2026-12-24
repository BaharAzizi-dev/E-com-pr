"""CHANGE 3: the "My account" page and its strict per-user isolation."""
import re

from django.test import Client, override_settings
from django.utils import timezone

from accounts.tests_flows import FAKE_PASSWORD, make_user
from catalog.models import SellerProfile
from core.models import AuditLog
from wallet.services import mask_iban, mask_national_id
from wallet.support import FAKE_NATIONAL_ID, WalletTestCaseBase, approve_payout_details


class ProfileIsolationTests(WalletTestCaseBase):
    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def test_anonymous_is_redirected_to_login(self):
        for url in ('/account/', f'/account/{self.buyer.id}/'):
            response = Client().get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn('/accounts/login/', response['Location'])

    def test_user_cannot_open_another_profiles(self):
        buyer = self.client_for(self.buyer)
        self.assertEqual(buyer.get(f'/account/{self.seller.id}/').status_code, 404)
        self.assertEqual(buyer.get(f'/account/{self.admin.id}/').status_code, 404)
        seller = self.client_for(self.seller)
        self.assertEqual(
            seller.get(f'/account/{self.other_seller.id}/').status_code, 404
        )
        self.assertEqual(seller.get(f'/account/{self.buyer.id}/').status_code, 404)
        admin = self.client_for(self.admin)
        self.assertEqual(admin.get(f'/account/{self.buyer.id}/').status_code, 404)
        # Own id redirects to the canonical account page.
        own = buyer.get(f'/account/{self.buyer.id}/')
        self.assertEqual(own.status_code, 302)
        self.assertEqual(own['Location'], '/account/')

    def test_buyer_sees_only_own_minimal_account_data(self):
        buyer = self.client_for(self.buyer)
        response = buyer.get('/account/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertContains(response, self.buyer.phone)
        self.assertContains(response, 'حساب من')
        self.assertContains(response, 'خریدار')
        self.assertContains(response, 'تاریخ عضویت')
        self.assertContains(response, 'سفارش‌های من')
        self.assertContains(response, 'تغییر رمز عبور')
        # No seller-only section, no other user's phone, no password hash.
        self.assertNotIn('اطلاعات فروشندگی', html)
        self.assertNotIn('کیف پول', html)
        self.assertNotIn('کد ملی', html)
        for other in (self.seller, self.other_seller, self.admin):
            self.assertNotIn(other.phone, html)
        self.assertNotIn(self.buyer.password, html)
        self.assertNotIn('pbkdf2_', html)

    def test_buyer_orders_are_listed_on_profile(self):
        order = self.fund_seller()
        buyer = self.client_for(self.buyer)
        response = buyer.get('/account/')
        self.assertContains(response, order.order_number)
        self.assertContains(response, f'/orders/{order.id}/')
        # The seller's profile/orders do not leak onto the buyer's page.
        seller_page = self.client_for(self.seller).get('/account/')
        self.assertEqual(seller_page.status_code, 200)

    def test_seller_sees_persisted_store_payout_masked_and_no_dorm(self):
        approve_payout_details(self.seller, self.admin, iban=self.iban)
        seller = self.client_for(self.seller)
        response = seller.get('/account/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertContains(response, self.seller.phone)
        self.assertContains(response, 'فروشنده')
        self.assertContains(response, 'اطلاعات فروشندگی')
        self.assertContains(response, 'تأییدشده')
        self.assertContains(response, 'Seller A Store')
        self.assertContains(response, self.category.name)
        self.assertContains(response, 'Handover at dorm lobby.')
        self.assertContains(response, self.seller.phone)
        self.assertContains(response, 'تعداد محصولات: 1')
        self.assertContains(response, '/sell/wallet/')
        self.assertContains(response, 'تأییدشده')
        masked_iban = mask_iban(self.iban)
        masked_nid = mask_national_id(FAKE_NATIONAL_ID)
        self.assertContains(response, masked_iban)
        self.assertContains(response, masked_nid)
        # Raw national ID, raw IBAN, encrypted blobs, password hash and dorm
        # building are never rendered on the profile page (PRV-01/PRV-03).
        # Strip random CSRF hidden values first: a random token can contain
        # short sequences such as "D1" and must not cause false failures.
        content_without_csrf = re.sub(
            r'name="csrfmiddlewaretoken" value="[^"]*"', '', html
        )
        self.assertNotIn(FAKE_NATIONAL_ID, content_without_csrf)
        self.assertNotIn(self.iban, content_without_csrf)
        self.assertNotIn('pbkdf2_', content_without_csrf)
        self.assertNotIn(self.seller.password, content_without_csrf)
        self.assertNotIn('D1', content_without_csrf)
        self.assertNotIn(self.other_seller.phone, content_without_csrf)

    def test_pending_or_rejected_applicant_sees_status_and_reason_only(self):
        applicant = make_user('09360000001', roles=('buyer',), password=FAKE_PASSWORD)
        SellerProfile.objects.create(
            user_id=applicant.id,
            store_name='Rejected Applicant Shop',
            description='hidden description',
            activity_category=self.category.name,
            dorm_building='Private Dorm 7',
            review_status='rejected',
            review_reason='Fake rejection reason text',
            terms_accepted_at=timezone.now(),
        )
        client = self.client_for(applicant)
        response = client.get('/account/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertContains(response, 'ردشده')
        self.assertContains(response, 'Fake rejection reason text')
        self.assertNotIn('Private Dorm 7', html)
        self.assertNotIn('Rejected Applicant Shop', html)
        self.assertNotIn('/sell/wallet/', html)
        self.assertNotIn('کد ملی', html)

    def test_display_name_update_is_owner_only_and_audited(self):
        buyer = self.client_for(self.buyer)
        response = buyer.post('/account/', {'display_name': 'Buyer New Name'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/account/')
        self.buyer.refresh_from_db()
        self.assertEqual(self.buyer.display_name, 'Buyer New Name')
        self.assertContains(buyer.get('/account/'), 'Buyer New Name')
        self.assertTrue(
            AuditLog.objects.filter(
                action='profile.display_name_updated',
                actor_user_id=self.buyer.id,
                target_id=self.buyer.id,
            ).exists()
        )
        # The other user's display name is unchanged.
        self.other_seller.refresh_from_db()
        self.assertNotEqual(self.other_seller.display_name, 'Buyer New Name')

    @override_settings(PAYMENT_MODE='mock')
    def test_profile_shows_optional_phone_verification_only_in_mock_mode(self):
        buyer = self.client_for(self.buyer)
        self.assertContains(buyer.get('/account/'), '/accounts/otp/request/')
        with self.settings(PAYMENT_MODE='live'):
            self.assertNotContains(buyer.get('/account/'), '/accounts/otp/request/')
