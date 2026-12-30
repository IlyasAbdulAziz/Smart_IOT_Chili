from django.urls import path
from . import views

urlpatterns = [
    path("", views.dashboard_view, name="dashboard"),
    path("api/sensor/", views.api_sensor_ingest, name="api_sensor_ingest"),
    path("api/sensor", views.api_sensor_ingest, name="api_sensor_ingest_noslash"),
    path("api/state/", views.api_dashboard_state, name="api_dashboard_state"),
    path("api/state", views.api_dashboard_state, name="api_dashboard_state_noslash"),
    path("api/control/", views.api_dashboard_control, name="api_dashboard_control"),
    path("api/control", views.api_dashboard_control, name="api_dashboard_control_noslash"),
    path("api/pump/", views.api_pump_status, name="api_pump_status"),
    path("api/pump", views.api_pump_status, name="api_pump_status_noslash"),
]
