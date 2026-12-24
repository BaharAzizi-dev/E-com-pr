from django.urls import path

from orders import views

urlpatterns = [
    path('checkout/', views.checkout_page, name='checkout'),
    path('checkout/start/', views.checkout_start, name='checkout_start'),
    path(
        'checkout/retry/<int:order_id>/', views.payment_retry,
        name='payment_retry',
    ),
    # Phase 6 fulfilment and timeline (F-11, F-12).
    path('orders/', views.buyer_orders, name='buyer_orders'),
    path(
        'orders/<int:order_id>/', views.buyer_order_detail,
        name='buyer_order_detail',
    ),
    path(
        'sell/sales/', views.seller_sales_history,
        name='seller_sales_history',
    ),
    path(
        'orders/<int:order_id>/received/', views.buyer_order_received,
        name='buyer_order_received',
    ),
    path(
        'orders/<int:order_id>/cancel/', views.buyer_order_cancel,
        name='buyer_order_cancel',
    ),
    # Phase 7 admin cancellation and refund_failed queue (PRD 7.5, T-16).
    path('manage/orders/', views.admin_orders, name='admin_orders'),
    path(
        'manage/orders/<int:order_id>/cancel/', views.admin_order_cancel,
        name='admin_order_cancel',
    ),
    path(
        'manage/payments/<int:payment_id>/reconcile/',
        views.admin_payment_reconcile, name='admin_payment_reconcile',
    ),
    path(
        'manage/refunds/', views.admin_refund_failed, name='admin_refund_failed',
    ),
    path(
        'manage/refunds/<int:refund_id>/retry/', views.admin_refund_retry,
        name='admin_refund_retry',
    ),
    path('sell/orders/', views.seller_orders, name='seller_orders'),
    path(
        'sell/orders/<int:order_id>/<str:action>/',
        views.seller_order_action, name='seller_order_action',
    ),
]
