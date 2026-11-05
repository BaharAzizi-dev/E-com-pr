from django.conf import settings
from django.http import Http404
from django.shortcuts import render


def dev_inbox(request):
    if getattr(settings, 'PAYMENT_MODE', 'mock') != 'mock':
        raise Http404()
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute('SELECT id, phone, code, created_at FROM demo.dev_inbox ORDER BY id DESC LIMIT 100')
        rows = cur.fetchall()
    return render(request, 'dev/inbox.html', {'rows': rows})
