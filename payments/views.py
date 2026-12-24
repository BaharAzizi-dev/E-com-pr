"""The shop's payment callback endpoint (PRD 5.3.1 steps 5-8, SEC-07).

The gateway redirects the browser here with ``Authority`` and ``Status``
query parameters. The view does exactly three things, in this order: rate
limit the caller, look the payment up by ``authority`` only, and hand the
result to :func:`payments.verify.handle_callback`. The page it renders reads
every number from the database, never from the query (step 8), and the
rejection page is a single fixed message that reflects nothing back
("discloses nothing").
"""
import hashlib
import logging

from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.audit import write_audit
from core.notifications import notify_admins
from core.ratelimit import rate_limit_hit
from payments.verify import (
    CALLBACK_AUTHORITY_LIMIT,
    CALLBACK_IP_LIMIT,
    CALLBACK_WINDOW_MINUTES,
    UnknownAuthority,
    handle_callback,
)

logger = logging.getLogger(__name__)


def _client_ip(request):
    ip = request.META.get('REMOTE_ADDR') or None
    return ip or None


@require_http_methods(['GET'])
def payment_callback(request):
    """One gateway redirect in: verify server-to-server, render DB state."""
    authority = (request.GET.get('Authority') or '').strip()
    # Recorded for forensics only; never used to decide anything (SEC-07).
    status_param = request.GET.get('Status')
    ip = _client_ip(request)

    allowed = rate_limit_hit(
        f'callback:ip:{ip}', CALLBACK_IP_LIMIT, CALLBACK_WINDOW_MINUTES
    )
    if allowed and authority:
        allowed = rate_limit_hit(
            f'callback:authority:{authority[:64]}',
            CALLBACK_AUTHORITY_LIMIT,
            CALLBACK_WINDOW_MINUTES,
        )
    if not allowed:
        write_audit(
            None, 'security.callback_rate_limited', target_type='callback',
            reason='payment callback rate limit exceeded', ip=ip,
        )
        return render(
            request, 'payments/result.html', {'state': 'rate_limited'},
            status=429,
        )

    try:
        payment = handle_callback(
            authority=authority, ip=ip, status_param=status_param
        )
    except UnknownAuthority:
        # PRD 5.3.3: unknown or foreign authority -> reject, security log,
        # no state change. The page is one fixed sentence: no reflection of
        # the query, no order or payment detail (SEC-07 discloses nothing).
        write_audit(
            None, 'security.forged_callback', target_type='payment',
            reason=f'callback for unknown authority {authority[:64]!r}', ip=ip,
        )
        # Admin notification: hash only, never the raw authority or caller data.
        authority_digest = hashlib.sha256(authority.encode('utf-8')).hexdigest()[:16]
        notify_admins(
            'admin_unknown_payment',
            f'unknown_payment:{authority_digest}',
            ref_type='payment',
        )
        logger.warning('callback_rejected unknown_authority ip=%s', ip)
        return render(
            request, 'payments/result.html', {'state': 'rejected'}, status=404
        )

    payment.refresh_from_db()
    order = payment.order
    context = {
        # The three buyer-visible states of PRD 609: successful / failed with
        # retry / under review — all derived from the stored payment row.
        'state': {'paid': 'paid', 'failed': 'failed'}.get(
            payment.status, 'review'
        ),
        'payment': payment,
        'order': order,
        'can_retry': (
            payment.status == 'failed'
            and order.order_status == 'pending_payment'
            and timezone.now() < order.expires_at
        ),
    }
    return render(request, 'payments/result.html', context)
