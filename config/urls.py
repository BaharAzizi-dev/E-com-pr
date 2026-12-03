"""URL configuration."""
from django.conf import settings
from django.urls import include, path
from django.views.generic import TemplateView

from accounts import views as accounts_views
from core.dev_views import dev_inbox

urlpatterns = [
    path('', include('catalog.urls')),
    path('cart/', include('cart.urls')),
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

