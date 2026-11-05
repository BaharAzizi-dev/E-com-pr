from django.contrib.auth.decorators import login_required
from django.http import Http404

from accounts.mixins import get_user_roles


def role_required(*roles):
    def decorator(view_func):
        @login_required
        def _wrapped(request, *args, **kwargs):
            user_roles = get_user_roles(request.user.id)
            if not any(r in user_roles for r in roles):
                raise Http404()
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator