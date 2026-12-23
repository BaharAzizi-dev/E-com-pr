"""Mock gateway tests (PRD 12.1-12.3, F-09 step 4, scenarios S1-S6/S10/S12)."""
import json
import os
import re
from unittest.mock import patch

from django.db import connection
from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.urls import include, path

from payments import mock_service
from payments.gateway import GatewayError, get_gateway
from payments.mock_gateway import MockGateway

# The app's real callback endpoint arrives in step 6; these tests point the
# mock's callback_url at a stub that records every delivery instead. The
# test URLconf is a superset of the real one so the outer requests still
# resolve while ROOT_URLCONF points here.

HITS = []


def stub_callback(request, order_id):
    HITS.append((order_id, request.GET.get('Authority'), request.GET.get('Status')))
    return HttpResponse('stub-ok')


urlpatterns = [
    path('cb/<int:order_id>', stub_callback, name='stub_callback'),
    path('', include('config.urls')),
]


def table_row(authority):
    with connection.cursor() as cur:
        cur.execute(
            'SELECT status, ref_id, fee, verify_count, refund_status '
            'FROM mock_gateway.mock_transaction WHERE authority = %s',
            [authority],
        )
        return cur.fetchone()


class MockStoreTests(TestCase):
    """The gateway's own table, fee formula and rules (PRD 12.3)."""

    def setUp(self):
        HITS.clear()
        self.gateway = get_gateway()
        self.assertIsInstance(self.gateway, MockGateway)
        self.result = self.gateway.create_payment(
            amount=1_200_000,
            callback_url='http://testserver/cb/7',
            order_id=7,
            description='order 7',
        )
        self.authority = self.result.authority

    def test_mock_table_exists_from_the_real_migration(self):
        # schema.sql always declared it; Phase 4 step 4 made a migration that
        # actually creates it (previously no migration did).
        with connection.cursor() as cur:
            cur.execute('SELECT count(*) FROM mock_gateway.mock_transaction')
            count = cur.fetchone()[0]
        self.assertIsInstance(count, int)
        self.assertEqual(table_row(self.authority)[0], 'created')

    def test_create_payment_returns_unique_authority_and_pay_url(self):
        other = self.gateway.create_payment(
            amount=100_000, callback_url='http://testserver/cb/8', order_id=8,
            description='',
        )
        self.assertNotEqual(self.authority, other.authority)
        self.assertEqual(self.result.pay_url, f'/mock-gateway/pay/{self.authority}')
        self.assertEqual(other.pay_url, f'/mock-gateway/pay/{other.authority}')
        # No card data anywhere in what the app is given to store (BR-23).
        handed_over = f'{self.result.authority} {self.result.pay_url}'.lower()
        self.assertNotIn('card', handed_over)
        self.assertNotIn('cvv', handed_over)

    def test_mock_fee_is_min_round_one_percent_capped_at_60000(self):
        self.assertEqual(mock_service.mock_fee(1_050), 11)          # 10.5 -> 11 half up
        self.assertEqual(mock_service.mock_fee(1_200_000), 12_000)
        self.assertEqual(mock_service.mock_fee(1_212_000), 12_120)  # PRD 3.2 example
        self.assertEqual(mock_service.mock_fee(10_000_000), 60_000)  # cap
        self.assertEqual(mock_service.mock_fee(5_900_000), 59_000)  # under the cap

    def test_verify_before_payment_is_not_paid(self):
        result = self.gateway.verify(authority=self.authority, expected_amount=1_200_000)
        self.assertEqual(result.status, 'not_paid')
        self.assertIsNone(result.ref_id)

    def test_verify_after_payment_then_already_verified(self):
        mock_service.pay(self.authority, 'S1')
        first = self.gateway.verify(authority=self.authority, expected_amount=1_200_000)
        self.assertEqual(first.status, 'paid')
        self.assertTrue(first.ref_id)
        self.assertEqual(first.fee, 12_000)

        second = self.gateway.verify(authority=self.authority, expected_amount=1_200_000)
        self.assertEqual(second.status, 'already_verified')
        self.assertEqual(second.ref_id, first.ref_id)
        self.assertEqual(second.fee, first.fee)
        self.assertEqual(table_row(self.authority)[3], 2)  # verify_count

    def test_verify_with_a_wrong_amount_never_returns_paid(self):
        mock_service.pay(self.authority, 'S1')
        result = self.gateway.verify(authority=self.authority, expected_amount=999)
        self.assertEqual(result.status, 'error')
        self.assertIsNone(result.ref_id)

    def test_verify_of_an_unknown_authority_is_error(self):
        result = self.gateway.verify(authority='nope', expected_amount=1)
        self.assertEqual(result.status, 'error')

    def test_an_authority_can_be_paid_only_once(self):
        mock_service.pay(self.authority, 'S1')
        with self.assertRaises(GatewayError):
            mock_service.pay(self.authority, 'S1')
        with self.assertRaises(GatewayError):
            mock_service.pay(self.authority, 'S2')
        self.assertEqual(table_row(self.authority)[0], 'paid')

    def test_unknown_scenario_is_refused_without_touching_the_row(self):
        with self.assertRaises(GatewayError):
            mock_service.pay(self.authority, 'S99')
        self.assertEqual(table_row(self.authority)[0], 'created')

    def test_inquire_maps_every_status(self):
        cases = [
            ('created', 'pending'),
            ('S1', 'paid'),
            ('S2', 'failed'),
            ('S3', 'failed'),
            ('S4', 'abandoned'),
        ]
        for scenario, expected in cases:
            with self.subTest(scenario=scenario):
                authority = mock_service.create_transaction(
                    amount=100_000, callback_url='http://testserver/cb/9', order_ref=9,
                )[0]
                if scenario != 'created':
                    mock_service.pay(authority, scenario)
                status, _ref_id, _fee = mock_service.inquire(authority)
                self.assertEqual(status, expected)

    def test_inquire_of_unknown_authority_raises(self):
        with self.assertRaises(GatewayError):
            mock_service.inquire('nope')

    def test_refund_success_is_idempotent(self):
        mock_service.pay(self.authority, 'S1')
        ref_id = self.gateway.verify(
            authority=self.authority, expected_amount=1_200_000
        ).ref_id
        first = self.gateway.refund(ref_id=ref_id, amount=1_200_000, reason='buyer cancel')
        self.assertEqual(first.status, 'success')
        self.assertTrue(first.refund_ref)
        again = self.gateway.refund(ref_id=ref_id, amount=1_200_000, reason='buyer cancel')
        self.assertEqual(again.status, 'success')
        self.assertEqual(again.refund_ref, first.refund_ref)  # one refund_ref

    def test_refund_delayed_stays_pending(self):
        mock_service.pay(self.authority, 'S1')
        ref_id = self.gateway.verify(
            authority=self.authority, expected_amount=1_200_000
        ).ref_id
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'delayed'}):
            result = self.gateway.refund(ref_id=ref_id, amount=1_200_000, reason='r')
        self.assertEqual(result.status, 'pending')
        self.assertIsNone(result.refund_ref)
        self.assertEqual(table_row(self.authority)[4], 'pending')

    def test_refund_fail_marks_failed(self):
        mock_service.pay(self.authority, 'S1')
        ref_id = self.gateway.verify(
            authority=self.authority, expected_amount=1_200_000
        ).ref_id
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'fail'}):
            result = self.gateway.refund(ref_id=ref_id, amount=1_200_000, reason='r')
        self.assertEqual(result.status, 'failed')
        self.assertEqual(table_row(self.authority)[4], 'failed')

    def test_refund_of_unknown_ref_or_wrong_amount_fails(self):
        self.assertEqual(
            self.gateway.refund(ref_id='ghost', amount=1, reason='r').status, 'failed'
        )
        mock_service.pay(self.authority, 'S1')
        ref_id = self.gateway.verify(
            authority=self.authority, expected_amount=1_200_000
        ).ref_id
        self.assertEqual(
            self.gateway.refund(ref_id=ref_id, amount=5, reason='r').status, 'failed'
        )

    def test_refund_guard_rejects_a_non_paid_transaction(self):
        # Defensive guard: a ref_id whose transaction is not paid must never
        # refund. Inserted directly because only paid rows get a ref_id in
        # normal flow.
        with connection.cursor() as cur:
            cur.execute(
                'INSERT INTO mock_gateway.mock_transaction '
                '(authority, order_ref, amount, callback_url, status, ref_id) '
                "VALUES ('guard-auth', '7', 1000, 'http://testserver/cb/7', "
                "'created', 'guard-ref')"
            )
        self.assertEqual(
            self.gateway.refund(ref_id='guard-ref', amount=1000, reason='r').status,
            'failed',
        )

    def test_unknown_refund_mode_is_refused_not_success(self):
        mock_service.pay(self.authority, 'S1')
        ref_id = self.gateway.verify(
            authority=self.authority, expected_amount=1_200_000
        ).ref_id
        with (
            patch.dict(os.environ, {'MOCK_REFUND_MODE': 'bogus'}),
            self.assertRaises(GatewayError),
        ):
            self.gateway.refund(ref_id=ref_id, amount=1_200_000, reason='r')


