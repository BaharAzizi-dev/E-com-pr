"""Own-only in-app notification pages (F-20, in-app only)."""
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from core.models import Notification
from core.notification_messages import DEFAULT_LINKS, message_for


def _decorate(rows):
    for row in rows:
        row.text = message_for(row.type, row.message)
        row.target_link = row.link or DEFAULT_LINKS.get(row.type, '')
    return rows


@login_required
def notification_list(request):
    if request.method != 'GET':
        from django.http import HttpResponseNotAllowed
        return HttpResponseNotAllowed(['GET'])
    rows = list(
        Notification.objects.filter(user_id=request.user.id)
        .order_by('-created_at', '-id')[:200]
    )
    _decorate(rows)
    return render(
        request,
        'notifications.html',
        {
            'notifications': rows,
            'unread_count': sum(1 for row in rows if not row.is_read),
        },
    )


@login_required
@csrf_protect
@require_POST
def notification_mark_read(request, notification_id):
    updated = Notification.objects.filter(
        id=notification_id, user_id=request.user.id
    ).update(is_read=True)
    if not updated:
        raise Http404()
    next_url = request.POST.get('next') or ''
    if next_url.startswith('/') and not next_url.startswith('//'):
        return HttpResponseRedirect(next_url)
    return redirect('notifications')


@login_required
@csrf_protect
@require_POST
def notification_read_all(request):
    Notification.objects.filter(
        user_id=request.user.id, is_read=False
    ).update(is_read=True)
    next_url = request.POST.get('next') or ''
    if next_url.startswith('/') and not next_url.startswith('//'):
        return HttpResponseRedirect(next_url)
    return redirect('notifications')


def notification_link(request, notification_id):
    """Open a notification's target page (owner only) and mark it read."""
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login
        return redirect_to_login(request.get_full_path())
    row = Notification.objects.filter(
        id=notification_id, user_id=request.user.id
    ).first()
    if row is None:
        raise Http404()
    if not row.is_read:
        Notification.objects.filter(
            id=notification_id, user_id=request.user.id
        ).update(is_read=True)
    target = row.link or DEFAULT_LINKS.get(row.type) or ''
    from django.utils.http import url_has_allowed_host_and_scheme

    if not (
        target.startswith('/')
        and not target.startswith('//')
        and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()})
    ):
        target = reverse('notifications')
    return HttpResponseRedirect(target)
