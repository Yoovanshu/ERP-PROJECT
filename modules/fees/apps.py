from django.apps import AppConfig


class FeesConfig(AppConfig):
    name = "modules.fees"
    label = "fees"
    verbose_name = "Fees and exam forms"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
