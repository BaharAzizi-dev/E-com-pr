"""System settings reader (single source of truth).

All reads of SystemSetting go through get_system_setting() so that demo timers
can override live DB values via environment variables (Phase 0 item).
"""
import os

from django.db import connection

# Environment overrides for demo timers (minutes). When set, these take precedence
# over the DB values for the three demo-accelerated timers.
_DEMO_OVERRIDES = {
    'reservation_ttl_min': 'DEMO_RESERVATION_TTL_MIN',
    'seller_sla_hours': 'DEMO_SELLER_SLA_MIN',   # interpreted as minutes when set
    'auto_complete_hours': 'DEMO_AUTO_COMPLETE_MIN',
}


def get_system_setting(key, default=None):
    """Return an integer setting value, applying demo overrides when present."""
    # Demo timer overrides
    env_name = _DEMO_OVERRIDES.get(key)
    if env_name and os.getenv(env_name):
        try:
            return int(os.getenv(env_name))
        except ValueError:
            pass

    with connection.cursor() as cur:
        cur.execute('SELECT value_int FROM system_setting WHERE key = %s', [key])
        row = cur.fetchone()
    if row is None:
        return default
    return row[0]


def get_payment_mode():
    """PAYMENT_MODE is read from the environment only; never from the DB."""
    return os.getenv('PAYMENT_MODE', 'mock').lower()
