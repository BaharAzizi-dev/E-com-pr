"""System settings reader (single source of truth).

All reads of SystemSetting go through get_system_setting() so that demo timers
can override live DB values (Phase 0 item).

Phase 9 adds Demo Controls: in mock mode only, the three accelerated timers,
the mock refund mode and the mock gateway's default scenario may also be
overridden by rows in the mock-only ``demo.setting`` table. Environment
variables keep precedence for the timers and ``MOCK_REFUND_MODE`` (they are the
deployment-level switch and are refused in live mode by ``core/startup.py``).
Outside mock mode no demo override is ever read, so a live request can never
enable demo behaviour through a stored row, request parameter, cookie or
header.
"""
import os

from django.conf import settings
from django.db import DatabaseError, connection

# System setting key -> (demo.setting key, environment variable).
# All three overrides are expressed in MINUTES.
_DEMO_OVERRIDES = {
    'reservation_ttl_min': ('override_reservation_ttl_min', 'DEMO_RESERVATION_TTL_MIN'),
    'seller_sla_hours': ('override_seller_sla_min', 'DEMO_SELLER_SLA_MIN'),
    'auto_complete_hours': ('override_auto_complete_min', 'DEMO_AUTO_COMPLETE_MIN'),
}

# Defaults seeded for the demo workflow (PRD 12.5 and default scenario S1).
DEMO_DEFAULTS = {
    'default_scenario': 'S1',
    'mock_refund_mode': 'success',
    'override_reservation_ttl_min': '3',
    'override_seller_sla_min': '5',
    'override_auto_complete_min': '5',
}

MOCK_REFUND_MODES = ('success', 'delayed', 'fail')


def _demo_mode():
    """Return True only when the configured payment mode is ``mock``."""
    return str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock'


def get_demo_setting(key, default=None):
    """Read one mock-only demo setting; never available outside mock mode."""
    if not _demo_mode():
        return default
    try:
        with connection.cursor() as cur:
            cur.execute('SELECT value FROM demo.setting WHERE key = %s', [key])
            row = cur.fetchone()
    except DatabaseError:
        # Live databases intentionally do not create the demo schema.
        return default
    return default if row is None else row[0]


def set_demo_setting(key, value, actor_user_id=None):
    """Upsert one mock-only demo setting (caller must already be mock-only)."""
    with connection.cursor() as cur:
        cur.execute(
            'INSERT INTO demo.setting (key, value, updated_by, updated_at) '
            'VALUES (%s, %s, %s, now()) '
            'ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, '
            'updated_by = EXCLUDED.updated_by, updated_at = now()',
            [key, str(value), actor_user_id],
        )


def get_demo_timer_override(key):
    """Return the demo timer override in minutes for a system setting key.

    Only mock mode reads these overrides. Environment variables take
    precedence over the Demo Controls table; invalid/non-positive values are
    ignored. Returns ``None`` when no override is active.
    """
    if not _demo_mode():
        return None
    mapping = _DEMO_OVERRIDES.get(key)
    if mapping is None:
        return None
    demo_key, env_name = mapping
    env_value = os.getenv(env_name)
    if env_value:
        try:
            return int(env_value)
        except ValueError:
            pass
    raw = get_demo_setting(demo_key)
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def get_system_setting(key, default=None):
    """Return an integer setting value, applying demo overrides when present."""
    override = get_demo_timer_override(key)
    if override is not None:
        return override

    with connection.cursor() as cur:
        cur.execute('SELECT value_int FROM system_setting WHERE key = %s', [key])
        row = cur.fetchone()
    if row is None:
        return default
    return row[0]


def get_mock_refund_mode():
    """Effective mock refund mode: env > Demo Controls row > ``success``.

    Outside mock mode neither the environment override nor the mock-only
    ``demo.setting`` table is read; the default is returned.
    """
    if not _demo_mode():
        return DEMO_DEFAULTS['mock_refund_mode']
    env_mode = os.getenv('MOCK_REFUND_MODE')
    if env_mode:
        return env_mode.lower()
    mode = get_demo_setting('mock_refund_mode', 'success')
    return str(mode or 'success').lower()


def get_default_scenario():
    """Mock gateway default scenario chosen in Demo Controls (default S1)."""
    return get_demo_setting('default_scenario', DEMO_DEFAULTS['default_scenario'])


def get_payment_mode():
    """PAYMENT_MODE is read from the environment only; never from the DB."""
    return os.getenv('PAYMENT_MODE', 'mock').lower()
