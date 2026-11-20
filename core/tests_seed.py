from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from catalog.models import Category, SellerProfile
from core.models import AuditLog, Product, Store, User, UserRole

ADMIN_PHONES = ('09000000000', '09000000009')
BUYER_PHONES = ('09000000001', '09000000002', '09000000003')
SELLER_PHONES = ('09000000011', '09000000012')
PENDING_SELLER_PHONE = '09000000013'
CATEGORY_NAMES = {'Cosmetics', 'Food', 'Clothing', 'Handmade'}


@override_settings(PAYMENT_MODE='mock')
class SeedDemoTests(TestCase):
    def seed(self):
        stdout = StringIO()
        call_command('seed_demo', stdout=stdout)
        return stdout.getvalue()

    def test_creates_expected_rows(self):
        output = self.seed()

        # Users and roles
        self.assertEqual(User.objects.count(), 8)
        for phone in ADMIN_PHONES:
            user = User.objects.get(phone=phone)
            self.assertTrue(
                UserRole.objects.filter(user_id=user.id, role='admin', status='active').exists()
            )
        for phone in BUYER_PHONES:
            user = User.objects.get(phone=phone)
            self.assertTrue(
                UserRole.objects.filter(user_id=user.id, role='buyer', status='active').exists()
            )
            self.assertFalse(
                UserRole.objects.filter(user_id=user.id, role='seller', status='active').exists()
            )
        self.assertTrue(User.objects.get(phone='09000000000').phone == '09000000000')

        # Two approved sellers, each with one store
        for phone in SELLER_PHONES:
            user = User.objects.get(phone=phone)
            profile = SellerProfile.objects.get(user_id=user.id)
            self.assertEqual(profile.review_status, 'approved')
            self.assertTrue(Store.objects.filter(seller_id=user.id).exists())
        self.assertEqual(Store.objects.count(), 2)

        # The third seller stays pending so the admin approval screen has work
        pending = User.objects.get(phone=PENDING_SELLER_PHONE)
        pending_profile = SellerProfile.objects.get(user_id=pending.id)
        self.assertEqual(pending_profile.review_status, 'pending_review')
        self.assertFalse(Store.objects.filter(seller_id=pending.id).exists())

        # Categories
        self.assertEqual(
            set(Category.objects.values_list('name', flat=True)),
            CATEGORY_NAMES,
        )

        # Products
        self.assertEqual(Product.objects.count(), 8)
        self.assertEqual(Product.objects.get(name='Last Item Demo').stock_on_hand, 1)
        self.assertTrue(Product.objects.filter(stock_on_hand=0).exists())
        self.assertTrue(Product.objects.filter(is_active=False).exists())
        self.assertTrue(Product.objects.filter(is_active=True, stock_on_hand__gt=0).exists())

        # Service functions wrote the audit trail
        actions = set(AuditLog.objects.values_list('action', flat=True))
        self.assertIn('seller_application.approved', actions)
        self.assertIn('store.created', actions)
        self.assertIn('product.created', actions)
        self.assertEqual(AuditLog.objects.filter(action='seller_application.approved').count(), 2)
        self.assertEqual(AuditLog.objects.filter(action='store.created').count(), 2)
        self.assertEqual(AuditLog.objects.filter(action='product.created').count(), 8)

        # Login instructions name the Dev Inbox and every role
        self.assertIn('/dev/inbox/', output)
        self.assertIn('09000000000', output)
        self.assertIn('09000000011', output)
        self.assertIn('09000000001', output)

    def test_is_idempotent(self):
        self.seed()
        first = {
            'users': User.objects.count(),
            'categories': Category.objects.count(),
            'profiles': SellerProfile.objects.count(),
            'stores': Store.objects.count(),
            'products': Product.objects.count(),
            'audit': AuditLog.objects.count(),
        }

        second_output = self.seed()
        second = {
            'users': User.objects.count(),
            'categories': Category.objects.count(),
            'profiles': SellerProfile.objects.count(),
            'stores': Store.objects.count(),
            'products': Product.objects.count(),
            'audit': AuditLog.objects.count(),
        }

        self.assertEqual(first, second)
        self.assertEqual(second['products'], 8)
        self.assertIn('created this run: none', second_output)

    @override_settings(PAYMENT_MODE='live')
    def test_refuses_in_live_mode(self):
        with self.assertRaises(CommandError):
            call_command('seed_demo', stdout=StringIO())

        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(Category.objects.count(), 0)
        self.assertEqual(Product.objects.count(), 0)
