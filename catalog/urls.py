from django.urls import path

from catalog import views

urlpatterns = [
    path('', views.home, name='home'),
    path('products/more/', views.home_more, name='home_more'),
    path('search/', views.search, name='search'),
    path('categories/<int:cat_id>/', views.category_detail, name='category_detail'),
    path('products/<int:product_id>/', views.product_detail, name='product_detail'),
    path('images/<int:image_id>/', views.serve_product_image, name='serve_product_image'),

    path('sell/', views.seller_panel, name='seller_panel'),
    path('sell/apply/', views.seller_apply, name='seller_apply'),
    path('sell/status/', views.seller_application_status, name='seller_application_status'),
    path('sell/store/', views.seller_store, name='seller_store'),
    path('sell/store/room-consent/', views.seller_room_consent, name='seller_room_consent'),
    path('sell/products/', views.seller_products, name='seller_products'),
    path('sell/products/new/', views.seller_product_create, name='seller_product_create'),
    path('sell/products/<int:product_id>/edit/', views.seller_product_edit, name='seller_product_edit'),
    path('sell/products/<int:product_id>/images/', views.seller_product_image_upload, name='seller_product_image_upload'),
    path('sell/products/<int:product_id>/images/<int:image_id>/delete/', views.seller_product_image_delete, name='seller_product_image_delete'),
    path('sell/products/<int:product_id>/images/<int:image_id>/move/<str:direction>/', views.seller_product_image_move, name='seller_product_image_move'),

    path('manage/', views.admin_panel, name='admin_panel'),
    path('manage/seller-applications/', views.admin_seller_applications, name='admin_seller_applications'),
    path('manage/seller-applications/<int:user_id>/review/', views.admin_seller_application_review, name='admin_seller_application_review'),
    path('manage/categories/', views.admin_categories, name='admin_categories'),
    path('manage/categories/new/', views.admin_category_create, name='admin_category_create'),
    path('manage/categories/<int:cat_id>/edit/', views.admin_category_edit, name='admin_category_edit'),
]
