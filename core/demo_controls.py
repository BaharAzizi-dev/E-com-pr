"""Mock-only Demo Controls service (PRD 12.3/12.5, AC-12, F-17).

Every function here is called only from the admin + mock-only Demo Controls
views (which return 404 in live mode and for every non-admin). Nothing in this
module can be enabled by a request parameter, cookie or header: the payment
mode comes from Django settings (ultimately the environment), and persisted
demo overrides live in the mock-only ``demo.setting`` table, read by
``core.settings_reader`` only when ``PAYMENT_MODE=mock``.

S9 amount tamper is P1 and intentionally not built.
"""
import json
import logging
import os
import secrets

from django.db import connection
from django.test import Client

from core.audit import write_audit
from core.settings_reader import (
    DEMO_DEFAULTS,
    MOCK_REFUND_MODES,
    get_demo_setting,
    set_demo_setting,
)
from orders.checkout import CALLBACK_PATH

logger = logging.getLogger(__name__)

SCENARIO_CHOICES = (
    ('S1', 'پرداخت موفق'),
    ('S2', 'پرداخت ناموفق (موجودی ناکافی)'),
    ('S3', 'انصراف کاربر'),
    ('S4', 'بستن پنجره بدون پرداخت'),
    ('S5', 'پرداخت موفق بدون اطلاع به فروشگاه'),
    ('S6', 'پرداخت موفق با کالبک تکراری'),
    ('S10', 'ارسال کالبک جعلی'),
)
SCENARIO_CODES = tuple(code for code, _label in SCENARIO_CHOICES)

REFUND_MODE_CHOICES = (
    ('success', 'موفق'),
    ('delayed', 'تأخیری (حدود ۶۰ ثانیه)'),
    ('fail', 'ناموفق (صف بازپرداخت ناموفق)'),
)

TIMER_FIELDS = (
    ('reservation_ttl_min', 'override_reservation_ttl_min', 'DEMO_RESERVATION_TTL_MIN',
     'مهلت رزرو موجودی (دقیقه)'),
    ('seller_sla_min', 'override_seller_sla_min', 'DEMO_SELLER_SLA_MIN',
     'مهلت پذیرش فروشنده (دقیقه)'),
    ('auto_complete_min', 'override_auto_complete_min', 'DEMO_AUTO_COMPLETE_MIN',
     'تکمیل خودکار پس از آمادهٔ تحویل (دقیقه)'),
)
TIMER_MIN = 1
TIMER_MAX = 10080


def _env_present(env_name):
    return bool(str(os.environ.get(env_name, '') or '').strip())


def controls_state():
    """Current persisted values (or demo defaults when no row exists)."""
    timers = {
        form_key: get_demo_setting(demo_key, DEMO_DEFAULTS[demo_key])
        for form_key, demo_key, _env_name, _label in TIMER_FIELDS
    }
    return {
        'default_scenario': get_demo_setting(
            'default_scenario', DEMO_DEFAULTS['default_scenario']
        ),
        'refund_mode': get_demo_setting(
            'mock_refund_mode', DEMO_DEFAULTS['mock_refund_mode']
        ),
        'timers': timers,
        'env': {
            'refund_mode': _env_present('MOCK_REFUND_MODE'),
            'timers': {
                form_key: _env_present(env_name)
                for form_key, _demo_key, env_name, _label in TIMER_FIELDS
            },
        },
    }


def set_default_scenario(actor_user_id, scenario, *, ip=None):
    if scenario not in SCENARIO_CODES:
        raise ValueError('unknown scenario')
    old = get_demo_setting('default_scenario', DEMO_DEFAULTS['default_scenario'])
    set_demo_setting('default_scenario', scenario, actor_user_id)
    if old != scenario:
        write_audit(
            actor_user_id,
            'demo.default_scenario.changed',
            target_type='demo_setting',
            before_state={'key': 'default_scenario', 'value': old},
            after_state={'key': 'default_scenario', 'value': scenario},
            reason='Demo Controls: default scenario changed',
            ip=ip,
        )
    return old, scenario


