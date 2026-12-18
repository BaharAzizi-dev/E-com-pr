"""Admin financial dashboard view (F-16, PRD 5.6, AC-10, US-A05)."""
from django.http import HttpResponseNotAllowed
from django.shortcuts import render

from accounts.permissions import role_required
from reports.services import financial_dashboard_data


@role_required('admin')
def financial_dashboard(request):
    if request.method != 'GET':
        return HttpResponseNotAllowed(['GET'])
    return render(
        request,
        'reports/financial_dashboard.html',
        financial_dashboard_data(),
    )
