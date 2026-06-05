from django.urls import path
from . import views

urlpatterns = [
    path("", views.home, name="dashboard_home"),
    path("audit/", views.audit_dashboard, name="audit_dashboard"),
]
