from django.apps import AppConfig


class CourseAuditConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.course_audit"
    label = "course_audit"
    verbose_name = "Course Audit"

    def ready(self) -> None:
        # Import tasks so autodiscovery and @app.task registration run after Django apps load.
        import apps.course_audit.tasks  # noqa: F401
