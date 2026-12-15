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
        'orders/<int:order_id>/received/', views.buyer_order_received,
        name='buyer_order_received',
    ),
    path('sell/orders/', views.seller_orders, name='seller_orders'),
    path(
        'sell/orders/<int:order_id>/<str:action>/',
        views.seller_order_action, name='seller_order_action',
    ),
]
