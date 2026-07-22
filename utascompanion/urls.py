from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.views.static import serve

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("", include("apps.dashboard.urls")),
    path("advising/", include("apps.advising.urls")),
    path("workflows/", include("apps.workflows.urls")),
    path("cdp/", include("apps.cdp_builder.urls")),
    path("exam-moderation/", include("apps.exam_moderation.urls")),
    path("course-audit/", include("apps.course_audit.urls")),
    path(
        "department-resources/",
        include(("apps.department_resources.urls", "department_resources"), namespace="department_resources"),
    ),
    path("final-results/", include("apps.final_results.urls")),
    path(
        "course-workspace/",
        include(("apps.course_workspace.urls", "course_workspace"), namespace="course_workspace"),
    ),
    path(
        "academic-operations/",
        include("apps.academic_operations.urls"),
    ),
    path(
        "certificates/",
        include(("apps.certificates.urls", "certificates"), namespace="certificates"),
    ),
    path(
        "final-year-projects/",
        include(("apps.final_year_projects.urls", "final_year_projects"), namespace="final_year_projects"),
    ),
    path(
        "observatory/",
        include(("apps.observatory.urls", "observatory"), namespace="observatory"),
    ),
    path(
        "ejada/",
        include(("apps.ejada.urls", "ejada"), namespace="ejada"),
    ),
    path(
        "exams-invigilation/",
        include(("apps.exams_invigilation.urls", "exams_invigilation"), namespace="exams_invigilation"),
    ),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
elif not settings.USE_S3:
    # Local / persistent-disk uploads (Render disk mounted at MEDIA_ROOT)
    urlpatterns += [
        re_path(
            r"^media/(?P<path>.*)$",
            serve,
            {"document_root": settings.MEDIA_ROOT},
        ),
    ]
