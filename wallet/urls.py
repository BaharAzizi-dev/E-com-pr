from django.urls import path

from wallet import views

urlpatterns = [
    path('sell/wallet/', views.seller_wallet, name='seller_wallet'),
    path(
        'sell/wallet/payout-details/',
        views.wallet_payout_details,
        name='wallet_payout_details',
    ),
    path(
        'sell/wallet/payouts/request/',
        views.wallet_request_payout,
        name='wallet_request_payout',
    ),
    path('manage/payouts/', views.admin_payouts, name='admin_payouts'),
    path(
        'manage/payouts/details/<int:seller_id>/approve/',
        views.admin_payout_details_approve,
        name='admin_payout_details_approve',
    ),
    path(
        'manage/payouts/<int:payout_id>/mark-paid/',
        views.admin_payout_mark_paid,
        name='admin_payout_mark_paid',
    ),
    path(
        'manage/payouts/<int:payout_id>/reject/',
        views.admin_payout_reject,
        name='admin_payout_reject',
    ),
    path(
        'manage/payouts/<int:payout_id>/mark-failed/',
        views.admin_payout_mark_failed,
        name='admin_payout_mark_failed',
    ),
]
