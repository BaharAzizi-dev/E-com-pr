from django.urls import path

from reports import audit, views

urlpatterns = [
    path('manage/reports/', views.financial_dashboard, name='admin_reports'),
    path('manage/audit/', audit.audit_log_search, name='admin_audit_log'),
]