@override_settings(ROOT_URLCONF='payments.tests_mock_gateway')
class MockEndpointTests(TestCase):
    """The five mock endpoints, the pay page and the browser-return flow."""

    def setUp(self):
        HITS.clear()
        self.result = get_gateway().create_payment(
            amount=1_200_000,
            callback_url='http://testserver/cb/7',
            order_id=7,
            description='',
        )
        self.authority = self.result.authority
        self.pay_url = f'/mock-gateway/pay/{self.authority}'

    def _post_json(self, path, payload):
        return self.client.post(
            path, data=json.dumps(payload), content_type='application/json'
        )

    def test_request_endpoint_returns_authority_and_pay_url(self):
        response = self._post_json(
            '/mock-gateway/request',
            {'amount': 150_000, 'callback_url': 'http://testserver/cb/9',
             'order_id': 9, 'description': 'x'},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body['authority'])
        self.assertEqual(body['pay_url'], f"/mock-gateway/pay/{body['authority']}")

    def test_request_endpoint_rejects_missing_fields_and_bad_json(self):
        response = self._post_json('/mock-gateway/request', {'amount': 1})
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            '/mock-gateway/request', data='{not json', content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)

    def test_pay_page_shows_scenario_buttons_and_no_card_fields(self):
        response = self.client.get(self.pay_url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for code in ('S1', 'S2', 'S3', 'S4', 'S5', 'S6', 'S10'):
            with self.subTest(scenario=code):
                self.assertIn(f'value="{code}"', html)
        # PRD 12.1: buttons and a scenario selector, no card fields.
        # The redesigned site header carries the visible site-wide search box;
        # all other inputs on the mock gateway page are hidden (CSRF tokens).
        inputs = [
            tag for tag in re.findall(r'<input\b[^>]*>', html)
            if 'id="home-search"' not in tag
        ]
        self.assertTrue(inputs)
        for tag in inputs:
            with self.subTest(input=tag):
                self.assertIn('type="hidden"', tag)
        lowered = re.sub(
            r'<input[^>]*name="csrfmiddlewaretoken"[^>]*>', '', html
        ).lower()
        for marker in ('cvv', 'card_number', 'type="password"', 'type="tel"'):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, lowered)
        self.assertNotIn('شماره کارت', html)

    def test_pay_page_of_unknown_authority_is_404(self):
        self.assertEqual(self.client.get('/mock-gateway/pay/ghost').status_code, 404)

    def test_s1_success_redirects_to_callback_with_authority(self):
        response = self.client.post(self.pay_url, {'scenario': 'S1'}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(table_row(self.authority)[0], 'paid')
        # Browser return delivered exactly one callback to the app.
        self.assertEqual(len(HITS), 1)
        self.assertEqual(HITS[0], (7, self.authority, 'OK'))

    def test_s2_decline_returns_failed_status_and_redirects(self):
        response = self.client.post(self.pay_url, {'scenario': 'S2'}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(table_row(self.authority)[0], 'failed')
        self.assertEqual(len(HITS), 1)
        self.assertEqual(HITS[0], (7, self.authority, 'Failed'))

    def test_s3_user_cancel_is_cancelled_and_returns_to_callback(self):
        response = self.client.post(self.pay_url, {'scenario': 'S3'}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(table_row(self.authority)[0], 'cancelled')
        self.assertEqual(len(HITS), 1)

    def test_s4_closed_window_changes_nothing_and_sends_no_callback(self):
        response = self.client.post(self.pay_url, {'scenario': 'S4'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(table_row(self.authority)[0], 'abandoned')
        self.assertEqual(HITS, [])
        self.assertIn('بسته شد', response.content.decode())

    def test_s5_lost_callback_pays_but_never_notifies_the_app(self):
        response = self.client.post(self.pay_url, {'scenario': 'S5'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(table_row(self.authority)[0], 'paid')
        self.assertEqual(HITS, [])  # the app stays initiated until reconciliation
        self.assertIn('ارسال نشد', response.content.decode())

    def test_s6_duplicate_callback_delivers_twice_and_pays_once(self):
        response = self.client.post(self.pay_url, {'scenario': 'S6'}, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(table_row(self.authority)[0], 'paid')
        # One simulated gateway POST plus the browser return: two deliveries.
        self.assertEqual(len(HITS), 2)
        self.assertEqual([h[1] for h in HITS], [self.authority, self.authority])

    def test_s10_forged_callback_is_delivered_but_changes_nothing(self):
        response = self.client.post(self.pay_url, {'scenario': 'S10'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(HITS, [(7, f'FORGED-{self.authority[:16]}', 'OK')])
        # The transaction was never paid and the real verify still says so.
        self.assertEqual(table_row(self.authority)[0], 'created')
        verify = get_gateway().verify(authority=self.authority, expected_amount=1_200_000)
        self.assertEqual(verify.status, 'not_paid')

    def test_paying_twice_is_refused_with_a_clear_message(self):
        self.client.post(self.pay_url, {'scenario': 'S1'})
        response = self.client.post(self.pay_url, {'scenario': 'S1'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('یک بار', response.content.decode())
        self.assertEqual(table_row(self.authority)[0], 'paid')

    def test_unknown_scenario_is_400(self):
        response = self.client.post(self.pay_url, {'scenario': 'S99'})
        self.assertEqual(response.status_code, 400)

    def test_verify_endpoint_reports_the_gateway_truth(self):
        payload = {'authority': self.authority, 'amount': 1_200_000}
        response = self._post_json('/mock-gateway/verify', payload)
        self.assertEqual(response.json()['status'], 'not_paid')
        self.client.post(self.pay_url, {'scenario': 'S1'})
        response = self._post_json('/mock-gateway/verify', payload)
        body = response.json()
        self.assertEqual(body['status'], 'paid')
        self.assertEqual(body['fee'], 12_000)
        response = self._post_json('/mock-gateway/verify', payload)
        self.assertEqual(response.json()['status'], 'already_verified')

    def test_inquire_endpoint_and_unknown_authority(self):
        response = self._post_json('/mock-gateway/inquire', {'authority': self.authority})
        self.assertEqual(response.json()['status'], 'pending')
        response = self._post_json('/mock-gateway/inquire', {'authority': 'ghost'})
        self.assertEqual(response.status_code, 404)

    def test_refund_endpoint_honours_mock_refund_mode(self):
        self.client.post(self.pay_url, {'scenario': 'S1'})
        ref_id = get_gateway().verify(
            authority=self.authority, expected_amount=1_200_000
        ).ref_id
        with patch.dict(os.environ, {'MOCK_REFUND_MODE': 'success'}):
            response = self._post_json(
                '/mock-gateway/refund',
                {'ref_id': ref_id, 'amount': 1_200_000, 'reason': 'demo'},
            )
        body = response.json()
        self.assertEqual(body['status'], 'success')
        self.assertTrue(body['refund_ref'])

    @override_settings(PAYMENT_MODE='live')
    def test_every_mock_endpoint_is_404_in_live_mode(self):
        # T-36 / AC-12: demo-only features do not exist outside mock mode.
        paths = [
            ('/mock-gateway/request', 'post'),
            (f'/mock-gateway/pay/{self.authority}', 'get'),
            (f'/mock-gateway/pay/{self.authority}', 'post'),
            ('/mock-gateway/verify', 'post'),
            ('/mock-gateway/inquire', 'post'),
            ('/mock-gateway/refund', 'post'),
        ]
        for url_path, method in paths:
            with self.subTest(path=url_path, method=method):
                response = getattr(self.client, method)(url_path, {'scenario': 'S1'})
                self.assertEqual(response.status_code, 404)
        # Nothing changed while in live mode.
        self.assertEqual(table_row(self.authority)[0], 'created')
        self.assertEqual(HITS, [])
