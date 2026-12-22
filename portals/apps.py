from django.apps import AppConfig


class PortalsConfig(AppConfig):
    """The three portal shells (student, faculty, office). They hold no data of their
    own; menus and dashboard cards come from the modules through the registry."""

    name = "portals"
    label = "portals"
    verbose_name = "Portals"

    def ready(self):
        from . import module  # noqa: F401
