from django.apps import AppConfig


class GrievanceConfig(AppConfig):
    name = "modules.grievance"
    label = "grievance"
    verbose_name = "Grievances and ethics"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
