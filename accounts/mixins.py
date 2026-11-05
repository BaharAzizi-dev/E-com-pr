from django.core.exceptions import PermissionDenied
from django.db import connection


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


def revoke_user_sessions(user_id):
    from django.contrib.sessions.models import Session
    if user_id is None:
        return 0
    count = 0
    for s in Session.objects.all():
        try:
            data = s.get_decoded()
        except Exception:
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
    store_seller_id = getattr(store, 'seller_id', None)
    if store_seller_id is None and hasattr(store, 'seller'):
        store_seller_id = _user_id(store.seller)
    if str(store_seller_id) == str(buyer_id):
        raise PermissionDenied('seller cannot buy from own store')
    return True


br10_check = check_not_own_store
seller_cannot_buy_own_store = check_not_own_store
check_br10 = check_not_own_store