from django.apps import AppConfig


class ProfilesConfig(AppConfig):
    name = "modules.profiles"
    label = "profiles"
    verbose_name = "Profile Builder"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
