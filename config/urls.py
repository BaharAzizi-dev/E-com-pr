"""URL configuration."""
from django.contrib import admin
from django.urls import path

from core.views import home
from core.dev_views import dev_inbox
from accounts import views as accounts_views

urlpatterns = [
    path('', home, name='home'),
    path('admin/', admin.site.urls),
    path('accounts/otp/request/', accounts_views.RequestOtpView.as_view(), name='otp_request'),
    path('accounts/otp/verify/', accounts_views.VerifyOtpView.as_view(), name='otp_verify'),
    path('accounts/logout/', accounts_views.logout_view, name='logout'),
    path('dev/inbox/', dev_inbox, name='dev_inbox'),
]
