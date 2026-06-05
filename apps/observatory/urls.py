from django.urls import path

from . import course_evidence_views, views

app_name = "observatory"

urlpatterns = [
    path("", views.observatory_overview, name="overview"),
    path("scan-status/", views.observatory_scan_status, name="scan_status"),
    path(
        "course-evidence/",
        course_evidence_views.course_evidence_list,
        name="course_evidence_list",
    ),
    path(
        "course-evidence/<int:cdp_id>/",
        course_evidence_views.course_evidence_detail,
        name="course_evidence_detail",
    ),
    path(
        "course-evidence/<int:cdp_id>/download/",
        course_evidence_views.course_evidence_download,
        name="course_evidence_download",
    ),
]
