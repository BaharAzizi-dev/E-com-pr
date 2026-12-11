"""Shop-side payment routes.

The callback path is not hard-coded twice: it comes from
``orders.checkout.CALLBACK_PATH``, the same constant checkout hands to the
adapter as ``callback_url``, so the route can never drift away from the URL
the gateway was given (a consistency test asserts it).
"""
from django.urls import path

from orders.checkout import CALLBACK_PATH
from payments import views

urlpatterns = [
    path(
        CALLBACK_PATH.lstrip('/'), views.payment_callback,
        name='payment_callback',
    ),
]
