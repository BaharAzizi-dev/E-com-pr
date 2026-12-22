import io
import json
import logging
from unittest.mock import patch

from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.logging_filters import (
    JsonFormatter,
    RedactSecretsFilter,
    RequestIDFilter,
)
from core.request_context import reset_request_id, set_request_id


class RedactionAndFormattingTests(SimpleTestCase):
    def _formatted(self, message, request_id='req-123'):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(RequestIDFilter())
        handler.addFilter(RedactSecretsFilter())
        handler.setFormatter(JsonFormatter())
        logger = logging.getLogger('core.tests_logging.probe')
        logger.handlers = [handler]
        logger.propagate = False
        logger.setLevel(logging.INFO)
        token = set_request_id(request_id)
        try:
            logger.info(message)
        finally:
            reset_request_id(token)
        return json.loads(stream.getvalue())

    def test_structured_log_has_request_id(self):
        payload = self._formatted('order paid')
        self.assertEqual(payload['request_id'], 'req-123')
        self.assertEqual(payload['message'], 'order paid')
        self.assertEqual(payload['level'], 'INFO')
        self.assertIn('time', payload)

    def test_redaction_still_applies_to_structured_logs(self):
        payload = self._formatted('phone=09123456789 card=1234567890123456 otp=654321')
        self.assertNotIn('09123456789', payload['message'])
        self.assertNotIn('1234567890123456', payload['message'])
        self.assertNotIn('654321', payload['message'])
        self.assertIn('***', payload['message'])


class RequestIDMiddlewareTests(TestCase):
    def test_response_gets_a_request_id(self):
        response = self.client.get('/')
        self.assertTrue(response['X-Request-ID'])

    def test_safe_incoming_request_id_is_reused(self):
        response = self.client.get('/', headers={'X-Request-ID': 'proxy-abc_123'})
        self.assertEqual(response['X-Request-ID'], 'proxy-abc_123')

    def test_unsafe_incoming_request_id_is_replaced(self):
        response = self.client.get('/', headers={'X-Request-ID': 'bad id with spaces'})
        self.assertNotEqual(response['X-Request-ID'], 'bad id with spaces')
        self.assertTrue(response['X-Request-ID'])


class PasswordAndOtpLoggingTests(TestCase):
    def test_password_never_appears_in_logs_or_audit(self):
        phone = '09123456789'
        password = 'Log-Fake-Pass-2026!'
        with self.assertLogs(level='DEBUG') as captured:
            logging.getLogger(__name__).info('password flow test start')
            signup = self.client.post(
                reverse('signup'),
                {'phone': phone, 'password': password, 'password2': password},
            )
            self.assertEqual(signup.status_code, 302)
            login = self.client.post(
                reverse('login'), {'phone': phone, 'password': password}
            )
            self.assertEqual(login.status_code, 302)
            bad = self.client.post(
                reverse('login'), {'phone': phone, 'password': password + 'x'}
            )
            self.assertEqual(bad.status_code, 200)
            with connection.cursor() as cur:
                cur.execute('SELECT row_to_json(a)::text FROM audit_log a')
                audit_rows = '\n'.join(row[0] for row in cur.fetchall())

        text = '\n'.join(captured.output)
        self.assertNotIn(password, text)
        self.assertNotIn(phone, text)
        self.assertNotIn(password, audit_rows)
        self.assertNotIn(phone, audit_rows)

    def test_otp_code_never_appears_in_logs(self):
        phone = '09123456789'
        password = 'Log-Otp-Fake-2026!'
        signup = self.client.post(
            reverse('signup'),
            {'phone': phone, 'password': password, 'password2': password},
        )
        self.assertEqual(signup.status_code, 302)
        login = self.client.post(
            reverse('login'), {'phone': phone, 'password': password}
        )
        self.assertEqual(login.status_code, 302)
        with (
            patch('accounts.otp.generate_code', return_value='654321'),
            self.assertLogs(level='DEBUG') as captured,
        ):
            logging.getLogger(__name__).info('otp flow test start')
            response = self.client.post(
                reverse('otp_request'), {'phone': phone}, REMOTE_ADDR='127.0.0.1'
            )
            self.assertEqual(response.status_code, 200)
            with connection.cursor() as cur:
                cur.execute('SELECT code FROM demo.dev_inbox ORDER BY id DESC LIMIT 1')
                code = cur.fetchone()[0]
            self.assertEqual(code, '654321')
            self.client.post(
                reverse('otp_verify'),
                {'phone': phone, 'code': code},
                REMOTE_ADDR='127.0.0.1',
            )

        text = '\n'.join(captured.output)
        self.assertNotIn(code, text)
        self.assertNotIn(phone, text)


class DevInboxFailureLoggingTests(TestCase):
    def test_dev_inbox_failure_does_not_log_the_otp_or_full_phone(self):
        phone = '09123456789'
        with (
            patch('accounts.otp._check_rate_limit', return_value=True),
            patch('accounts.otp.generate_code', return_value='654321'),
            patch(
                'accounts.otp._write_dev_inbox',
                side_effect=Exception(
                    'DETAIL: Failing row contains (09123456789, 654321)'
                ),
            ),
            self.assertLogs('accounts.otp', level='ERROR') as captured,
        ):
            from accounts.otp import create_otp

            code = create_otp(phone)

        self.assertEqual(code, '654321')
        text = '\n'.join(captured.output)
        self.assertNotIn('654321', text)
        self.assertNotIn(phone, text)
        self.assertIn('***6789', text)
        self.assertIn('Exception', text)


class OtpRequestFailureLoggingTests(TestCase):
    def test_request_failure_does_not_log_the_raw_exception(self):
        phone = '09123456789'
        password = 'Log-Otp-Fail-Fake-2026!'
        signup = self.client.post(
            reverse('signup'),
            {'phone': phone, 'password': password, 'password2': password},
        )
        self.assertEqual(signup.status_code, 302)
        login = self.client.post(
            reverse('login'), {'phone': phone, 'password': password}
        )
        self.assertEqual(login.status_code, 302)
        with (
            patch(
                'accounts.views.create_otp',
                side_effect=Exception(
                    'DETAIL: Failing row contains (09123456789, 654321)'
                ),
            ),
            self.assertLogs('accounts.views', level='INFO') as captured,
        ):
            response = self.client.post(
                reverse('otp_request'), {'phone': phone}, REMOTE_ADDR='127.0.0.1'
            )

        self.assertEqual(response.status_code, 200)
        text = '\n'.join(captured.output)
        self.assertNotIn('654321', text)
        self.assertNotIn(phone, text)
        self.assertIn('Exception', text)
