from django.apps import AppConfig


class ElectivesConfig(AppConfig):
    name = "modules.electives"
    label = "electives"
    verbose_name = "Electives"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
