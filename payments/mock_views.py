"""Mock gateway endpoints (PRD 12.3, Demo Mode only).

These five routes are the **gateway's** public API, not the shop's:
``POST /mock-gateway/request``, ``GET|POST /mock-gateway/pay/{authority}``,
``POST /mock-gateway/verify``, ``POST /mock-gateway/inquire`` and
``POST /mock-gateway/refund``. They exist only when ``PAYMENT_MODE=mock`` and
raise 404 otherwise (AC-12, T-36): ``config/urls.py`` registers them only in
mock mode *and* every view re-checks, because an already-imported URLconf
cannot be un-registered by ``override_settings`` in tests.

The adapter calls the same :mod:`payments.mock_service` functions in-process;
these HTTP routes exist so the mock can also be driven externally (curl, the
demo). Callback delivery (S6 duplicate, S10 forged) is simulated in-process —
PRD 12.6 lists gateway network behaviour as the simulated part, so no HTTP
client dependency is needed. No card data is accepted anywhere (BR-23).
"""
import json
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.test import Client
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from core.settings_reader import get_default_scenario, get_mock_refund_mode
from payments import mock_service
from payments.gateway import GatewayError

_NOTICE = {
    'S4': 'پنجره پرداخت بسته شد؛ به فروشگاه اطلاعی داده نشد.',
    'S5': 'پرداخت انجام شد اما کالبک برای فروشگاه ارسال نشد (S5).',
}


def _mock_only():
    if getattr(settings, 'PAYMENT_MODE', 'mock') != 'mock':
        raise Http404()


def _json_body(request):
    try:
        body = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def _with_query(url, params):
    separator = '&' if '?' in url else '?'
    return f'{url}{separator}{urlencode(params)}'


def _return_url(tx):
    """Where a real gateway sends the browser back: the app's callback URL
    plus the authority it issued. ``Status`` is included the way real
    gateways do — the app must ignore it and verify server-to-server.
    """
    status = 'OK' if tx['status'] == 'paid' else 'Failed'
    return _with_query(
        tx['callback_url'], {'Authority': tx['authority'], 'Status': status}
    )


def _forged_url(tx):
    """An attacker's callback: a lying ``Status=OK`` for a payment that never
    happened, pointing at an authority that does not exist."""
    return _with_query(
        tx['callback_url'],
        {'Status': 'OK', 'Authority': f'FORGED-{tx["authority"][:16]}'},
    )


def _deliver(url):
    """Simulate the gateway's server-to-server callback, in-process.

    The gateway side of this demo has no socket: it resolves the callback URL
    against the same WSGI stack (PRD 12.6: gateway network behaviour is
    simulated). Only the path and query are used, never the host.
    """
    parts = urlsplit(url)
    path = parts.path + (f'?{parts.query}' if parts.query else '')
    Client().get(path)


@require_http_methods(['GET'])
def mock_home(request):
    """Mock gateway landing page: recent gateway-side transactions (mock only)."""
    _mock_only()
    return render(
        request,
        'payments/mock_home.html',
        {'transactions': mock_service.recent_transactions()},
    )


@csrf_exempt
@require_http_methods(['POST'])
def gateway_request(request):
    """``POST /mock-gateway/request`` → ``{authority, pay_url}`` (PRD 12.2)."""
    _mock_only()
    body = _json_body(request)
    if body is None:
        return JsonResponse({'error': 'invalid JSON body'}, status=400)
    missing = [k for k in ('amount', 'callback_url', 'order_id') if k not in body]
    if missing:
        return JsonResponse({'error': f'missing fields: {", ".join(missing)}'}, status=400)
    try:
        authority, pay_url = mock_service.create_transaction(
            amount=body['amount'],
            callback_url=body['callback_url'],
            order_ref=body['order_id'],
        )
    except (GatewayError, ValueError, TypeError) as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    return JsonResponse({'authority': authority, 'pay_url': pay_url})


