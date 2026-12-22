from django.apps import AppConfig


class SpacesConfig(AppConfig):
    name = "modules.spaces"
    label = "spaces"
    verbose_name = "Halls and rooms"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
