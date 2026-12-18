"""Admin Audit Log search/filter (F-16, US-A08, PRD 12.5, SEC-09).

The page is read-only and admin-only. It never exposes plaintext secrets:
before/after states and free text are passed through a defensive sanitizer
that masks sensitive keys and national-ID/IBAN patterns even though existing
writers already store masked values.
"""
import json
import re

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseNotAllowed
from django.shortcuts import render

from accounts.permissions import role_required
from core.models import AuditLog
from core.persian import normalize_digits, parse_jalali_date

AUDIT_PER_PAGE = 30

SENSITIVE_KEY_RE = re.compile(
    r'(national|iban|enc|key|secret|token|password|passwd|cvv|card|pan)',
    re.IGNORECASE,
)
# A 10-digit national ID, an IR + 24-digit IBAN or a credential-like token
# (obviously fake data in tests); phone numbers are 11 digits and are not
# matched by \b\d{10}\b.
SENSITIVE_VALUE_RE = re.compile(
    r'(IR\s*\d{24}|\b\d{10}\b|'
    r'\b(?:api[_-]?key|key|secret|token|password)\b\s*[:=]?\s*[A-Za-z0-9_\-]{8,})',
    re.IGNORECASE,
)
MASK = '***'


def sanitize_audit_value(value, key=None):
    """Recursively mask sensitive keys and ID/IBAN patterns in audit data."""
    if key is not None and SENSITIVE_KEY_RE.search(str(key)):
        return MASK
    if isinstance(value, dict):
        return {
            str(k): sanitize_audit_value(v, key=k)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_audit_value(item) for item in value]
    if isinstance(value, str):
        return SENSITIVE_VALUE_RE.sub(MASK, value)
    return value


def _pretty(value):
    if value is None:
        return ''
    cleaned = sanitize_audit_value(value)
    if isinstance(cleaned, str):
        return cleaned
    return json.dumps(cleaned, ensure_ascii=False, indent=1, sort_keys=True)


def _parse_date(raw, label, errors):
    try:
        return parse_jalali_date(raw)
    except ValueError:
        errors.append(f'{label} معتبر نیست؛ قالب درست: ۱۴۰۵/۰۹/۲۷')
        return None


@role_required('admin')
def audit_log_search(request):
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])

    actor = (request.GET.get('actor') or '').strip()
    action = (request.GET.get('action') or '').strip()
    entity = (request.GET.get('entity') or '').strip()
    date_from_raw = (request.GET.get('date_from') or '').strip()
    date_to_raw = (request.GET.get('date_to') or '').strip()
    text = (request.GET.get('q') or '').strip()
    errors = []

    qs = AuditLog.objects.select_related('actor_user').order_by('-created_at', '-id')

    if actor:
        actor_digits = normalize_digits(actor).strip()
        if actor_digits.isdigit() and len(actor_digits) <= 6:
            # Short numbers are user ids, not substrings of 11-digit phones.
            qs = qs.filter(actor_user_id=int(actor_digits))
        else:
            actor_q = (
                Q(actor_user__display_name__icontains=actor)
                | Q(actor_user__phone__icontains=actor_digits)
            )
            if actor_digits.isdigit():
                actor_q |= Q(actor_user_id=int(actor_digits))
            qs = qs.filter(actor_q)
    if action:
        qs = qs.filter(action=action)
    if entity:
        entity_digits = normalize_digits(entity).strip()
        if ':' in entity_digits:
            target_type, _, target_id = entity_digits.partition(':')
            if target_type.strip():
                qs = qs.filter(target_type__icontains=target_type.strip())
            if target_id.strip().isdigit():
                qs = qs.filter(target_id=int(target_id.strip()))
        elif entity_digits.isdigit():
            qs = qs.filter(target_id=int(entity_digits))
        else:
            qs = qs.filter(target_type__icontains=entity)
    date_from = _parse_date(date_from_raw, 'تاریخ شروع', errors)
    date_to = _parse_date(date_to_raw, 'تاریخ پایان', errors)
    if date_from and date_to and date_from > date_to:
        errors.append('تاریخ شروع نباید بعد از تاریخ پایان باشد.')
    else:
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)
    if text:
        qs = qs.filter(
            Q(action__icontains=text)
            | Q(reason__icontains=text)
            | Q(target_type__icontains=text)
            | Q(before_state__icontains=text)
            | Q(after_state__icontains=text)
        )

    paginator = Paginator(qs, AUDIT_PER_PAGE)
    page_obj = paginator.get_page(request.GET.get('page'))
    rows = []
    for row in page_obj.object_list:
        actor_user = row.actor_user
        rows.append({
            'id': row.id,
            'created_at': row.created_at,
            'actor_label': (
                (actor_user.display_name or actor_user.phone)
                if actor_user else 'سیستم'
            ),
            'actor_phone': actor_user.phone if actor_user else '',
            'action': row.action,
            'target_type': row.target_type or '',
            'target_id': row.target_id,
            'reason': sanitize_audit_value(row.reason) if row.reason else '',
            'before_display': _pretty(row.before_state),
            'after_display': _pretty(row.after_state),
            'ip': row.ip or '',
        })

    actions = list(
        AuditLog.objects.order_by('action').values_list('action', flat=True).distinct()
    )
    params = request.GET.copy()
    params.pop('page', None)
    return render(
        request,
        'reports/audit_log.html',
        {
            'rows': rows,
            'page_obj': page_obj,
            'paginator': paginator,
            'querystring': params.urlencode(),
            'actions': actions,
            'filters': {
                'actor': actor,
                'action': action,
                'entity': entity,
                'date_from': date_from_raw,
                'date_to': date_to_raw,
                'q': text,
            },
            'errors': errors,
        },
    )