@csrf_exempt
@require_http_methods(['POST'])
def gateway_verify(request):
    """``POST /mock-gateway/verify`` → ``{status, ref_id, fee}`` (PRD 12.2)."""
    _mock_only()
    body = _json_body(request)
    if body is None or 'authority' not in body or 'amount' not in body:
        return JsonResponse({'error': 'authority and amount are required'}, status=400)
    status, ref_id, fee = mock_service.verify(body['authority'], body['amount'])
    return JsonResponse({'status': status, 'ref_id': ref_id, 'fee': fee})


@csrf_exempt
@require_http_methods(['POST'])
def gateway_inquire(request):
    """``POST /mock-gateway/inquire`` → ``{status, ref_id, fee}`` (PRD 12.2)."""
    _mock_only()
    body = _json_body(request)
    if body is None or 'authority' not in body:
        return JsonResponse({'error': 'authority is required'}, status=400)
    try:
        status, ref_id, fee = mock_service.inquire(body['authority'])
    except GatewayError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    return JsonResponse({'status': status, 'ref_id': ref_id, 'fee': fee})


@csrf_exempt
@require_http_methods(['POST'])
def gateway_refund(request):
    """``POST /mock-gateway/refund`` → ``{status, refund_ref}`` (PRD 12.2)."""
    _mock_only()
    body = _json_body(request)
    if body is None or 'ref_id' not in body or 'amount' not in body:
        return JsonResponse({'error': 'ref_id and amount are required'}, status=400)
    try:
        status, refund_ref = mock_service.refund(
            ref_id=body['ref_id'],
            amount=body['amount'],
            reason=body.get('reason', ''),
        )
    except GatewayError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    return JsonResponse({'status': status, 'refund_ref': refund_ref})


@require_http_methods(['GET', 'POST'])
def pay(request, authority):
    """The mock pay page: scenario buttons, **no card fields** (PRD 12.1).

    ``GET`` renders the page. ``POST`` applies the chosen scenario:
    ``S1`` success, ``S2`` decline, ``S3`` user cancel and ``S6`` duplicate all
    return the browser to ``callback_url`` with the gateway's ``Authority`` and
    ``Status`` query (S6 first fires one simulated server-to-server callback so
    the app receives it twice); ``S4`` closes the window and ``S5`` pays
    without notifying the shop, so neither redirects; ``S10`` fires a forged
    callback and changes nothing. None of the query is trusted — the app looks
    up by authority only and verifies server-to-server.
    """
    _mock_only()
    tx = mock_service.get_transaction(authority)
    if tx is None:
        raise Http404()

    context = {
        'tx': tx,
        'refund_mode': get_mock_refund_mode(),
        'default_scenario': get_default_scenario(),
        'scenarios': [
            ('S1', 'پرداخت موفق'),
            ('S2', 'پرداخت ناموفق (موجودی ناکافی)'),
            ('S3', 'انصراف کاربر'),
            ('S4', 'بستن پنجره بدون پرداخت'),
            ('S5', 'پرداخت موفق بدون اطلاع به فروشگاه'),
            ('S6', 'پرداخت موفق با کالبک تکراری'),
            ('S10', 'ارسال کالبک جعلی'),
        ],
    }
    if request.method == 'GET':
        return render(request, 'payments/mock_pay.html', context)

    scenario = request.POST.get('scenario', '')
    if scenario == mock_service.FORGED_SCENARIO:
        # The forgery claims success without paying: a lying Status=OK for an
        # authority that does not exist. The app must reject it and write a
        # security event (PRD S10).
        _deliver(_forged_url(tx))
        context['forged_sent'] = True
        return render(request, 'payments/mock_pay.html', context)

    try:
        tx = mock_service.pay(authority, scenario)
    except GatewayError as exc:
        context['error'] = str(exc)
        return render(request, 'payments/mock_pay.html', context, status=400)
    context['tx'] = tx

    if scenario in ('S1', 'S2', 'S3', 'S6'):
        return_url = _return_url(tx)
        if scenario == 'S6':
            # Gateway-side notification first, then the browser return: the
            # app sees this callback twice and must stay idempotent (PRD S6).
            _deliver(return_url)
        return HttpResponseRedirect(return_url)

    context['notice'] = _NOTICE[scenario]
    return render(request, 'payments/mock_pay.html', context)
