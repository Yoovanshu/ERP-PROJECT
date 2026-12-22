from django.apps import AppConfig


class ServicesConfig(AppConfig):
    name = "modules.services"
    label = "services"
    verbose_name = "Service Desk"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
