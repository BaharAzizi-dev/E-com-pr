"""Startup guards that make unsafe production configurations fail loudly.

Architecture §11.3: in live payment mode the app must not start with mock
features or the development secret key present. These checks run from
``CoreConfig.ready`` so every entry point (runserver, WSGI, ASGI, management
commands) sees them.
"""
import logging
import os

from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

DEFAULT_SECRET_KEY = 'dev-secret-key-change-in-production'

# Environment variables that belong to the demo/mock workflow. They are allowed
# in mock mode and refused in live mode.
DEMO_ONLY_ENV_VARS = (
    'DEMO_RESERVATION_TTL_MIN',
    'DEMO_SELLER_SLA_MIN',
    'DEMO_AUTO_COMPLETE_MIN',
    'MOCK_REFUND_MODE',
)

# Settings that turn a mock-only feature on. They must be false in live mode.
MOCK_ONLY_SETTINGS = (
    'DEV_INBOX_ENABLED',
    'MOCK_PAYMENT_GATEWAY_ENABLED',
)

VALID_PAYMENT_MODES = ('mock', 'live')


def validate_live_payment_mode(settings_obj=None, environ=None):
    """Raise ``ImproperlyConfigured`` for an unsafe live configuration.

    The function takes injectable ``settings_obj`` and ``environ`` so it can be
    tested without reloading Django. When called normally it reads the real
    Django settings and process environment.
    """
    if settings_obj is None:
        from django.conf import settings as settings_obj
    if environ is None:
        environ = os.environ

    mode = str(getattr(settings_obj, 'PAYMENT_MODE', 'mock')).lower()
    if mode not in VALID_PAYMENT_MODES:
        raise ImproperlyConfigured(
            f"PAYMENT_MODE must be one of {VALID_PAYMENT_MODES}; got {mode!r}."
        )
    if mode != 'live':
        return

    problems = []
    secret_key = getattr(settings_obj, 'SECRET_KEY', '') or ''
    if not secret_key or secret_key == DEFAULT_SECRET_KEY:
        problems.append('the default development SECRET_KEY is set')

    for name in MOCK_ONLY_SETTINGS:
        if getattr(settings_obj, name, False):
            problems.append(f'{name} is enabled')

    for name in DEMO_ONLY_ENV_VARS:
        if str(environ.get(name, '') or '').strip():
            problems.append(f'{name} is set')

    if problems:
        raise ImproperlyConfigured(
            'Refusing to start in live payment mode: ' + '; '.join(problems) + '.'
        )


def log_payout_encryption_warning():
    """Log a safe startup warning if payout-detail encryption is unusable.

    Never includes the key value or any encrypted/decrypted payout data.
    """
    from wallet.crypto import KEY_ENV, encryption_key_status

    status = encryption_key_status()
    if status != 'ok':
        logger.warning(
            'payout encryption key is %s (%s); payout details cannot be '
            'encrypted or decrypted until a valid key is configured',
            status,
            KEY_ENV,
        )
