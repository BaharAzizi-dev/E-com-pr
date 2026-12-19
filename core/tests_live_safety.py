"""Phase 10 step 4: live-mode safety verification (no live adapter built).

Proves the configured ``PAYMENT_MODE=live`` posture: startup refuses mock
switches and every demo override, every mock/Dev Inbox/Demo Controls/reset
route is 404 with no side effects, and live requests never read a
``demo.setting`` row or accept a simulated payment reference.
"""
import os
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import Client, SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.demo_controls import controls_state
from core.models import AuditLog
from core.settings_reader import (
    get_default_scenario,
    get_demo_setting,
    get_demo_timer_override,
    get_mock_refund_mode,
    get_system_setting,
)
from core.startup import validate_live_payment_mode
from orders.tests import make_user

ENABLING_QUERY = '?PAYMENT_MODE=mock&demo=1&admin=1&mock=1'
ENABLING_HEADERS = {
    'HTTP_X_PAYMENT_MODE': 'mock',
    'HTTP_X_DEMO': '1',
    'HTTP_X_ADMIN': '1',
    'HTTP_COOKIE': 'PAYMENT_MODE=mock; demo=1; admin=1',
}


class LiveModeStartupRefusalTests(SimpleTestCase):
    def _live(self, **overrides):
        values = {
            'PAYMENT_MODE': 'live',
            'SECRET_KEY': 'a-long-random-live-test-secret',
            'DEV_INBOX_ENABLED': False,
            'MOCK_PAYMENT_GATEWAY_ENABLED': False,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_live_mode_refuses_every_mock_setting_and_demo_override(self):
        for name in ('DEV_INBOX_ENABLED', 'MOCK_PAYMENT_GATEWAY_ENABLED'):
            with self.subTest(setting=name), self.assertRaisesMessage(
                ImproperlyConfigured, name
            ):
                validate_live_payment_mode(self._live(**{name: True}), environ={})

        for name in (
            'DEMO_RESERVATION_TTL_MIN',
            'DEMO_SELLER_SLA_MIN',
            'DEMO_AUTO_COMPLETE_MIN',
            'MOCK_REFUND_MODE',
        ):
            with self.subTest(env=name), self.assertRaisesMessage(
                ImproperlyConfigured, name
            ):
                validate_live_payment_mode(self._live(), environ={name: 'fail'})

        self.assertIsNone(validate_live_payment_mode(self._live(), environ={}))


class LiveModeRouteLockoutTests(TestCase):
    def setUp(self):
        self.admin = make_user('09220000001', roles=('admin',))

    def _snapshot(self):
        with connection.cursor() as cur:
            cur.execute('SELECT key, value FROM demo.setting ORDER BY key')
            demo_settings = cur.fetchall()
            cur.execute('SELECT count(*) FROM mock_gateway.mock_transaction')
            mock_transactions = cur.fetchone()[0]
            cur.execute('SELECT count(*) FROM demo.dev_inbox')
            inbox_rows = cur.fetchone()[0]
        return {
            'audit': AuditLog.objects.count(),
            'demo_settings': demo_settings,
            'mock_transactions': mock_transactions,
            'inbox_rows': inbox_rows,
        }

    def test_every_mock_dev_inbox_demo_controls_and_reset_route_is_404_in_live(self):
        with self.settings(PAYMENT_MODE='mock'):
            actions = {
                name: reverse(name)
                for name in (
                    'demo_set_scenario',
                    'demo_set_refund_mode',
                    'demo_set_timers',
                    'demo_run_jobs',
                    'demo_forged_callback',
                    'demo_reset',
                )
            }

        requests = [
            ('get', '/demo/controls/', {}),
            ('post', '/demo/controls/', {}),
            ('post', actions['demo_set_scenario'], {'scenario': 'S2'}),
            ('post', actions['demo_set_refund_mode'], {'mode': 'fail'}),
            ('post', actions['demo_set_timers'], {
                'reservation_ttl_min': '1',
                'seller_sla_min': '1',
                'auto_complete_min': '1',
            }),
            ('post', actions['demo_run_jobs'], {}),
            ('post', actions['demo_forged_callback'], {}),
            ('post', actions['demo_reset'], {
                'confirmation': 'RESET-DEMO',
                'reason': 'live mode must refuse the reset',
            }),
            ('get', '/dev/inbox/', {}),
            ('post', '/dev/inbox/', {'phone': '09000000000'}),
            ('get', '/mock-gateway/', {}),
            ('post', '/mock-gateway/request', {
                'amount': '100000',
                'callback_url': 'http://testserver/payment/callback/',
                'order_id': 'LIVE-SAFETY',
            }),
            ('get', '/mock-gateway/pay/LIVE-SAFETY', {}),
            ('post', '/mock-gateway/pay/LIVE-SAFETY', {'scenario': 'S1'}),
            ('post', '/mock-gateway/verify', {
                'authority': 'LIVE-SAFETY', 'amount': '100000',
            }),
            ('post', '/mock-gateway/inquire', {'authority': 'LIVE-SAFETY'}),
            ('post', '/mock-gateway/refund', {
                'ref_id': 'LIVE-SAFETY', 'amount': '100000', 'reason': 'live test',
            }),
        ]

        admin = Client()
        admin.force_login(self.admin)
        before = self._snapshot()
        with self.settings(PAYMENT_MODE='live'):
            for actor, client in (('admin', admin), ('anonymous', Client())):
                for method, path, data in requests:
                    url = path + ENABLING_QUERY
                    with self.subTest(actor=actor, method=method, path=path):
                        response = getattr(client, method)(
                            url, data, **ENABLING_HEADERS
                        )
                        self.assertEqual(response.status_code, 404)
        self.assertEqual(self._snapshot(), before)


class LiveModeNeverReadsDemoSettingsTests(TestCase):
    def test_live_mode_never_reads_demo_setting_rows_or_demo_env_overrides(self):
        sentinel = {
            'default_scenario': 'S3',
            'mock_refund_mode': 'fail',
            'override_reservation_ttl_min': '1',
            'override_seller_sla_min': '1',
            'override_auto_complete_min': '1',
        }
        with connection.cursor() as cur:
            for key, value in sentinel.items():
                cur.execute(
                    'INSERT INTO demo.setting (key, value, updated_at) '
                    'VALUES (%s, %s, now()) '
                    'ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value',
                    [key, value],
                )

        env = {
            'MOCK_REFUND_MODE': 'fail',
            'DEMO_RESERVATION_TTL_MIN': '1',
            'DEMO_SELLER_SLA_MIN': '1',
            'DEMO_AUTO_COMPLETE_MIN': '1',
        }
        with self.settings(PAYMENT_MODE='live'), patch.dict(os.environ, env), CaptureQueriesContext(connection) as queries:
            self.assertEqual(
                get_demo_setting('default_scenario', 'fallback'), 'fallback'
            )
            self.assertIsNone(
                get_demo_timer_override('reservation_ttl_min')
            )
            self.assertEqual(get_system_setting('reservation_ttl_min'), 15)
            self.assertEqual(get_system_setting('seller_sla_hours'), 12)
            self.assertEqual(get_system_setting('auto_complete_hours'), 48)
            self.assertEqual(get_system_setting('min_payout_amount'), 500000)
            self.assertEqual(get_default_scenario(), 'S1')
            self.assertEqual(get_mock_refund_mode(), 'success')
            state = controls_state()
            self.assertEqual(state['default_scenario'], 'S1')
            self.assertEqual(state['refund_mode'], 'success')
            self.assertEqual(state['timers'], {
                'reservation_ttl_min': '3',
                'seller_sla_min': '5',
                'auto_complete_min': '5',
            })

        executed = '\n'.join(query['sql'] for query in queries.captured_queries)
        self.assertNotIn('demo.setting', executed.lower())

    def test_live_pages_never_query_demo_setting_rows(self):
        admin = make_user('09220000002', roles=('admin',))
        buyer = make_user('09220000003', roles=('buyer',))
        with self.settings(PAYMENT_MODE='live'), CaptureQueriesContext(connection) as queries:
            admin_client = Client()
            admin_client.force_login(admin)
            for path in ('/', '/manage/payouts/', '/manage/orders/'):
                response = admin_client.get(path)
                self.assertIn(response.status_code, (200, 302))
            buyer_client = Client()
            buyer_client.force_login(buyer)
            for path in ('/', '/cart/', '/orders/'):
                response = buyer_client.get(path)
                self.assertIn(response.status_code, (200, 302))
        executed = '\n'.join(query['sql'] for query in queries.captured_queries).lower()
        self.assertNotIn('demo.setting', executed)
