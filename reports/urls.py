from django.urls import path

from reports import views

urlpatterns = [
    path('manage/reports/', views.financial_dashboard, name='admin_reports'),
]
