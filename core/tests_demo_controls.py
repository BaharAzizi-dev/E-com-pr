"""Phase 9 step 5: Demo Controls (F-17, PRD 12.3/12.5, AC-12, T-36/T-37).

Every change test drives the real HTTP page and asserts the persisted setting,
its effect through the real service/adapter, and the Audit Log old/new values.
"""
import os
import re
from datetime import timedelta
from unittest import mock

from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog
from orders.services import _auto_complete_deadline, _seller_sla_deadline
from orders.tests import make_user
from payments import mock_service
from refunds.tests_flow import RefundFlowTestBase


class DemoControlsBase(TestCase):
    def setUp(self):
        self.admin = make_user('09210000001', roles=('admin',))
        self.buyer = make_user('09210000002', roles=('buyer',))
        self.seller = make_user('09210000003', roles=('buyer', 'seller'))

    def admin_client(self, csrf=False):
        client = Client(enforce_csrf_checks=csrf)
        client.force_login(self.admin)
        return client

    def make_tx(self, amount=100_000):
        authority, _pay_url = mock_service.create_transaction(
            amount=amount,
            callback_url='http://testserver/payment/callback/',
            order_ref='demo-ref',
        )
        return authority


class AccessControlTests(DemoControlsBase):
    def test_mock_controls_page_is_admin_only_and_404_for_every_non_admin(self):
        url = '/demo/controls/'
        self.assertEqual(Client().get(url).status_code, 404)
        self.assertEqual(Client().post(url, {}).status_code, 404)
        for user in (self.buyer, self.seller):
            client = Client()
            client.force_login(user)
            self.assertEqual(client.get(url).status_code, 404)
            self.assertEqual(client.post(url, {}).status_code, 404)
            for action in (
                'demo_set_scenario', 'demo_set_refund_mode', 'demo_set_timers',
                'demo_run_jobs', 'demo_forged_callback', 'demo_reset',
            ):
                self.assertEqual(
                    client.post(reverse(action), {}).status_code, 404,
                    msg=f'{user.phone} {action}',
                )
        # enabling-looking request parameters/cookies/headers change nothing
        for user in (self.buyer, self.seller):
            client = Client()
            client.force_login(user)
            response = client.get(
                url + '?demo=1&PAYMENT_MODE=mock&admin=1',
                HTTP_X_PAYMENT_MODE='mock',
                HTTP_X_DEMO='1',
            )
            self.assertEqual(response.status_code, 404)
            client.cookies['demo'] = '1'
            self.assertEqual(client.get(url).status_code, 404)

    def test_admin_can_open_controls_and_wrong_methods_are_405(self):
        client = self.admin_client()
        response = client.get('/demo/controls/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'کنترل‌های نمایش')
        self.assertContains(response, '/dev/inbox/')
        self.assertContains(response, '/mock-gateway/')
        self.assertContains(response, 'Run jobs now')
        self.assertContains(response, 'کالبک جعلی')
        self.assertContains(response, 'RESET-DEMO')
        self.assertContains(response, reverse('demo_reset'))
        self.assertEqual(client.post('/demo/controls/', {}).status_code, 405)
        for action in (
            'demo_set_scenario', 'demo_set_refund_mode', 'demo_set_timers',
            'demo_run_jobs', 'demo_forged_callback', 'demo_reset',
        ):
            self.assertEqual(client.get(reverse(action)).status_code, 405)

    def test_live_mode_is_404_for_admin_and_every_action_with_no_side_effects(self):
        # Resolve the URLconf under the usual mock settings first: a standalone
        # run must not import config/urls.py with PAYMENT_MODE=live (the views
        # and config/urls.py both enforce live mode, but reverse() needs the
        # routes registered to exercise the 404).
        actions = (
            reverse('demo_set_scenario'), reverse('demo_set_refund_mode'),
            reverse('demo_set_timers'), reverse('demo_run_jobs'),
            reverse('demo_forged_callback'), reverse('demo_reset'),
        )
        with self.settings(PAYMENT_MODE='live'):
            client = self.admin_client()
            before = AuditLog.objects.count()
            self.assertEqual(client.get('/demo/controls/').status_code, 404)
            self.assertEqual(
                client.get('/demo/controls/?PAYMENT_MODE=mock&demo=1').status_code, 404
            )
            for action_url in actions:
                self.assertEqual(
                    client.post(action_url, {'scenario': 'S1'}).status_code, 404
                )
            self.assertEqual(AuditLog.objects.count(), before)
            # The mock gateway landing page is live-mode 404 too.
            self.assertEqual(Client().get('/mock-gateway/').status_code, 404)
            self.assertEqual(Client().get('/dev/inbox/').status_code, 404)

    def _demo_settings(self):
        with connection.cursor() as cur:
            cur.execute('SELECT key, value FROM demo.setting ORDER BY key')
            return cur.fetchall()

    def _demo_state(self):
        with connection.cursor() as cur:
            cur.execute('SELECT count(*) FROM mock_gateway.mock_transaction')
            mock_tx = cur.fetchone()[0]
            cur.execute('SELECT count(*) FROM demo.dev_inbox')
            inbox = cur.fetchone()[0]
        return {
            'audit': AuditLog.objects.count(),
            'demo': self._demo_settings(),
            'mock_tx': mock_tx,
            'inbox': inbox,
        }

    def test_t36_live_mode_all_mock_and_demo_routes_404_even_with_enabling_inputs(self):
        """T-36 / AC-12 live line: every mock/demo URL is 404 and inert in live.

        Covers the mock gateway endpoints and landing page, Dev Inbox, Demo
        Controls, every Demo Controls POST action (including reset with the
        valid typed token) and enabling-looking query/header/cookie inputs.
        """
        # Resolve the mock routes while still in mock mode so this test also
        # passes when run alone (the URLconf is imported on first reverse()).
        action_urls = {
            name: reverse(name)
            for name in (
                'demo_set_scenario', 'demo_set_refund_mode', 'demo_set_timers',
                'demo_run_jobs', 'demo_forged_callback', 'demo_reset',
            )
        }
        with self.settings(PAYMENT_MODE='live'):
            self._assert_t36_live_404(all_action_urls=action_urls)

    def _assert_t36_live_404(self, *, all_action_urls):
        client = self.admin_client()
        anonymous = Client()
        before = self._demo_state()
        enabling_query = '?PAYMENT_MODE=mock&demo=1&admin=1&mock=1'
        enabling_headers = {
            'HTTP_X_PAYMENT_MODE': 'mock',
            'HTTP_X_DEMO': '1',
            'HTTP_X_ADMIN': '1',
            'HTTP_COOKIE': 'PAYMENT_MODE=mock; demo=1; admin=1',
        }
        requests = [
            ('get', '/demo/controls/' + enabling_query, {}),
            ('post', '/demo/controls/' + enabling_query, {'demo': '1'}),
            ('post', all_action_urls['demo_set_scenario'] + enabling_query,
             {'scenario': 'S1'}),
            ('post', all_action_urls['demo_set_refund_mode'] + enabling_query,
             {'mode': 'fail'}),
            ('post', all_action_urls['demo_set_timers'] + enabling_query,
             {'reservation_ttl_min': '1', 'seller_sla_min': '1',
              'auto_complete_min': '1'}),
            ('post', all_action_urls['demo_run_jobs'] + enabling_query, {}),
            ('post', all_action_urls['demo_forged_callback'] + enabling_query, {}),
            ('post', all_action_urls['demo_reset'] + enabling_query,
             {'confirmation': 'RESET-DEMO', 'reason': 'live must refuse'}),
            ('get', '/dev/inbox/' + enabling_query, {}),
            ('post', '/dev/inbox/' + enabling_query, {'phone': '09000000000'}),
            ('get', '/mock-gateway/' + enabling_query, {}),
            ('post', '/mock-gateway/request', {
                'amount': '100000', 'callback_url': 'http://testserver/cb',
                'order_id': '1', 'scenario': 'S1',
            }),
            ('get', '/mock-gateway/pay/LIVE-T36' + enabling_query, {}),
            ('post', '/mock-gateway/pay/LIVE-T36' + enabling_query,
             {'scenario': 'S1'}),
            ('post', '/mock-gateway/verify', {
                'authority': 'LIVE-T36', 'amount': '100000',
            }),
            ('post', '/mock-gateway/inquire', {'authority': 'LIVE-T36'}),
            ('post', '/mock-gateway/refund', {
                'ref_id': 'LIVE-T36', 'amount': '100000', 'reason': 'x',
            }),
        ]
        for actor, c in (('admin', client), ('anonymous', anonymous)):
            for method, path, data in requests:
                with self.subTest(actor=actor, method=method, path=path):
                    response = getattr(c, method)(
                        path, data, **enabling_headers
                    )
                    self.assertEqual(response.status_code, 404)
                    self.assertNotContains(
                        response, 'کنترل‌های نمایش', status_code=404
                    )
        self.assertEqual(self._demo_state(), before)

    def test_t23_demo_tools_404_for_non_admins_and_enabling_inputs_change_nothing(self):
        """T-23: no buyer/seller/anonymous read/write on any Demo Controls route."""
        before_settings = self._demo_settings()
        before_audit = AuditLog.objects.count()
        requests = [
            ('get', '/demo/controls/'),
            ('post', '/demo/controls/'),
            ('post', reverse('demo_set_scenario')),
            ('post', reverse('demo_set_refund_mode')),
            ('post', reverse('demo_set_timers')),
            ('post', reverse('demo_run_jobs')),
            ('post', reverse('demo_forged_callback')),
            ('post', reverse('demo_reset')),
        ]
        for user in (None, self.buyer, self.seller):
            client = Client()
            if user is not None:
                client.force_login(user)
            for method, path in requests:
                with self.subTest(user=user, method=method, path=path):
                    data = {
                        'scenario': 'S10', 'mode': 'fail',
                        'reservation_ttl_min': '1', 'seller_sla_min': '1',
                        'auto_complete_min': '1',
                        'confirmation': 'RESET-DEMO', 'reason': 'non admin',
                    }
                    response = getattr(client, method)(
                        path + '?PAYMENT_MODE=mock&demo=1&admin=1',
                        data,
                        HTTP_X_PAYMENT_MODE='mock',
                        HTTP_X_DEMO='1',
                        HTTP_X_ADMIN='1',
                        HTTP_COOKIE='PAYMENT_MODE=mock; demo=1; admin=1',
                    )
                    self.assertEqual(response.status_code, 404)
        self.assertEqual(self._demo_settings(), before_settings)
        new_rows = list(AuditLog.objects.order_by('id')[before_audit:])
        # Authenticated wrong-role requests may write only the plain
        # security.role_mismatch row; no demo action is recorded and nothing
        # financial or settings-related changed.
        actions = {row.action for row in new_rows}
        self.assertTrue(actions <= {'security.role_mismatch'}, actions)
        self.assertFalse(AuditLog.objects.filter(action__startswith='demo.').exists())
        self.assertFalse(AuditLog.objects.filter(action='security.forged_callback').exists())


class ScenarioAndRefundModeTests(DemoControlsBase):
    def test_admin_changes_default_scenario_and_mock_pay_page_uses_it(self):
        client = self.admin_client()
        response = client.post(reverse('demo_set_scenario'), {'scenario': 'S2'}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'S2')
        audit = AuditLog.objects.get(action='demo.default_scenario.changed')
        self.assertEqual(audit.actor_user_id, self.admin.id)
        self.assertEqual(audit.before_state['value'], 'S1')
        self.assertEqual(audit.after_state['value'], 'S2')

        authority = self.make_tx()
        pay_page = Client().get(f'/mock-gateway/pay/{authority}')
        self.assertEqual(pay_page.status_code, 200)
        self.assertContains(pay_page, 'اجرای سناریوی پیش‌فرض (S2)')
        self.assertContains(pay_page, 'value="S2"')
        pay_html = re.sub(
            r'<input[^>]*name="csrfmiddlewaretoken"[^>]*>', '',
            pay_page.content.decode(),
        )
        self.assertNotIn('type="password"', pay_html)
        self.assertNotIn('cvv', pay_html.lower())

        # The default button really applies S2 through the gateway.
        failed = Client().post(
            f'/mock-gateway/pay/{authority}', {'scenario': 'S2'}
        )
        self.assertEqual(failed.status_code, 302)
        self.assertEqual(mock_service.get_transaction(authority)['status'], 'failed')

        # invalid value changes nothing and writes no audit row
        before = AuditLog.objects.count()
        bad = client.post(reverse('demo_set_scenario'), {'scenario': 'S99'}, follow=True)
        self.assertEqual(bad.status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before)
        self.assertEqual(
            client.get('/demo/controls/').context['state']['default_scenario'], 'S2'
        )

    def test_refund_mode_switch_changes_real_mock_refund_outcome(self):
        client = self.admin_client()

        def paid_ref():
            authority = self.make_tx()
            mock_service.pay(authority, 'S1')
            status, ref_id, _fee = mock_service.verify(authority, 100_000)
            self.assertEqual(status, 'paid')
            return ref_id

        response = client.post(reverse('demo_set_refund_mode'), {'mode': 'fail'}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'fail')
        audit = AuditLog.objects.get(action='demo.mock_refund_mode.changed')
        self.assertEqual(audit.actor_user_id, self.admin.id)
        self.assertEqual(audit.before_state['value'], 'success')
        self.assertEqual(audit.after_state['value'], 'fail')
        self.assertEqual(
            mock_service.refund(ref_id=paid_ref(), amount=100_000, reason='r')[0],
            'failed',
        )

        client.post(reverse('demo_set_refund_mode'), {'mode': 'delayed'})
        status, ref = mock_service.refund(
            ref_id=paid_ref(), amount=100_000, reason='r'
        )
        self.assertEqual((status, ref), ('pending', None))

        client.post(reverse('demo_set_refund_mode'), {'mode': 'success'})
        status, ref = mock_service.refund(
            ref_id=paid_ref(), amount=100_000, reason='r'
        )
        self.assertEqual(status, 'success')
        self.assertTrue(ref)

        # invalid mode refused without changing stored mode
        before = AuditLog.objects.count()
        client.post(reverse('demo_set_refund_mode'), {'mode': 'bogus'})
        self.assertEqual(
            client.get('/demo/controls/').context['state']['refund_mode'], 'success'
        )
        self.assertEqual(AuditLog.objects.count(), before)

        # env var remains deployment-level precedence, as documented
        with mock.patch.dict(os.environ, {'MOCK_REFUND_MODE': 'fail'}):
            self.assertEqual(mock_service.refund(
                ref_id=paid_ref(), amount=100_000, reason='r'
            )[0], 'failed')

    def test_csrf_required_for_setting_posts(self):
        client = self.admin_client(csrf=True)
        for action, data in (
            ('demo_set_scenario', {'scenario': 'S2'}),
            ('demo_set_refund_mode', {'mode': 'fail'}),
            ('demo_set_timers', {
                'reservation_ttl_min': '2',
                'seller_sla_min': '4',
                'auto_complete_min': '6',
            }),
            ('demo_run_jobs', {}),
            ('demo_forged_callback', {}),
            ('demo_reset', {'confirmation': 'RESET-DEMO', 'reason': 'csrf test'}),
        ):
            with self.subTest(action=action):
                response = client.post(reverse(action), data)
                self.assertEqual(response.status_code, 403)
        self.assertEqual(
            AuditLog.objects.filter(action__startswith='demo.').count(), 0
        )
        self.assertFalse(AuditLog.objects.filter(action='security.forged_callback').exists())


class TimerOverrideTests(DemoControlsBase):
    def test_demo_timers_saved_from_ui_override_real_deadlines_and_are_audited(self):
        client = self.admin_client()
        response = client.post(reverse('demo_set_timers'), {
            'reservation_ttl_min': '2',
            'seller_sla_min': '4',
            'auto_complete_min': '6',
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'تایمرهای نمایش ذخیره شدند')
        audit = AuditLog.objects.get(action='demo.timers.changed')
        self.assertEqual(audit.actor_user_id, self.admin.id)
        self.assertEqual(audit.before_state, {
            'reservation_ttl_min': '3',
            'seller_sla_min': '5',
            'auto_complete_min': '5',
        })
        self.assertEqual(audit.after_state, {
            'reservation_ttl_min': '2',
            'seller_sla_min': '4',
            'auto_complete_min': '6',
        })

        from core.settings_reader import get_system_setting
        now = timezone.now()
        self.assertEqual(get_system_setting('reservation_ttl_min'), 2)
        self.assertEqual(_seller_sla_deadline(now), now + timedelta(minutes=4))
        self.assertEqual(_auto_complete_deadline(now), now + timedelta(minutes=6))

    def test_invalid_timer_values_rejected_and_env_or_live_cannot_be_bypassed(self):
        client = self.admin_client()
        before = AuditLog.objects.count()
        for bad in (
            {'reservation_ttl_min': '0', 'seller_sla_min': '4', 'auto_complete_min': '6'},
            {'reservation_ttl_min': 'abc', 'seller_sla_min': '4', 'auto_complete_min': '6'},
            {'reservation_ttl_min': '2', 'seller_sla_min': '', 'auto_complete_min': '6'},
            {'reservation_ttl_min': '99999', 'seller_sla_min': '4', 'auto_complete_min': '6'},
        ):
            response = client.post(reverse('demo_set_timers'), bad, follow=True)
            self.assertEqual(response.status_code, 200)
        self.assertEqual(AuditLog.objects.count(), before)

        client.post(reverse('demo_set_timers'), {
            'reservation_ttl_min': '2',
            'seller_sla_min': '4',
            'auto_complete_min': '6',
        })
        from core.settings_reader import get_demo_timer_override, get_system_setting
        with mock.patch.dict(os.environ, {'DEMO_RESERVATION_TTL_MIN': '9'}):
            self.assertEqual(get_system_setting('reservation_ttl_min'), 9)
        with override_settings(PAYMENT_MODE='live'):
            self.assertIsNone(get_demo_timer_override('reservation_ttl_min'))
            self.assertEqual(get_system_setting('reservation_ttl_min'), 15)
        # The live-mode refusal also holds for enabling-looking query params.
        with override_settings(PAYMENT_MODE='live'):
            response = client.post(
                reverse('demo_set_timers') + '?PAYMENT_MODE=mock',
                {'reservation_ttl_min': '1', 'seller_sla_min': '1', 'auto_complete_min': '1'},
            )
            self.assertEqual(response.status_code, 404)
            self.assertEqual(get_system_setting('reservation_ttl_min'), 15)


class ForgedCallbackAndJobsTests(DemoControlsBase):
    def test_forged_callback_button_hits_real_endpoint_and_records_security_event(self):
        client = self.admin_client()
        before_security = AuditLog.objects.filter(action='security.forged_callback').count()
        response = client.post(reverse('demo_forged_callback'), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'security.forged_callback')
        self.assertEqual(
            AuditLog.objects.filter(action='security.forged_callback').count(),
            before_security + 1,
        )
        demo_audit = AuditLog.objects.get(action='demo.forged_callback')
        self.assertEqual(demo_audit.actor_user_id, self.admin.id)
        self.assertTrue(demo_audit.after_state['rejected'])
        self.assertEqual(demo_audit.after_state['status_code'], 404)
        self.assertTrue(demo_audit.after_state['security_event_written'])
        self.assertTrue(demo_audit.after_state['authority'].startswith('FORGED-DEMO-'))


class RunJobsNowTests(RefundFlowTestBase):
    def test_run_jobs_now_calls_all_five_real_jobs_and_completes_a_due_order(self):
        now = timezone.now()
        due = self.make_order(
            status='ready_for_handover',
            auto_complete_at=now - timedelta(seconds=1),
        )
        client = self.login(self.admin)
        response = client.post('/demo/controls/run-jobs/', follow=True)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        for job_id in (
            'expire_reservations', 'reconcile_payments', 'enforce_seller_sla',
            'auto_complete_orders', 'poll_refunds',
        ):
            self.assertIn(job_id, body)
        due.refresh_from_db()
        self.assertEqual(due.order_status, 'completed')
        audit = AuditLog.objects.filter(action='demo.jobs_run').latest('id')
        self.assertEqual(audit.actor_user_id, self.admin.id)
        results = {row['id']: row for row in audit.after_state['results']}
        self.assertEqual(set(results), {
            'expire_reservations', 'reconcile_payments', 'enforce_seller_sla',
            'auto_complete_orders', 'poll_refunds',
        })
        self.assertTrue(all(row['ok'] for row in results.values()))
        self.assertIn(due.id, results['auto_complete_orders']['result'])
