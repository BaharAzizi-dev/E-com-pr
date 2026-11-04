from django.test import TestCase

from core.persian import format_rials, normalize_digits
from core.settings_reader import get_payment_mode, get_system_setting


class PersianUtilsTests(TestCase):
    def test_format_rials_persian_digits(self):
        self.assertEqual(format_rials(1200000), '۱,۲۰۰,۰۰۰')

    def test_normalize_digits(self):
        self.assertEqual(normalize_digits('۱۲۳'), '123')


class SettingsTests(TestCase):
    def test_commission_setting(self):
        self.assertEqual(get_system_setting('commission_bps'), 500)

    def test_payment_mode_from_env(self):
        self.assertEqual(get_payment_mode(), 'mock')
