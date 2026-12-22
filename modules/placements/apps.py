from django.apps import AppConfig


class PlacementsConfig(AppConfig):
    name = "modules.placements"
    label = "placements"
    verbose_name = "Placements"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
