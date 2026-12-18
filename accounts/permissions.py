from django.contrib.auth.decorators import login_required
from django.http import Http404

from accounts.mixins import get_user_roles
from core.audit import write_audit


def role_required(*roles):
    def decorator(view_func):
        @login_required
        def _wrapped(request, *args, **kwargs):
            user_roles = get_user_roles(request.user.id)
            if not any(r in user_roles for r in roles):
                # SEC-11/AC-01: authenticated wrong-role request is a security
                # event. Keep the audit row free of personal data and paths.
                write_audit(
                    request.user.id,
                    'security.role_mismatch',
                )
                raise Http404()
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator