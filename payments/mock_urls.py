"""Mock gateway routes (PRD 12.3). Registered only when PAYMENT_MODE=mock."""
from django.urls import path

from payments import mock_views

urlpatterns = [
    path('', mock_views.mock_home, name='mock_gateway_home'),
    path('request', mock_views.gateway_request, name='mock_gateway_request'),
    path('pay/<str:authority>', mock_views.pay, name='mock_gateway_pay'),
    path('verify', mock_views.gateway_verify, name='mock_gateway_verify'),
    path('inquire', mock_views.gateway_inquire, name='mock_gateway_inquire'),
    path('refund', mock_views.gateway_refund, name='mock_gateway_refund'),
]
