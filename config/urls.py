"""URL configuration."""
from django.conf import settings
from django.urls import include, path
from django.views.generic import TemplateView

from accounts import views as accounts_views
from core.dev_views import dev_inbox

urlpatterns = [
    path('', include('catalog.urls')),
    path('cart/', include('cart.urls')),
    path('', include('orders.urls')),
    # The shop's own payment callback exists in every mode: it is server
    # logic (PRD 5.3.1), not an adapter endpoint. Only the mock gateway's
    # routes below stay conditional.
    path('', include('payments.urls')),
    path('', include('wallet.urls')),
    path('', include('reports.urls')),
    path('rules/', TemplateView.as_view(template_name='rules.html'), name='rules'),
    path('accounts/otp/request/', accounts_views.RequestOtpView.as_view(), name='otp_request'),
    path('accounts/otp/verify/', accounts_views.VerifyOtpView.as_view(), name='otp_verify'),
    path('accounts/logout/', accounts_views.logout_view, name='logout'),
    path('accounts/sessions/revoke/', accounts_views.logout_all_devices, name='logout_all_devices'),
    path('manage/users/', accounts_views.admin_sessions, name='admin_sessions'),
    path('manage/users/<int:user_id>/revoke-sessions/', accounts_views.admin_revoke_sessions, name='admin_revoke_sessions'),
]

# Architecture §11.3: mock-only URLs exist only in mock mode. In live mode the
# route is not registered at all, so it is a plain 404 rather than a guarded view.
if settings.DEV_INBOX_ENABLED:
    urlpatterns += [path('dev/inbox/', dev_inbox, name='dev_inbox')]

# Phase 4: the mock gateway's own endpoints are Demo Mode only (AC-12, T-36).
# Every view also re-checks PAYMENT_MODE, because an imported URLconf cannot be
# un-registered by override_settings inside tests.
if settings.PAYMENT_MODE == 'mock':
    urlpatterns += [path('mock-gateway/', include('payments.mock_urls'))]

# Phase 9: Demo Controls exist only in mock mode (AC-12, T-36). The views also
# re-check settings.PAYMENT_MODE and the admin role, so a live-mode URLconf
# override or a non-admin request still gets a plain 404.
if settings.PAYMENT_MODE == 'mock':
    urlpatterns += [path('demo/', include('core.demo_urls'))]

