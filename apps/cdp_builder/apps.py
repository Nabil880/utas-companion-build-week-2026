from django.apps import AppConfig


class CdpBuilderConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.cdp_builder"
    verbose_name = "CDP Builder"

    def ready(self) -> None:
        # Ensure Celery registers ``@shared_task`` definitions. Workers can otherwise
        # start before any code path imports this module, so autodiscover may not load
        # it and tasks are discarded as "unregistered" while jobs stay QUEUED forever.
        import apps.cdp_builder.tasks  # noqa: F401
