from django.apps import AppConfig


class PrivacyConfig(AppConfig):
    name = "modules.privacy"
    label = "privacy"
    verbose_name = "Privacy"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module
