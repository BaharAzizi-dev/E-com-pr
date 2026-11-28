from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase

from core.persian import format_rials, normalize_digits
from core.settings_reader import get_payment_mode, get_system_setting


class PersianUtilsTests(TestCase):
    def test_format_rials_persian_digits(self):
        self.assertEqual(format_rials(1200000), '۱,۲۰۰,۰۰۰')

    def test_normalize_digits(self):
        self.assertEqual(normalize_digits('۱۲۳'), '123')

    def test_template_filters(self):
        rendered = Template(
            '{% load persian_tags %}'
            '{{ amount|rials }}|{{ amount|toman }}|{{ dt|jalali }}'
        ).render(Context({'amount': 1200000, 'dt': datetime(2026, 3, 21, 12, 0)}))
        self.assertEqual(rendered, '۱,۲۰۰,۰۰۰|۱۲۰,۰۰۰|1405/01/01')

    def test_template_filters_accept_none(self):
        rendered = Template(
            '{% load persian_tags %}'
            '{{ missing|rials }}|{{ missing|toman }}|{{ missing|jalali }}'
        ).render(Context({}))
        self.assertEqual(rendered, '||')


class SettingsTests(TestCase):
    def test_commission_setting(self):
        self.assertEqual(get_system_setting('commission_bps'), 500)

    def test_payment_mode_from_env(self):
        self.assertEqual(get_payment_mode(), 'mock')


class StaticAssetTests(SimpleTestCase):
    def test_vazirmatn_font_and_licence_are_present(self):
        font_dir = Path(settings.BASE_DIR) / 'static' / 'fonts'
        for name in (
            'Vazirmatn-Regular.woff2',
            'Vazirmatn-Medium.woff2',
            'Vazirmatn-Bold.woff2',
            'LICENSE.txt',
        ):
            self.assertTrue((font_dir / name).is_file(), msg=f'missing static/fonts/{name}')
        self.assertIn(
            'SIL Open Font License',
            (font_dir / 'LICENSE.txt').read_text(encoding='utf-8'),
        )
