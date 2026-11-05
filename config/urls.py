"""URL configuration."""
from django.urls import path

from accounts import views as accounts_views
from core.dev_views import dev_inbox
from core.views import home

urlpatterns = [
    path('', home, name='home'),
    path('accounts/otp/request/', accounts_views.RequestOtpView.as_view(), name='otp_request'),
    path('accounts/otp/verify/', accounts_views.VerifyOtpView.as_view(), name='otp_verify'),
    path('accounts/logout/', accounts_views.logout_view, name='logout'),
    path('dev/inbox/', dev_inbox, name='dev_inbox'),
]
