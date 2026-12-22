from django.apps import AppConfig


class PhdConfig(AppConfig):
    name = "modules.phd"
    label = "phd"
    verbose_name = "Doctoral programme"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
