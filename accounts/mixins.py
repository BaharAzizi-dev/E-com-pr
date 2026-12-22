import logging

from django.core.exceptions import PermissionDenied
from django.db import connection

logger = logging.getLogger(__name__)


def get_user_roles(user_id):
    if user_id is None:
        return []
    with connection.cursor() as cur:
        cur.execute('SELECT role FROM user_role WHERE user_id = %s AND status = %s', [user_id, 'active'])
        return [r[0] for r in cur.fetchall()]


def has_role(user_id, role):
    return role in get_user_roles(user_id)


def get_client_ip(request):
    if request is None:
        return None
    from django.conf import settings
    remote = request.META.get('REMOTE_ADDR')
    trusted = getattr(settings, 'TRUSTED_PROXY_COUNT', 0) or 0
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff and trusted > 0:
        parts = [p.strip() for p in xff.split(',')]
        idx = len(parts) - trusted - 1
        if 0 <= idx < len(parts):
            return parts[idx]
    return remote


def _user_id(user):
    if user is None:
        return None
    return getattr(user, 'id', user)


def enforce_seller_ownership(queryset_or_model, user=None, user_id=None, column='seller_id'):
    if user is not None:
        user_id = _user_id(user)
    if not user_id:
        raise PermissionDenied('user is required')
    if not has_role(user_id, 'seller'):
        raise PermissionDenied('active seller role required')
    if isinstance(queryset_or_model, type):
        qs = queryset_or_model.objects.all()
    else:
        qs = queryset_or_model
    if qs is None:
        raise PermissionDenied('queryset is required')
    return qs.filter(**{column: user_id})


seller_queryset = enforce_seller_ownership


def revoke_user_sessions(user_id, *, reason, actor_user_id=None, ip=None):
    """Delete every server-side session for ``user_id`` and write one audit row.

    ``reason`` is mandatory: this is an administrative/security action, so the
    caller must say why it happened. ``actor_user_id`` is the person who asked
    (the user themselves for "log out everywhere", or an admin).
    """
    from django.contrib.sessions.models import Session

    from core.audit import write_audit
    if user_id is None:
        return 0
    reason = (reason or '').strip()
    if not reason:
        raise ValueError('reason is required for session revocation')
    count = 0
    for s in Session.objects.all():
        try:
            data = s.get_decoded()
        except Exception:  # noqa: BLE001, S112
            continue
        if str(data.get('_auth_user_id')) == str(user_id):
            s.delete()
            count += 1
    try:
        write_audit(
            actor_user_id if actor_user_id is not None else user_id,
            'session_revocation',
            target_type='user',
            target_id=user_id,
            reason=reason,
            ip=ip,
            requires_reason=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error('audit_write_failed action=session_revocation error=%s', exc)
    return count


def revoke_other_sessions(user_id, keep_session_key=None):
    """Delete every server-side session for ``user_id`` except one key.

    Used by change-password so the current device stays signed in while every
    other device is revoked.
    """
    from django.contrib.sessions.models import Session

    if user_id is None:
        return 0
    count = 0
    for s in Session.objects.all():
        if keep_session_key is not None and s.session_key == keep_session_key:
            continue
        try:
            data = s.get_decoded()
        except Exception:  # noqa: BLE001, S112
            continue
        if str(data.get('_auth_user_id')) == str(user_id):
            s.delete()
            count += 1
    return count


def check_ownership(obj, user, owner_field='user_id'):
    if user is None:
        raise PermissionDenied('user is required')
    uid = _user_id(user)
    if uid is None:
        raise PermissionDenied('user is required')
    owner_id = getattr(obj, owner_field, None)
    if owner_id is None:
        raise PermissionDenied('no owner')
    if str(owner_id) != str(uid):
        raise PermissionDenied('not owner')
    return True


owns = check_ownership
require_ownership = check_ownership


def check_not_own_store(buyer, store):
    if buyer is None or store is None:
        raise PermissionDenied('buyer and store are required')
    buyer_id = _user_id(buyer)
    store_seller_id = store.seller_id if hasattr(store, 'seller_id') else None
    if store_seller_id is None and hasattr(store, 'seller'):
        store_seller_id = _user_id(store.seller if hasattr(store, 'seller') else None)
    if str(store_seller_id) == str(buyer_id):
        raise PermissionDenied('seller cannot buy from own store')
    return True


br10_check = check_not_own_store
seller_cannot_buy_own_store = check_not_own_store
check_br10 = check_not_own_store
