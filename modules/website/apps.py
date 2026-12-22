from django.apps import AppConfig


class WebsiteConfig(AppConfig):
    name = "modules.website"
    label = "website"
    verbose_name = "Public website"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules

        from core import brand

        from .brand_services import Provider

        brand.register_provider(Provider())  # PDFs and emails ask core.brand for the letterhead and email logos
