from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from core.apps import CoreConfig
from core.startup import DEFAULT_SECRET_KEY, validate_live_payment_mode


def live_settings(**overrides):
    values = {
        'PAYMENT_MODE': 'live',
        'SECRET_KEY': 'a-long-random-production-secret',
        'DEV_INBOX_ENABLED': False,
        'MOCK_PAYMENT_GATEWAY_ENABLED': False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class LiveModeStartupGuardTests(SimpleTestCase):
    def test_live_mode_refuses_the_default_secret_key(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'SECRET_KEY'):
            validate_live_payment_mode(
                live_settings(SECRET_KEY=DEFAULT_SECRET_KEY), environ={}
            )

    def test_live_mode_refuses_an_empty_secret_key(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'SECRET_KEY'):
            validate_live_payment_mode(live_settings(SECRET_KEY=''), environ={})

    def test_live_mode_refuses_the_dev_inbox(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'DEV_INBOX_ENABLED'):
            validate_live_payment_mode(
                live_settings(DEV_INBOX_ENABLED=True), environ={}
            )

    def test_live_mode_refuses_the_mock_gateway(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'MOCK_PAYMENT_GATEWAY_ENABLED'):
            validate_live_payment_mode(
                live_settings(MOCK_PAYMENT_GATEWAY_ENABLED=True), environ={}
            )

    def test_live_mode_refuses_demo_timer_and_refund_mode_overrides(self):
        for name in (
            'DEMO_RESERVATION_TTL_MIN',
            'DEMO_SELLER_SLA_MIN',
            'DEMO_AUTO_COMPLETE_MIN',
            'MOCK_REFUND_MODE',
        ):
            with self.subTest(name=name), self.assertRaisesMessage(
                ImproperlyConfigured, name
            ):
                validate_live_payment_mode(live_settings(), environ={name: '3'})

    def test_a_safe_live_configuration_starts(self):
        self.assertIsNone(
            validate_live_payment_mode(live_settings(), environ={})
        )

    def test_mock_mode_allows_dev_features_and_the_default_key(self):
        settings_obj = live_settings(
            PAYMENT_MODE='mock',
            SECRET_KEY=DEFAULT_SECRET_KEY,
            DEV_INBOX_ENABLED=True,
        )
        self.assertIsNone(validate_live_payment_mode(settings_obj, environ={}))

    def test_an_unknown_payment_mode_is_refused(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'PAYMENT_MODE'):
            validate_live_payment_mode(
                live_settings(PAYMENT_MODE='production'), environ={}
            )

    @override_settings(
        PAYMENT_MODE='live',
        SECRET_KEY=DEFAULT_SECRET_KEY,
        DEV_INBOX_ENABLED=False,
        MOCK_PAYMENT_GATEWAY_ENABLED=False,
    )
    def test_reads_real_django_settings_by_default(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_live_payment_mode(environ={})

    def test_app_ready_runs_the_guard(self):
        with patch('core.startup.validate_live_payment_mode') as guard:
            CoreConfig('core', __import__('core')).ready()
        guard.assert_called_once_with()
