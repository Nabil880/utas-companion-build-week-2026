from django.apps import AppConfig


class AuthSecurityConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.auth_security"
    label = "auth_security"
    verbose_name = "Authentication security"

    def ready(self):
        from . import checks  # noqa: F401
