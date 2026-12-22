from django.apps import AppConfig


class AssessmentsConfig(AppConfig):
    name = "modules.assessments"
    label = "assessments"
    verbose_name = "Internal assessment"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
