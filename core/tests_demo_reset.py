"""Phase 9 step 6: one-click demo reset tests (PRD 12.5, F-17, AC-12).

The reset is exercised through the real admin POST and through the service.
A dirty database (unpaid order, paid order, failed refund, payout request,
changed demo/system settings) must return to exactly the fresh ``seed_demo``
semantic state, a second reset must change nothing, and live/non-admin/wrong
token/CSRF requests must change nothing while the append-only triggers stay
enabled throughout.
"""
import os
from io import StringIO
from unittest import mock

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cart.models import Cart
from cart.services import add_to_cart, cart_summary
from core.demo_reset import ResetRefused, reset_demo_data
from core.models import AuditLog, Product, User, UserRole
from ledger.services import ledger_is_balanced, wallet_matches_ledger
from orders.checkout import CALLBACK_PATH, checkout
from orders.models import Order
from orders.services import transition_order
from refunds.models import Refund
from refunds.services import poll_refunds
from wallet.crypto import KEY_ENV
from wallet.models import PayoutRequest
from wallet.services import get_wallet, request_payout
from wallet.support import approve_payout_details, create_paid_order

ADMIN_PHONE = '09000000000'
SELLER_PHONE = '09000000011'
BUYER_PHONE = '09000000001'

DOMAIN_TABLES = (
    'app_user', 'user_role', 'otp_challenge', 'otp_rate_counter',
    'seller_profile', 'category', 'store', 'product', 'product_image', 'cart',
    'cart_item', 'shop_order', 'order_item', 'order_status_history',
    'stock_reservation', 'stock_movement', 'payment', 'payment_event',
    'refund', 'ledger_transaction', 'ledger_entry', 'payout_request',
    'system_setting', 'system_setting_history', 'audit_log', 'dispute',
    'notification', 'reconciliation_run', 'reconciliation_mismatch',
    'mock_gateway.mock_transaction', 'demo.dev_inbox', 'demo.setting',
)


