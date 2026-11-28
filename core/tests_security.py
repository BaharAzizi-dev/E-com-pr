import json
import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

SNAPSHOT_CODE = """
import json
import config.settings as s
print(json.dumps({
    'DEBUG': s.DEBUG,
    'SECURE_SSL_REDIRECT': s.SECURE_SSL_REDIRECT,
    'SECURE_HSTS_SECONDS': s.SECURE_HSTS_SECONDS,
    'SECURE_HSTS_INCLUDE_SUBDOMAINS': s.SECURE_HSTS_INCLUDE_SUBDOMAINS,
    'SECURE_HSTS_PRELOAD': s.SECURE_HSTS_PRELOAD,
    'SESSION_COOKIE_SECURE': s.SESSION_COOKIE_SECURE,
    'CSRF_COOKIE_SECURE': s.CSRF_COOKIE_SECURE,
}))
"""


class TransportSecuritySettingsTests(SimpleTestCase):
    """The settings module is re-read in a subprocess with a chosen DEBUG value."""

    def _snapshot(self, *, debug):
        env = os.environ.copy()
        env.update(
            {
                'DJANGO_DEBUG': 'True' if debug else 'False',
                'DJANGO_SECRET_KEY': 'unit-test-only-secret-key',
                'PAYMENT_MODE': 'mock',
            }
        )
        result = subprocess.run(
            [sys.executable, '-c', SNAPSHOT_CODE],
            cwd=Path(settings.BASE_DIR),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(result.stdout)

    def test_production_turns_on_https_hsts_and_secure_cookies(self):
        snapshot = self._snapshot(debug=False)
        self.assertFalse(snapshot['DEBUG'])
        self.assertTrue(snapshot['SECURE_SSL_REDIRECT'])
        self.assertEqual(snapshot['SECURE_HSTS_SECONDS'], 31536000)
        self.assertTrue(snapshot['SECURE_HSTS_INCLUDE_SUBDOMAINS'])
        self.assertTrue(snapshot['SECURE_HSTS_PRELOAD'])
        self.assertTrue(snapshot['SESSION_COOKIE_SECURE'])
        self.assertTrue(snapshot['CSRF_COOKIE_SECURE'])

    def test_development_keeps_plain_http_working(self):
        snapshot = self._snapshot(debug=True)
        self.assertTrue(snapshot['DEBUG'])
        self.assertFalse(snapshot['SECURE_SSL_REDIRECT'])
        self.assertEqual(snapshot['SECURE_HSTS_SECONDS'], 0)
        self.assertFalse(snapshot['SECURE_HSTS_INCLUDE_SUBDOMAINS'])
        self.assertFalse(snapshot['SECURE_HSTS_PRELOAD'])
        self.assertFalse(snapshot['SESSION_COOKIE_SECURE'])
        self.assertFalse(snapshot['CSRF_COOKIE_SECURE'])
