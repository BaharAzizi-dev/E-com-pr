"""Demo Controls routes (registered only in mock mode; every view re-checks)."""
from django.urls import path

from core import demo_views

urlpatterns = [
    path('controls/', demo_views.demo_controls_view, name='demo_controls'),
    path('controls/scenario/', demo_views.set_scenario_view, name='demo_set_scenario'),
    path('controls/refund-mode/', demo_views.set_refund_mode_view, name='demo_set_refund_mode'),
    path('controls/timers/', demo_views.set_timers_view, name='demo_set_timers'),
    path('controls/run-jobs/', demo_views.run_jobs_view, name='demo_run_jobs'),
    path(
        'controls/forged-callback/',
        demo_views.forged_callback_view,
        name='demo_forged_callback',
    ),
    path('controls/reset/', demo_views.reset_demo_view, name='demo_reset'),
]
