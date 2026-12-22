"""CHANGE 1 form audit: invalid submissions show a clear Persian error.

The phone/OTP request bug (an error swallowed and never rendered) was the only
missing-validation-display defect found. These tests pin the behaviour of the
other audited forms so a future refactor cannot silently hide their errors:
seller application, store, product, admin category, checkout and payout
details. Form-based screens render field errors next to the input; raw-POST
screens use the shared messages block in ``templates/base.html``.
"""
from django.test import Client, override_settings
from django.utils import timezone

from accounts.tests_flows import make_user as make_password_user
from catalog.models import SellerProfile
from wallet.support import WalletTestCaseBase

REQUIRED_FA = 'این فیلد لازم است.'


@override_settings(PAYMENT_MODE='mock')
class FormErrorDisplayTests(WalletTestCaseBase):
    def client_for(self, user):
        client = Client()
        client.force_login(user)
        return client

    def test_seller_application_errors_are_rendered(self):
        buyer = self.client_for(self.buyer)
        response = buyer.post('/sell/apply/', {})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, REQUIRED_FA)
        self.assertContains(response, 'class="errorlist"')

    def test_seller_store_errors_are_rendered(self):
        # A freshly approved seller who has not created a store yet.
        new_seller = make_password_user('09360000002', roles=('buyer', 'seller'))
        SellerProfile.objects.create(
            user_id=new_seller.id,
            store_name='Fresh Shop',
            description='',
            activity_category=self.category.name,
            dorm_building='D2',
            review_status='approved',
            terms_accepted_at=timezone.now(),
        )
        seller = self.client_for(new_seller)
        response = seller.post('/sell/store/', {})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, REQUIRED_FA)
        self.assertContains(response, 'class="errorlist"')

    def test_seller_product_errors_are_rendered(self):
        seller = self.client_for(self.seller)
        response = seller.post('/sell/products/new/', {})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, REQUIRED_FA)
        self.assertContains(response, 'class="errorlist"')

    def test_admin_category_errors_are_rendered(self):
        admin = self.client_for(self.admin)
        response = admin.post(f'/manage/categories/{self.category.id}/edit/', {'name': ''})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, REQUIRED_FA)
        self.assertContains(response, 'class="errorlist"')

    def test_checkout_error_is_shown_to_the_buyer(self):
        buyer = self.client_for(self.buyer)
        response = buyer.post(
            '/checkout/start/',
            {
                'idempotency_key': 'fake-key-for-empty-cart',
                'displayed_subtotal': '0',
                'displayed_amount': '0',
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'سبد خرید شما خالی است.')

    def test_payout_details_error_is_shown_to_the_seller(self):
        seller = self.client_for(self.seller)
        response = seller.post(
            '/sell/wallet/payout-details/',
            {'legal_name': '', 'national_id': '', 'iban': ''},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'نام و نام خانوادگی قانونی الزامی است.')
