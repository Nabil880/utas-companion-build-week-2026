from django.apps import AppConfig


class FinalYearProjectsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.final_year_projects"
    label = "final_year_projects"
    verbose_name = "Final year projects"

    def ready(self):
        from . import signals  # noqa: F401
        import apps.final_year_projects.ai_review_tasks  # noqa: F401
