from django.urls import path

from orders import views

urlpatterns = [
    path('checkout/', views.checkout_page, name='checkout'),
    path('checkout/start/', views.checkout_start, name='checkout_start'),
    path(
        'checkout/retry/<int:order_id>/', views.payment_retry,
        name='payment_retry',
    ),
]
