"""Focused tests for Phase A of the usability fixes (2026-12-24)."""
import importlib

from django.apps import apps as django_apps
from django.test import TestCase

from catalog.forms import SellerApplicationForm
from catalog.models import Category, SellerProfile
from catalog.tests import (
    CatalogBase,
    login_client,
    make_approved_seller,
    make_category,
    make_store,
    make_user,
)
from core.models import Store


class PersianCategoryMigrationTests(TestCase):
    def test_renames_only_old_seed_names_and_adds_other(self):
        module = importlib.import_module('catalog.migrations.0002_persian_categories')
        old_names = ('Cosmetics', 'Food', 'Clothing', 'Handmade')
        for name in old_names:
            Category.objects.create(name=name, is_active=True, sort_order=1)
        custom = Category.objects.create(name='Admin Own Category', is_active=True, sort_order=99)

        module.forwards(django_apps, None)

        self.assertEqual(
            set(Category.objects.values_list('name', flat=True)),
            {
                'آرایشی و بهداشتی',
                'خوراکی و شیرینی',
                'پوشاک',
                'صنایع دستی',
                'Admin Own Category',
            },
        )
        self.assertTrue(Category.objects.filter(pk=custom.pk, name='Admin Own Category').exists())
        self.assertFalse(Category.objects.filter(name='سایر').exists())

        module.backwards(django_apps, None)
        self.assertTrue(Category.objects.filter(name='Handmade').exists())
        self.assertTrue(Category.objects.filter(name='Admin Own Category').exists())


class OtherCategoryApplicationTests(CatalogBase):
    def test_other_category_accepts_optional_description(self):
        make_category('سایر')
        buyer = make_user('09122000001', roles=('buyer',))
        client = login_client(buyer)
        page = client.get('/sell/apply/')
        self.assertContains(page, 'توضیحات (اختیاری)')
        self.assertContains(page, 'سایر')
        form = SellerApplicationForm()
        self.assertFalse(form.fields['description'].required)
        response = client.post('/sell/apply/', {
            'store_name': 'Other Shop',
            'description': '',
            'activity_category': 'سایر',
            'dorm_building': 'Dorm A',
            'terms_accepted': 'on',
        })
        self.assertEqual(response.status_code, 302)
        profile = SellerProfile.objects.get(user_id=buyer.id)
        self.assertEqual(profile.activity_category, 'سایر')
        self.assertEqual(profile.description, '')


class SingleLogoutAndSecurityTests(CatalogBase):
    def test_header_has_one_logout_and_account_holds_logout_all(self):
        buyer = make_user('09122000002', roles=('buyer',))
        client = login_client(buyer)
        home = client.get('/')
        html = home.content.decode()
        self.assertEqual(html.count('action="/accounts/logout/"'), 1)
        self.assertNotIn('action="/accounts/sessions/revoke/"', html)
        self.assertIn('خروج', html)

        account = client.get('/account/')
        account_html = account.content.decode()
        self.assertIn('id="account-security"', account_html)
        self.assertIn('امنیت', account_html)
        self.assertIn('action="/accounts/sessions/revoke/"', account_html)
        self.assertEqual(account_html.count('action="/accounts/logout/"'), 1)


class RoomConsentDismissTests(CatalogBase):
    def setUp(self):
        super().setUp()
        self.cat = make_category('خوراکی و شیرینی')
        self.seller, _ = make_approved_seller('09122000011', cat=self.cat)
        self.store = make_store(self.seller, self.cat, 'DismissStore')
        Store.objects.filter(id=self.store.id).update(
            room_consent_prompted=False, show_public_room=False, public_room_label=''
        )
        self.store.refresh_from_db()
        self.seller_client = login_client(self.seller)

    def test_only_sellers_without_a_choice_see_modal_and_dismiss_persists(self):
        buyer = make_user('09122000012', roles=('buyer',))
        self.assertNotContains(login_client(buyer).get('/'), 'id="room-consent-modal"')
        self.assertNotContains(login_client(buyer).get('/account/'), 'id="room-consent-modal"')

        page = self.seller_client.get('/sell/products/')
        self.assertContains(page, 'id="room-consent-modal"')
        self.assertContains(page, 'دیگه نشون نده')
        self.assertContains(page, 'value="dismiss"')
        self.assertContains(page, 'aria-label="بستن (ناشناس می‌مونم)"')

        response = self.seller_client.post('/sell/store/room-consent/', {
            'action': 'dismiss', 'next': '/sell/products/',
        })
        self.assertEqual(response.status_code, 302)
        self.store.refresh_from_db()
        self.assertFalse(self.store.show_public_room)
        self.assertTrue(self.store.room_consent_prompted)
        for url in ('/sell/products/', '/sell/store/', '/sell/orders/', '/sell/wallet/'):
            self.assertNotContains(self.seller_client.get(url), 'id="room-consent-modal"', msg_prefix=url)
