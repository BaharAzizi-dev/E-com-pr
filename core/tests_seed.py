from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from catalog.models import Category, SellerProfile
from core.models import AuditLog, Product, Store, User, UserRole
from ledger.models import LedgerEntry, LedgerTransaction
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from orders.models import Order
from wallet.services import get_payout_details_masked, get_wallet

ADMIN_PHONES = ('09000000000', '09000000009')
BUYER_PHONES = ('09000000001', '09000000002', '09000000003')
SELLER_PHONES = ('09000000011', '09000000012')
PENDING_SELLER_PHONE = '09000000013'
CATEGORY_NAMES = {'آرایشی و بهداشتی', 'خوراکی و شیرینی', 'پوشاک', 'صنایع دستی', 'سایر'}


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

        # Every seeded account has the one documented fake demo password,
        # stored only as a salted PBKDF2 hash (never plaintext).
        from core.management.commands.seed_demo import DEMO_PASSWORD

        for phone in (*ADMIN_PHONES, *BUYER_PHONES, *SELLER_PHONES, PENDING_SELLER_PHONE):
            user = User.objects.get(phone=phone)
            self.assertTrue(user.password and user.password.startswith('pbkdf2_'))
            self.assertNotEqual(user.password, DEMO_PASSWORD)
            self.assertTrue(user.check_password(DEMO_PASSWORD))

        # Login instructions name the password login page, the documented fake
        # demo password and every role.
        self.assertIn('/accounts/login/', output)
        self.assertIn(DEMO_PASSWORD, output)
        self.assertNotIn('/dev/inbox/', output)
        self.assertIn('09000000000', output)
        self.assertIn('09000000011', output)
        self.assertIn('09000000001', output)

    def test_demo_wallet_balance_comes_from_a_real_completed_order(self):
        output = self.seed()
        seller = User.objects.get(phone='09000000011')
        wallet = get_wallet(seller.id)
        self.assertGreater(wallet['available'], 500000)
        self.assertEqual(wallet['pending'], 0)
        self.assertEqual(wallet['payout_hold'], 0)
        self.assertEqual(wallet['lifetime_paid_out'], 0)
        self.assertTrue(wallet_matches_ledger(seller.id))
        self.assertTrue(ledger_is_balanced())

        # The available balance was produced by a real order that ran through
        # the cart, checkout, mock payment callback, seller fulfilment and
        # buyer completion services; no ledger row was hand-inserted.
        order = Order.objects.get(buyer__phone='09000000001', seller_id=seller.id)
        self.assertEqual(order.order_status, 'completed')
        self.assertEqual(order.payment_status, 'paid')
        self.assertEqual(order.settlement_status, 'credited')
        self.assertEqual(order.subtotal_p, 900000)
        self.assertGreater(order.seller_net_s, 500000)
        self.assertEqual(
            order.subtotal_p, order.commission_c + order.seller_net_s
        )
        self.assertEqual(
            set(
                Order.objects.get(pk=order.id).status_history.values_list(
                    'to_status', flat=True
                )
            ),
            {'awaiting_seller', 'accepted', 'ready_for_handover', 'completed'},
        )
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='order_completed', ref_type='order', ref_id=order.id
            ).count(),
            1,
        )
        self.assertEqual(
            LedgerTransaction.objects.filter(
                event_type='payment_paid', ref_type='order', ref_id=order.id
            ).count(),
            1,
        )
        for tx in LedgerTransaction.objects.all():
            self.assertEqual(
                sum(LedgerEntry.objects.filter(tx_id=tx.id).values_list('amount', flat=True)),
                0,
                f'transaction {tx.id} unbalanced',
            )
        self.assertIn('demo_wallet_order=1', output)
        # No payout details or request were faked by the seed.
        self.assertEqual(get_payout_details_masked(seller.id)['status'], 'none')

    def test_second_run_does_not_recreate_or_move_wallet_money(self):
        self.seed()
        seller = User.objects.get(phone='09000000011')
        first_wallet = get_wallet(seller.id)
        first_tx = LedgerTransaction.objects.count()
        first_entries = LedgerEntry.objects.count()
        first_orders = Order.objects.count()
        first_stock = dict(
            Product.objects.values_list('id', 'stock_on_hand')
        )

        second_output = self.seed()
        self.assertIn('created this run: none', second_output)
        self.assertIn('demo_wallet=1', second_output)
        self.assertEqual(get_wallet(seller.id), first_wallet)
        self.assertEqual(LedgerTransaction.objects.count(), first_tx)
        self.assertEqual(LedgerEntry.objects.count(), first_entries)
        self.assertEqual(Order.objects.count(), first_orders)
        self.assertEqual(
            dict(Product.objects.values_list('id', 'stock_on_hand')),
            first_stock,
        )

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
