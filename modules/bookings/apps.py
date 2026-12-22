from django.apps import AppConfig


class BookingsConfig(AppConfig):
    name = "modules.bookings"
    label = "bookings"
    verbose_name = "Hall bookings"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import module  # noqa: F401  registers the module with the platform
        from . import handlers  # noqa: F401  subscribes to events from other modules