@override_settings(PAYMENT_MODE='mock')
class DemoResetTests(TestCase):
    def setUp(self):
        self._old_key = os.environ.get(KEY_ENV)
        os.environ[KEY_ENV] = Fernet.generate_key().decode('ascii')

    def tearDown(self):
        if self._old_key is None:
            os.environ.pop(KEY_ENV, None)
        else:
            os.environ[KEY_ENV] = self._old_key

    def seed(self):
        out = StringIO()
        call_command('seed_demo', stdout=out)
        return out.getvalue()

    def login_admin(self, phone=ADMIN_PHONE):
        admin = User.objects.get(phone=phone)
        client = Client()
        client.force_login(admin)
        return client, admin

    def counts(self):
        result = {}
        with connection.cursor() as cur:
            for table in DOMAIN_TABLES:
                cur.execute(f'SELECT count(*) FROM {table}')
                result[table] = cur.fetchone()[0]
        return result

    def audit_actions(self):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT action, count(*) FROM audit_log WHERE action <> 'demo.reset' "
                'GROUP BY action ORDER BY action'
            )
            return dict(cur.fetchall())

    def snapshot(self):
        """Semantic fresh-seed snapshot (ignores surrogate ids/timestamps)."""
        users = {}
        for user in User.objects.all().order_by('phone'):
            users[user.phone] = {
                'display_name': user.display_name,
                'status': user.status,
                'roles': sorted(
                    UserRole.objects.filter(user_id=user.id)
                    .values_list('role', flat=True)
                ),
            }
        sellers = {}
        for phone in (SELLER_PHONE, '09000000012', '09000000013'):
            user = User.objects.get(phone=phone)
            sellers[phone] = get_wallet(user.id)
        with connection.cursor() as cur:
            cur.execute(
                'SELECT phone, review_status, store_name, payout_details_status '
                'FROM seller_profile sp JOIN app_user u ON u.id = sp.user_id '
                'ORDER BY phone'
            )
            profiles = cur.fetchall()
            cur.execute(
                'SELECT c.name, c.is_active, c.sort_order FROM category c ORDER BY c.name'
            )
            categories = cur.fetchall()
            cur.execute(
                'SELECT u.phone, s.name, s.status, c.name, s.image_path '
                'FROM store s JOIN app_user u ON u.id = s.seller_id '
                'JOIN category c ON c.id = s.category_id ORDER BY s.name'
            )
            stores = cur.fetchall()
            cur.execute(
                'SELECT u.phone, p.name, p.price, p.stock_on_hand, p.stock_reserved, '
                'p.is_active, c.name, p.description '
                'FROM product p JOIN store s ON s.id = p.store_id '
                'JOIN app_user u ON u.id = s.seller_id '
                'JOIN category c ON c.id = p.category_id ORDER BY p.name'
            )
            products = cur.fetchall()
            cur.execute('SELECT key, value_int FROM system_setting ORDER BY key')
            system_settings = cur.fetchall()
            cur.execute('SELECT key, value FROM demo.setting ORDER BY key')
            demo_settings = cur.fetchall()
            cur.execute(
                'SELECT order_status, payment_status, settlement_status, subtotal_p, '
                'amount_a, commission_c, seller_net_s, b.phone, sp.phone '
                'FROM shop_order o JOIN app_user b ON b.id = o.buyer_id '
                'JOIN app_user sp ON sp.id = o.seller_id ORDER BY o.id'
            )
            orders = cur.fetchall()
            cur.execute(
                'SELECT status, amount FROM payment ORDER BY id'
            )
            payments = cur.fetchall()
            cur.execute(
                'SELECT event_type, count(*) FROM ledger_transaction '
                'GROUP BY event_type ORDER BY event_type'
            )
            ledger_tx = cur.fetchall()
            cur.execute(
                'SELECT account, COALESCE(SUM(amount), 0), count(*) FROM ledger_entry '
                'GROUP BY account ORDER BY account'
            )
            ledger_entries = cur.fetchall()
            cur.execute(
                'SELECT amount, status, scenario, refund_status '
                'FROM mock_gateway.mock_transaction ORDER BY amount, status'
            )
            mock_tx = cur.fetchall()
            cur.execute(
                'SELECT p.name, oi.quantity, oi.unit_price, os.from_status, os.to_status '
                'FROM order_item oi JOIN product p ON p.id = oi.product_id '
                'JOIN order_status_history os ON os.order_id = oi.order_id '
                'ORDER BY oi.id, os.id'
            )
            order_items = cur.fetchall()
        return {
            'counts': self.counts(),
            'users': users,
            'profiles': profiles,
            'categories': categories,
            'stores': stores,
            'products': products,
            'system_settings': system_settings,
            'demo_settings': demo_settings,
            'sellers': {phone: dict(wallet) for phone, wallet in sellers.items()},
            'orders': orders,
            'payments': payments,
            'ledger_tx': ledger_tx,
            'ledger_entries': ledger_entries,
            'mock_tx': mock_tx,
            'order_items': order_items,
            'audit_actions': self.audit_actions(),
            'ledger_balanced': ledger_is_balanced(),
            'wallets_match': all(wallet_matches_ledger(user.id) for user in User.objects.all()),
            'failed_refunds': Refund.objects.filter(status='failed').count(),
            'payout_requests': PayoutRequest.objects.count(),
        }

    def assert_triggers_enabled(self):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT c.relname, t.tgname, t.tgenabled FROM pg_trigger t "
                'JOIN pg_class c ON c.oid = t.tgrelid '
                "WHERE NOT t.tgisinternal AND c.relname IN "
                "('ledger_entry','ledger_transaction','audit_log') "
                'ORDER BY c.relname, t.tgname'
            )
            rows = cur.fetchall()
        self.assertGreaterEqual(len(rows), 8, rows)
        self.assertTrue(all(enabled == 'O' for _table, _name, enabled in rows), rows)
        names = {name for _table, name, _enabled in rows}
        for table in ('ledger_entry', 'ledger_transaction', 'audit_log'):
            self.assertIn(f'{table}_immutable', names)
            self.assertIn(f'{table}_no_truncate', names)

    def make_dirty_state(self):
        """Create orders, a failed refund, a payout request and changed settings."""
        seller = User.objects.get(phone=SELLER_PHONE)
        buyer = User.objects.get(phone=BUYER_PHONE)
        admin = User.objects.get(phone=ADMIN_PHONE)

        # Unpaid pending order + non-empty cart.
        product = Product.objects.get(name='روغن آرگان مو')
        Cart.objects.filter(user_id=buyer.id).delete()
        add_to_cart(buyer.id, product.id, quantity=1)
        summary = cart_summary(buyer.id)
        checkout(
            buyer.id,
            idempotency_key='dirty-pending-order',
            callback_url=CALLBACK_PATH,
            displayed_subtotal=summary['subtotal_p'],
            displayed_amount=summary['amount_a'],
        )

        # Paid order that is then rejected and lands in the failed-refund queue.
        refund_product = Product.objects.get(name='کیک شکلاتی خانگی')
        order = create_paid_order(buyer, refund_product, key='dirty-refund-order')
        seller_two = User.objects.get(phone='09000000012')
        order = transition_order(
            order,
            'rejected',
            actor_type='seller',
            actor_user_id=seller_two.id,
            reason='dirty out of stock',
        )
        with mock.patch.dict(os.environ, {'MOCK_REFUND_MODE': 'fail'}):
            poll_refunds(threshold_seconds=0)
        self.assertEqual(Refund.objects.filter(status='failed').count(), 1)

        # Payout request using real wallet services on the seeded seller.
        approve_payout_details(seller, admin)
        payout = request_payout(seller, amount=600_000)
        self.assertEqual(payout.status, 'requested')

        # Change a demo setting and a system setting so restore is proven.
        client, _ = self.login_admin()
        response = client.post(reverse('demo_set_refund_mode'), {'mode': 'fail'})
        self.assertEqual(response.status_code, 302)
        with connection.cursor() as cur:
            cur.execute("UPDATE system_setting SET value_int = 777 WHERE key = 'commission_bps'")
            cur.execute(
                "INSERT INTO demo.dev_inbox (phone, code) VALUES (%s, %s)",
                ['09000000000', '999999'],
            )
        self.assertGreater(Order.objects.count(), 1)

    def test_reset_restores_fresh_seed_from_dirty_state_and_is_idempotent(self):
        self.seed()
        baseline = self.snapshot()
        self.assertEqual(baseline['counts']['app_user'], 8)
        self.assertEqual(baseline['counts']['category'], 5)
        self.assertEqual(baseline['counts']['product'], 8)
        self.assertEqual(baseline['profiles'][-1][1], 'pending_review')
        self.assertGreater(baseline['sellers'][SELLER_PHONE]['available'], 500_000)
        self.assertEqual(baseline['system_settings'][0], ('auto_complete_hours', 48))
        self.assert_triggers_enabled()

        self.make_dirty_state()
        dirty = self.snapshot()
        self.assertNotEqual(dirty['counts'], baseline['counts'])
        self.assertEqual(dirty['failed_refunds'], 1)
        self.assertEqual(dirty['payout_requests'], 1)
        self.assertIn(('mock_refund_mode', 'fail'), dirty['demo_settings'])
        self.assertIn(('commission_bps', 777), dirty['system_settings'])
        old_admin_id = User.objects.get(phone=ADMIN_PHONE).id

        client, _ = self.login_admin()
        response = client.post(
            reverse('demo_reset'),
            {
                'confirmation': 'RESET-DEMO',
                'reason': 'reset after dirty demo state',
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'داده‌های نمایشی بازنشانی')
        self.assertContains(response, 'کنترل‌های نمایش')

        reset_snapshot = self.snapshot()
        # Exactly the required demo.reset Audit Log row is new.
        self.assertEqual(
            reset_snapshot['counts']['audit_log'],
            baseline['counts']['audit_log'] + 1,
        )
        reset_snapshot['counts']['audit_log'] -= 1
        self.assertEqual(reset_snapshot, baseline)
        new_admin = User.objects.get(phone=ADMIN_PHONE)
        self.assertNotEqual(new_admin.id, old_admin_id)
        reset_audit = AuditLog.objects.get(action='demo.reset')
        self.assertEqual(reset_audit.actor_user_id, new_admin.id)
        self.assertEqual(reset_audit.reason, 'reset after dirty demo state')
        self.assertEqual(reset_audit.before_state['counts']['payout_request'], 1)
        self.assertEqual(reset_audit.after_state['counts']['app_user'], 8)
        self.assertEqual(reset_audit.after_state['counts']['product'], 8)
        self.assertEqual(reset_audit.after_state['counts']['payout_request'], 0)
        self.assertIsNotNone(reset_audit.ip)
        self.assert_triggers_enabled()

        # The DELETE append-only triggers really are active again.
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute('DELETE FROM ledger_entry')
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cur:
            cur.execute('DELETE FROM audit_log')

        # Second reset: no semantic change; still exactly one reset audit row.
        response = client.post(
            reverse('demo_reset'),
            {
                'confirmation': 'RESET-DEMO',
                'reason': 'second reset must be idempotent',
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        second_snapshot = self.snapshot()
        # The second reset replaces the previous reset row with its own, so the
        # semantic seed state and total row counts do not change.
        self.assertEqual(
            second_snapshot['counts']['audit_log'],
            baseline['counts']['audit_log'] + 1,
        )
        second_snapshot['counts']['audit_log'] -= 1
        self.assertEqual(second_snapshot, baseline)
        self.assertEqual(AuditLog.objects.filter(action='demo.reset').count(), 1)
        second_audit = AuditLog.objects.get(action='demo.reset')
        self.assertEqual(
            second_audit.actor_user_id, User.objects.get(phone=ADMIN_PHONE).id
        )
        self.assertEqual(second_audit.reason, 'second reset must be idempotent')
        self.assertEqual(
            second_audit.before_state['counts']['app_user'], 8
        )
        self.assert_triggers_enabled()

    def test_wrong_token_blank_reason_csrf_and_methods_change_nothing(self):
        self.seed()
        baseline = self.snapshot()
        client, _ = self.login_admin()

        for data in (
            {'confirmation': 'RESET', 'reason': 'bad token'},
            {'confirmation': '', 'reason': 'blank token'},
            {'confirmation': 'RESET-DEMO', 'reason': '   '},
        ):
            response = client.post(reverse('demo_reset'), data, follow=True)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.snapshot(), baseline)
            self.assertFalse(AuditLog.objects.filter(action='demo.reset').exists())

        # CSRF is mandatory and writes nothing.
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(User.objects.get(phone=ADMIN_PHONE))
        response = csrf_client.post(
            reverse('demo_reset'),
            {'confirmation': 'RESET-DEMO', 'reason': 'no csrf'},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.snapshot(), baseline)

        # Admin GET is 405; anonymous and wrong-role are 404.
        self.assertEqual(client.get(reverse('demo_reset')).status_code, 405)
        anonymous = Client()
        self.assertEqual(
            anonymous.post(
                reverse('demo_reset'),
                {'confirmation': 'RESET-DEMO', 'reason': 'anonymous'},
            ).status_code,
            404,
        )
        buyer = Client()
        buyer.force_login(User.objects.get(phone=BUYER_PHONE))
        self.assertEqual(
            buyer.post(
                reverse('demo_reset'),
                {'confirmation': 'RESET-DEMO', 'reason': 'buyer'},
            ).status_code,
            404,
        )
        # Wrong-role access writes exactly its normal security.role_mismatch row.
        after = self.snapshot()
        self.assertEqual(after['counts']['audit_log'], baseline['counts']['audit_log'] + 1)
        self.assertEqual(after['audit_actions'].get('security.role_mismatch'), 1)
        after['counts']['audit_log'] -= 1
        after['audit_actions'].pop('security.role_mismatch')
        self.assertEqual(after, baseline)
        self.assert_triggers_enabled()

    @override_settings(PAYMENT_MODE='live')
    def test_live_mode_refuses_http_and_service_without_changing_anything(self):
        with override_settings(PAYMENT_MODE='mock'):
            self.seed()
            # Load the URLconf in the normal mock configuration; the live
            # decorator then re-checks the flag inside every view too.
            reverse('demo_controls')
        baseline = self.snapshot()
        admin = User.objects.get(phone=ADMIN_PHONE)
        client = Client()
        client.force_login(admin)

        response = client.post(
            reverse('demo_reset'),
            {'confirmation': 'RESET-DEMO', 'reason': 'live should refuse'},
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.snapshot(), baseline)

        with self.assertRaises(ResetRefused):
            reset_demo_data(
                admin,
                confirmation='RESET-DEMO',
                reason='direct service call in live',
            )
        self.assertEqual(self.snapshot(), baseline)
        self.assertFalse(AuditLog.objects.filter(action='demo.reset').exists())
        self.assert_triggers_enabled()

    def test_seed_failure_rolls_back_deletes_and_keeps_triggers_enabled(self):
        self.seed()
        baseline = self.snapshot()
        admin = User.objects.get(phone=ADMIN_PHONE)
        with mock.patch(
            'core.demo_reset.call_command', side_effect=RuntimeError('boom')
        ), self.assertRaises(RuntimeError):
            reset_demo_data(
                admin,
                confirmation='RESET-DEMO',
                reason='failure rollback test',
            )
        self.assertEqual(self.snapshot(), baseline)
        self.assertFalse(AuditLog.objects.filter(action='demo.reset').exists())
        self.assert_triggers_enabled()

    def test_non_seeded_admin_is_logged_out_but_reset_still_audited_with_phone(self):
        self.seed()
        # Add a non-seeded admin through the same real role table shape.
        now = timezone.now()
        with connection.cursor() as cur:
            cur.execute(
                "INSERT INTO app_user (phone, display_name, status, created_at) "
                "VALUES (%s, %s, 'active', %s) RETURNING id",
                ['09120000000', 'External Admin', now],
            )
            uid = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO user_role (user_id, role, status, created_at) "
                "VALUES (%s, 'admin', 'active', %s)",
                [uid, now],
            )
        external = User.objects.get(id=uid)
        client = Client()
        client.force_login(external)
        response = client.post(
            reverse('demo_reset'),
            {'confirmation': 'RESET-DEMO', 'reason': 'external admin reset'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(phone='09120000000').exists())
        audit = AuditLog.objects.get(action='demo.reset')
        self.assertIsNone(audit.actor_user_id)
        self.assertEqual(audit.after_state['actor_phone'], '09120000000')
        # Session was cleared, so Demo Controls is no longer accessible.
        self.assertEqual(client.get(reverse('demo_controls')).status_code, 404)
        self.assertEqual(User.objects.count(), 8)