def set_refund_mode(actor_user_id, mode, *, ip=None):
    mode = str(mode or '').strip().lower()
    if mode not in MOCK_REFUND_MODES:
        raise ValueError('unknown refund mode')
    old = get_demo_setting('mock_refund_mode', DEMO_DEFAULTS['mock_refund_mode'])
    set_demo_setting('mock_refund_mode', mode, actor_user_id)
    if old != mode:
        write_audit(
            actor_user_id,
            'demo.mock_refund_mode.changed',
            target_type='demo_setting',
            before_state={'key': 'mock_refund_mode', 'value': old},
            after_state={'key': 'mock_refund_mode', 'value': mode},
            reason='Demo Controls: mock refund mode changed',
            ip=ip,
        )
    return old, mode


def parse_timer_value(raw, *, label=''):
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError(f'{label or "timer"} must be a whole number of minutes') from None
    if value < TIMER_MIN or value > TIMER_MAX:
        raise ValueError(
            f'{label or "timer"} must be between {TIMER_MIN} and {TIMER_MAX} minutes'
        )
    return value


def set_timer_overrides(actor_user_id, values, *, ip=None):
    """Persist the three mock timer overrides and audit old/new values."""
    old = {}
    new = {}
    for form_key, demo_key, _env_name, label in TIMER_FIELDS:
        old_value = get_demo_setting(demo_key, DEMO_DEFAULTS[demo_key])
        if form_key not in values or str(values[form_key]).strip() == '':
            raise ValueError(f'{label} is required')
        new_value = str(parse_timer_value(values[form_key], label=label))
        old[form_key] = old_value
        new[form_key] = new_value
    for form_key, demo_key, _env_name, _label in TIMER_FIELDS:
        set_demo_setting(demo_key, new[form_key], actor_user_id)
    if old != new:
        write_audit(
            actor_user_id,
            'demo.timers.changed',
            target_type='demo_setting',
            before_state=old,
            after_state=new,
            reason='Demo Controls: timer overrides changed',
            ip=ip,
        )
    return old, new


def _jsonable(value):
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


def run_jobs_now(actor_user_id, *, ip=None):
    """Call the same five real job functions registered in the scheduler."""
    from core.management.commands.run_scheduler import JOBS

    results = []
    for spec in JOBS:
        try:
            value = spec.func()
            results.append({
                'id': spec.id,
                'ok': True,
                'result': _jsonable(value),
            })
        except Exception as exc:  # noqa: BLE001 - show each job's failure, keep going
            logger.warning('demo_job_failed job=%s error=%s', spec.id, type(exc).__name__)
            results.append({
                'id': spec.id,
                'ok': False,
                'error': f'{type(exc).__name__}: {exc}',
            })
    write_audit(
        actor_user_id,
        'demo.jobs_run',
        target_type='demo',
        after_state={'results': results},
        reason='Demo Controls: run jobs now',
        ip=ip,
    )
    return results


def send_forged_callback(actor_user_id, *, host=None, ip=None):
    """Send a forged S10 callback to the real shop callback endpoint.

    The endpoint is called in-process through the real middleware/URL stack;
    it must reject the unknown authority (404) and write its own
    ``security.forged_callback`` Audit Log row. This action never changes any
    payment or order.
    """
    authority = f'FORGED-DEMO-{secrets.token_hex(8)}'
    callback_url = f'{CALLBACK_PATH}?Authority={authority}&Status=OK'
    client = Client()
    response = client.get(
        callback_url,
        HTTP_HOST=host or 'localhost',
        REMOTE_ADDR=ip or '127.0.0.1',
    )
    with connection.cursor() as cur:
        cur.execute(
            "SELECT id FROM audit_log WHERE action = 'security.forged_callback' "
            'AND reason LIKE %s ORDER BY id DESC LIMIT 1',
            [f'%{authority}%'],
        )
        security_row = cur.fetchone()
    result = {
        'authority': authority,
        'status_code': response.status_code,
        'rejected': response.status_code == 404,
        'security_event_written': security_row is not None,
    }
    write_audit(
        actor_user_id,
        'demo.forged_callback',
        target_type='callback',
        after_state=result,
        reason='Demo Controls: forged callback test',
        ip=ip,
    )
    return result


def format_job_result(result):
    """Compact human-readable result for the Django message list."""
    if result.get('ok'):
        return f"{result['id']}: {json.dumps(result.get('result'), ensure_ascii=False)}"
    return f"{result['id']}: ERROR {result.get('error')}"
