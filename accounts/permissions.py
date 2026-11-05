from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import Http404
from django.shortcuts import render


def role_required(*roles):
    def decorator(view_func):
        @login_required
        def _wrapped(request, *args, **kwargs):
            from django.db import connection
            with connection.cursor() as cur:
                cur.execute('SELECT role FROM user_role WHERE user_id = %s AND status = %s', [request.user.id, 'active'])
                user_roles = [r[0] for r in cur.fetchall()]
            if not any(r in user_roles for r in roles):
                raise Http404()
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator
