from django.urls import path

from cart import views

urlpatterns = [
    path('', views.cart_detail, name='cart_detail'),
    path('items/add/', views.cart_add, name='cart_add'),
    path('items/remove/', views.cart_remove, name='cart_remove'),
    path('replace/', views.cart_replace, name='cart_replace'),
]
